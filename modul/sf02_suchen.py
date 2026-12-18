"""SF-02 Passende Restaurants und Essensangebote im Blickfeld suchen (Abb. 6).

Filterregeln (Kap. 2, Glossar „filtern“, abgestimmt):
- Ein Angebot passt nur, wenn es alle gesetzten Filter erfüllt. Innerhalb eines Filters genügt ein Treffer.
- Abneigungen und Allergene: Ein Treffer schließt das Angebot aus. Ein bekanntes ausgeschlossenes Allergen
  schließt es auch dann aus, wenn die Allergenangabe unvollständig ist.
- Vorlieben für Zutaten und Kategorien bilden einen gemeinsamen Filter. Küchenrichtungen beziehen sich auf das Restaurant.
- Fehlt die Angabe zu einem gesetzten Filter (Preis, Ernährungsarten), bleibt das Angebot mit Prüfhinweis enthalten.
- Ohne Filter erscheinen alle Restaurants im Blickfeld mit allen Angeboten, auch Restaurants ohne Angebote.
  Mit Filter erscheinen nur Restaurants mit mindestens einem passenden Angebot.
"""

from __future__ import annotations

import datetime as dt

from psycopg_pool import AsyncConnectionPool

from .eingaben import (
    hinweis_zur_korrektur, pruefe_blickfeld, pruefe_geldbetrag, pruefe_standort, unbekannte_felder,
)
from .konfiguration import Konfiguration
from .vereinheitlichung import Vokabular

LISTENFILTER = {
    "gewuenschteErnaehrungsart": "ernaehrungsart",
    "ausgeschlossenesAllergen": "allergen",
    "bevorzugteZutat": "zutat",
    "abgelehnteZutat": "zutat",
    "bevorzugteKategorie": "kategorie",
    "abgelehnteKategorie": "kategorie",
}
PREISFILTER = ("mindestpreis", "hoechstpreis")

AKTUALITAETSHINWEIS = (
    "Dieses Restaurant wurde seit mindestens zwei Aktualisierungsintervallen nicht aktualisiert. "
    "Seine Daten können veraltet sein."
)

SQL_SUCHE = """
WITH punkt AS (
    SELECT ST_SetSRID(ST_MakePoint(%(lng)s::float8, %(lat)s::float8), 4326)::geography AS g
),
-- Aktion 2.3: Restaurants im Blickfeld ermitteln (Restaurant.liegtImBlickfeld)
im_blickfeld AS (
    SELECT r.id, r.name, r.datenquelle, r.letzte_aktualisierung, r.kuechenrichtungen,
           ST_Y(r.standort::geometry) AS breitengrad, ST_X(r.standort::geometry) AS laengengrad,
           ST_Distance(r.standort, p.g) AS entfernung
    FROM restaurant r
    CROSS JOIN punkt p
    CROSS JOIN LATERAL (SELECT degrees(ST_Azimuth(p.g, r.standort)) - %(richtung)s::float8 AS d) w
    WHERE ST_DWithin(r.standort, p.g, %(reichweite)s::float8)
      AND (%(winkel)s::float8 >= 360
           OR w.d IS NULL
           OR abs(w.d - 360.0 * round(w.d / 360.0)) <= %(winkel)s::float8 / 2.0)
),
-- Aktion 2.4: Passende Essensangebote ermitteln (Speisekarte.ermittlePassendeAngebote, Essensangebot.entsprichtFilter)
passend AS (
    SELECT e.*
    FROM essensangebot e
    JOIN im_blickfeld b ON b.id = e.restaurant_id
    WHERE NOT %(gefiltert)s::boolean
       OR (
            -- Preisspanne; ein fehlender Preis bleibt mit Prüfhinweis enthalten
            (e.preis_euro IS NULL
             OR ((%(mindestpreis)s::numeric IS NULL OR e.preis_euro >= %(mindestpreis)s::numeric)
                 AND (%(hoechstpreis)s::numeric IS NULL OR e.preis_euro <= %(hoechstpreis)s::numeric)))
            -- Ernährungsart: ein Treffer genügt; unvollständige Angabe bleibt mit Prüfhinweis enthalten
        AND (cardinality(%(ernaehrungsart)s::text[]) = 0
             OR e.ernaehrungsarten && %(ernaehrungsart)s::text[]
             OR NOT e.ernaehrungsarten_vollstaendig)
            -- Allergene: ein bekanntes ausgeschlossenes Allergen schließt immer aus
        AND NOT (e.allergene && %(allergen)s::text[])
            -- Vorlieben: Zutaten und Kategorien (auch Küchenrichtung des Restaurants) als ein Filter
        AND (cardinality(%(bev_zutat)s::text[]) + cardinality(%(bev_kategorie)s::text[]) = 0
             OR e.zutaten && %(bev_zutat)s::text[]
             OR e.kategorien && %(bev_kategorie)s::text[]
             OR b.kuechenrichtungen && %(bev_kategorie)s::text[])
            -- Abneigungen: ein Treffer schließt aus
        AND NOT (e.zutaten && %(abg_zutat)s::text[])
        AND NOT (e.kategorien && %(abg_kategorie)s::text[])
        AND NOT (b.kuechenrichtungen && %(abg_kategorie)s::text[])
       )
)
SELECT b.id, b.name, b.datenquelle, b.letzte_aktualisierung, b.kuechenrichtungen, b.breitengrad, b.laengengrad,
       coalesce(
           json_agg(json_build_object(
               'id', a.id,
               'bezeichnung', a.bezeichnung,
               'preis', CASE WHEN a.preis_euro IS NULL THEN NULL
                             ELSE json_build_object('betragInEuro', a.preis_euro) END,
               'pruefhinweis', a.pruefhinweis,
               'enthaltenesAllergen', a.allergene,
               'zutreffendeErnaehrungsart', a.ernaehrungsarten,
               'enthalteneZutat', a.zutaten,
               'angebotskategorie', a.kategorien
           ) ORDER BY a.id) FILTER (WHERE a.id IS NOT NULL),
           '[]'::json) AS angebote
FROM im_blickfeld b
LEFT JOIN passend a ON a.restaurant_id = b.id
GROUP BY b.id, b.name, b.datenquelle, b.letzte_aktualisierung, b.kuechenrichtungen, b.breitengrad, b.laengengrad,
         b.entfernung
HAVING NOT %(gefiltert)s::boolean OR count(a.id) > 0
ORDER BY b.entfernung, b.id
"""


