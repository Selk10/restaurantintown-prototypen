"""SF-03 Lauf- oder Fahrweg zu einem Restaurant ermitteln (Abb. 7)."""

from __future__ import annotations

import datetime as dt

import httpx
from psycopg_pool import AsyncConnectionPool

from .eingaben import hinweis_zur_korrektur, pruefe_standort, unbekannte_felder
from .here_wegdaten import FORTBEWEGUNGSARTEN, FremdsystemNichtErreichbar, KeinWegErmittelt, ermittle_weg as here_weg
from .konfiguration import Konfiguration

# Feste Wortlaute für Aktion 3.7 (abgestimmt, von P3 exakt geprüft)
HINWEIS_KEIN_WEG = "Keine Wegdaten verfügbar: Das Fremdsystem hat keinen Weg ermittelt."
HINWEIS_ABGELEHNT = "Keine Wegdaten verfügbar: Das Fremdsystem hat die Wegberechnung abgelehnt."
HINWEIS_NICHT_ERREICHBAR = "Keine Wegdaten verfügbar: Das Fremdsystem ist nicht erreichbar."


async def _lade_zielstandort(pool: AsyncConnectionPool, restaurant_id: int) -> dict | None:
    async with pool.connection() as conn:
        zeile = await (await conn.execute(
            "SELECT ST_Y(standort::geometry), ST_X(standort::geometry) FROM restaurant WHERE id = %s",
            (restaurant_id,),
        )).fetchone()
    return None if zeile is None else {"breitengrad": zeile[0], "laengengrad": zeile[1]}


async def pruefe_weganfrage(pool: AsyncConnectionPool, anfrage: object) -> tuple[list[str], dict | None, dict | None, str | None]:
    """Aktion 3.1: Angaben der Weganfrage prüfen (Weganfrage.istGültig)."""
    fehler: list[str] = []
    if not isinstance(anfrage, dict):
        return ["Die Weganfrage ist kein JSON-Objekt"], None, None, None
    unbekannte_felder(anfrage, {"startstandort", "zielrestaurant", "fortbewegungsart"}, "Weganfrage", fehler)
    start = pruefe_standort(anfrage.get("startstandort"), "startstandort", fehler)

    art = anfrage.get("fortbewegungsart")
    if art is None:
        fehler.append("fortbewegungsart fehlt")
    elif art not in FORTBEWEGUNGSARTEN:
        fehler.append(f"fortbewegungsart ungültig, erlaubt sind {list(FORTBEWEGUNGSARTEN)}")

    ziel = None
    ziel_id = anfrage.get("zielrestaurant")
    if ziel_id is None:
        fehler.append("zielrestaurant fehlt")
    elif isinstance(ziel_id, bool) or not isinstance(ziel_id, int) or not 0 < ziel_id < 2**63:
        fehler.append("zielrestaurant muss die id eines Restaurants aus dem Suchergebnis sein")
    else:
        ziel = await _lade_zielstandort(pool, ziel_id)
        if ziel is None:
            fehler.append(f"zielrestaurant {ziel_id} ist nicht bekannt")
    return fehler, start, ziel, art


async def ermittle_weg(
    pool: AsyncConnectionPool, konf: Konfiguration, client: httpx.AsyncClient, anfrage: object
) -> tuple[int, dict]:
    """SF-03. Liefert (HTTP-Status, Antwort)."""
    # Aktion 3.1: Angaben der Weganfrage prüfen
    fehler, start, ziel, art = await pruefe_weganfrage(pool, anfrage)
    if fehler:
        # [Angaben fehlen oder ungültig] Aktion 3.2: Abbruch mit Hinweis zur Korrektur an Basis-App melden
        return 422, {"hinweis": hinweis_zur_korrektur(fehler)}

    # [Angaben vollständig und gültig] Aktion 3.3: Wegdaten ab dem Anfragezeitpunkt beim Fremdsystem anfordern
    anfragezeitpunkt = dt.datetime.now(dt.timezone.utc)
    try:
        wegdaten = await here_weg(client, konf, start, ziel, art, anfragezeitpunkt)  # Aktionen 3.4/3.5 bei HERE
    except KeinWegErmittelt as kein_weg:
        # [kein Weg ermittelt] Aktion 3.7: Abbruch mit Hinweis auf fehlende Wegdaten an Basis-App melden
        return 503, {"hinweis": HINWEIS_ABGELEHNT if kein_weg.abgelehnt else HINWEIS_KEIN_WEG}
    except FremdsystemNichtErreichbar:
        # [Fremdsystem nicht erreichbar] Aktion 3.7: Abbruch mit Hinweis auf fehlende Wegdaten an Basis-App melden
        return 503, {"hinweis": HINWEIS_NICHT_ERREICHBAR}

    # Aktion 3.6: Wegdaten an Basis-App übergeben (Rückgabe an die HTTP-Schnittstelle)
    return 200, wegdaten
