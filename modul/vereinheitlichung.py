"""Vereinheitlichen der gelieferten Bezeichnungen (Aktion 1.4) und Prüfhinweis (Aktion 1.5).

Stammlisten und Synonyme stehen in der Datenbank (db/02_stammdaten.sql). Vereinheitlicht wird so:
trimmen, Leerräume zusammenfassen, Unicode NFC, Kleinschreibung, dann über die Synonymtabelle
zur Stammbezeichnung. Eine Bezeichnung, die nicht zugeordnet werden kann, gilt als fehlend.

Relevante Angaben eines Essensangebots sind Preis, Allergene und Ernährungsarten. Fehlen sie
(null oder nicht geliefert) oder ist eine ihrer Bezeichnungen nicht zuordenbar, erhält das Angebot
einen Prüfhinweis. Eine leere Liste [] heißt: bekannt, keine. Zutaten und Kategorien sind optional.
Nicht zuordenbare Zutaten und Kategorien entfallen ohne Prüfhinweis.
"""

from __future__ import annotations

import math
import unicodedata
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

from psycopg_pool import AsyncConnectionPool

ARTEN = ("allergen", "ernaehrungsart", "zutat", "kategorie")


def normalisiere(text: str) -> str:
    return unicodedata.normalize("NFC", " ".join(text.split())).lower()


class Vokabular:
    """Stammbezeichnungen und bekannte Schreibweisen je Art."""

    def __init__(self, synonyme: dict[str, dict[str, str]]) -> None:
        self._synonyme = synonyme
        self._stamm = {art: set(werte.values()) for art, werte in synonyme.items()}

    @classmethod
    async def lade(cls, pool: AsyncConnectionPool) -> "Vokabular":
        synonyme: dict[str, dict[str, str]] = {art: {} for art in ARTEN}
        async with pool.connection() as conn:
            for art, schreibweise, bezeichnung in await (
                await conn.execute("SELECT art, schreibweise, bezeichnung FROM synonym")
            ).fetchall():
                synonyme[art][normalisiere(schreibweise)] = bezeichnung
        return cls(synonyme)

    def ist_stammbezeichnung(self, art: str, wert: str) -> bool:
        """Exakter Abgleich der Filterwerte der Basis-App (Aktion 2.1)."""
        return wert in self._stamm.get(art, set())

    def stammbezeichnungen(self, art: str) -> list[str]:
        return sorted(self._stamm.get(art, set()))

    def ordne_zu(self, art: str, bezeichnung: object) -> str | None:
        if not isinstance(bezeichnung, str):
            return None
        return self._synonyme[art].get(normalisiere(bezeichnung))

    def ordne_liste_zu(self, art: str, werte: object) -> tuple[list[str], bool]:
        """Liefert die zuordenbaren Stammbezeichnungen und ob die Angabe vollständig war."""
        if not isinstance(werte, list):
            return [], False  # fehlt (null, nicht geliefert oder keine Liste)
        ergebnis: list[str] = []
        vollstaendig = True
        for wert in werte:
            stamm = self.ordne_zu(art, wert)
            if stamm is None:
                vollstaendig = False  # nicht zuordenbar gilt als fehlend
            elif stamm not in ergebnis:
                ergebnis.append(stamm)
        return ergebnis, vollstaendig


@dataclass
class Angebot:
    bezeichnung: str
    preis: Decimal | None
    allergene: list[str]
    allergene_vollstaendig: bool
    ernaehrungsarten: list[str]
    ernaehrungsarten_vollstaendig: bool
    zutaten: list[str]
    kategorien: list[str]
    pruefhinweis: str | None = None


@dataclass
class Restaurant:
    externe_id: str
    name: str
    breitengrad: float
    laengengrad: float
    kuechenrichtungen: list[str]
    angebote: list[Angebot] = field(default_factory=list)


def _preis(wert: object) -> Decimal | None:
    """Preis als Geldbetrag in Euro (nicht negativ). Uneinheitliche Schreibweisen wie "8,50 €" werden vereinheitlicht."""
    if isinstance(wert, bool):
        return None
    if isinstance(wert, (int, float)):
        if not math.isfinite(wert):
            return None
        betrag = Decimal(str(wert))
    elif isinstance(wert, str):
        text = wert.replace("€", "").replace("EUR", "").strip().replace(",", ".")
        try:
            betrag = Decimal(text)
        except InvalidOperation:
            return None
        if not betrag.is_finite():
            return None
    else:
        return None
    if betrag < 0:
        return None
    return betrag.quantize(Decimal("0.01"))


def vereinheitliche(roh: dict, externe_id: str, vokabular: Vokabular) -> Restaurant:
    """Aktion 1.4: Unterschiedliche Schreibweisen vereinheitlichen."""
    kueche, _ = vokabular.ordne_liste_zu("kategorie", roh.get("kueche"))
    restaurant = Restaurant(
        externe_id=externe_id,
        name=" ".join(roh["name"].split()),
        breitengrad=float(roh["lat"]),
        laengengrad=float(roh["lon"]),
        kuechenrichtungen=kueche,
    )
    gerichte = roh.get("gerichte")
    for gericht in gerichte if isinstance(gerichte, list) else []:
        # Ein Angebot ohne Bezeichnung lässt sich nicht anzeigen und wird nicht übernommen.
        if not isinstance(gericht, dict) or not isinstance(gericht.get("name"), str) or not gericht["name"].strip():
            continue
        allergene, allergene_v = vokabular.ordne_liste_zu("allergen", gericht.get("allergene"))
        ernaehrung, ernaehrung_v = vokabular.ordne_liste_zu("ernaehrungsart", gericht.get("ernaehrung"))
        zutaten, _ = vokabular.ordne_liste_zu("zutat", gericht.get("zutaten"))
        kategorien, _ = vokabular.ordne_liste_zu("kategorie", gericht.get("kategorien"))
        restaurant.angebote.append(Angebot(
            bezeichnung=" ".join(gericht["name"].split()),
            preis=_preis(gericht.get("preis")),
            allergene=allergene,
            allergene_vollstaendig=allergene_v,
            ernaehrungsarten=ernaehrung,
            ernaehrungsarten_vollstaendig=ernaehrung_v,
            zutaten=zutaten,
            kategorien=kategorien,
        ))
    return restaurant


def versehe_mit_pruefhinweis(restaurant: Restaurant) -> None:
    """Aktion 1.5: Unvollständige Essensangebote mit Prüfhinweis versehen."""
    for angebot in restaurant.angebote:
        fehlend = []
        if angebot.preis is None:
            fehlend.append("Preis")
        if not angebot.allergene_vollstaendig:
            fehlend.append("Allergene")
        if not angebot.ernaehrungsarten_vollstaendig:
            fehlend.append("Ernährungsarten")
        angebot.pruefhinweis = (
            f"Angaben unvollständig ({', '.join(fehlend)}). Bitte die fehlenden Angaben selbst im Restaurant prüfen."
            if fehlend else None
        )