class SucheAbgebrochen(Exception):
    def __init__(self, hinweis: str) -> None:
        super().__init__(hinweis)
        self.hinweis = hinweis


def pruefe_suchanfrage(anfrage: object, vokabular: Vokabular) -> dict:
    """Aktion 2.1: Angaben der Suchanfrage prüfen (Suchanfrage.istGültig, Filterkriterien.istPlausibel)."""
    fehler: list[str] = []
    if not isinstance(anfrage, dict):
        raise SucheAbgebrochen(hinweis_zur_korrektur(["Die Suchanfrage ist kein JSON-Objekt"]))
    unbekannte_felder(anfrage, {"standort", "blickfeld", "filterkriterien"}, "Suchanfrage", fehler)
    standort = pruefe_standort(anfrage.get("standort"), "standort", fehler)
    blickfeld = pruefe_blickfeld(anfrage.get("blickfeld"), fehler)

    kriterien = anfrage.get("filterkriterien")
    filter_werte: dict = {name: [] for name in LISTENFILTER}
    preise: dict = {name: None for name in PREISFILTER}
    if kriterien is not None:
        if not isinstance(kriterien, dict):
            fehler.append("filterkriterien muss ein Objekt sein")
        else:
            unbekannte_felder(kriterien, set(LISTENFILTER) | set(PREISFILTER), "filterkriterien", fehler)
            for name in PREISFILTER:
                preise[name] = pruefe_geldbetrag(kriterien.get(name), f"filterkriterien.{name}", fehler)
            for name, art in LISTENFILTER.items():
                werte = kriterien.get(name)
                if werte is None:
                    continue
                if not isinstance(werte, list) or not all(isinstance(w, str) for w in werte):
                    fehler.append(f"filterkriterien.{name} muss eine Liste von Bezeichnungen sein")
                    continue
                unbekannt = [w for w in werte if not vokabular.ist_stammbezeichnung(art, w)]
                if unbekannt:
                    fehler.append(
                        f"filterkriterien.{name}: unbekannte Bezeichnung(en) {unbekannt}; "
                        f"erlaubt sind {vokabular.stammbezeichnungen(art)}"
                    )
                filter_werte[name] = list(dict.fromkeys(werte))
            # Filterkriterien.istPlausibel: falls beide gesetzt, mindestpreis ≤ höchstpreis
            if (preise["mindestpreis"] is not None and preise["hoechstpreis"] is not None
                    and preise["mindestpreis"] > preise["hoechstpreis"]):
                fehler.append("filterkriterien: Der Mindestpreis liegt über dem Höchstpreis")

    if fehler:
        raise SucheAbgebrochen(hinweis_zur_korrektur(fehler))
    # Werden keine Filter übergeben, berücksichtigt das Modul alle Essensangebote (Kap. 2)
    gefiltert = any(p is not None for p in preise.values()) or any(filter_werte.values())
    return {"standort": standort, "blickfeld": blickfeld, "preise": preise, "filter": filter_werte, "gefiltert": gefiltert}


def anpassungsvorschlag(gefiltert: bool) -> str:
    """Aktion 2.6: Anpassungsvorschlag für Filter oder Blickfeld erstellen."""
    if gefiltert:
        return ("Keine passenden Essensangebote gefunden. Bitte die Filterkriterien lockern (z. B. Preisspanne erweitern, "
                "weniger Vorlieben oder Ernährungsarten) oder das Blickfeld vergrößern (Reichweite, Öffnungswinkel).")
    return ("Keine Restaurants im Blickfeld gefunden. Bitte die Blickrichtung ändern oder das Blickfeld vergrößern "
            "(Reichweite, Öffnungswinkel).")


async def suche(
    pool: AsyncConnectionPool, konf: Konfiguration, vokabular: Vokabular, anfrage: object
) -> tuple[int, dict]:
    """SF-02. Liefert (HTTP-Status, Antwort)."""
    # Aktion 2.1: Angaben der Suchanfrage prüfen
    try:
        geprueft = pruefe_suchanfrage(anfrage, vokabular)
    except SucheAbgebrochen as abbruch:
        # [Angaben fehlen, ungültig oder unplausibel] Aktion 2.2: Abbruch mit Hinweis zur Korrektur an Basis-App melden
        return 422, {"hinweis": abbruch.hinweis}

    # [Angaben vollständig, gültig und plausibel] Aktionen 2.3 und 2.4 (eine Abfrage, siehe SQL_SUCHE)
    standort, blickfeld, f = geprueft["standort"], geprueft["blickfeld"], geprueft["filter"]
    parameter = {
        "lat": standort["breitengrad"], "lng": standort["laengengrad"],
        "richtung": blickfeld["blickrichtungInGrad"], "winkel": blickfeld["oeffnungswinkelInGrad"],
        "reichweite": blickfeld["reichweiteInMetern"],
        "gefiltert": geprueft["gefiltert"],
        "mindestpreis": geprueft["preise"]["mindestpreis"], "hoechstpreis": geprueft["preise"]["hoechstpreis"],
        "ernaehrungsart": f["gewuenschteErnaehrungsart"], "allergen": f["ausgeschlossenesAllergen"],
        "bev_zutat": f["bevorzugteZutat"], "abg_zutat": f["abgelehnteZutat"],
        "bev_kategorie": f["bevorzugteKategorie"], "abg_kategorie": f["abgelehnteKategorie"],
    }
    async with pool.connection() as conn:
        zeilen = await (await conn.execute(SQL_SUCHE, parameter)).fetchall()

    restaurants = []
    if zeilen:
        # [Treffer vorhanden] Aktion 2.5: Aktualitätshinweis für veraltete Restaurants ermitteln
        grenze = dt.datetime.now(dt.timezone.utc) - 2 * konf.intervall
        for rid, name, datenquelle, letzte, kueche, lat, lng, angebote in zeilen:
            restaurants.append({
                "id": rid,
                "name": name,
                "standort": {"breitengrad": lat, "laengengrad": lng},
                "datenquelle": datenquelle,
                "letzteAktualisierung": letzte.isoformat(),
                "aktualitaetshinweis": AKTUALITAETSHINWEIS if letzte <= grenze else None,
                "kuechenrichtung": kueche,
                "passendesAngebot": angebote,
            })
        vorschlag = None
    else:
        # [keine Treffer] Aktion 2.6: Anpassungsvorschlag für Filter oder Blickfeld erstellen
        vorschlag = anpassungsvorschlag(geprueft["gefiltert"])

    # Aktion 2.7: Suchergebnis erstellen
    suchergebnis = {"passendesRestaurant": restaurants, "anpassungsvorschlag": vorschlag}
    # Aktion 2.8: Suchergebnis an Basis-App übergeben (Rückgabe an die HTTP-Schnittstelle)
    return 200, suchergebnis
