"""SF-01 Restaurant- und Speisekartendaten aktualisieren (Abb. 5).

Die Datenquellen werden nacheinander bearbeitet. Transaktionseinheit ist ein Restaurant mit seiner
Speisekarte: Jedes Restaurant wird ganz oder gar nicht aktualisiert.
"""

from __future__ import annotations

import logging
import math

import httpx
from psycopg_pool import AsyncConnectionPool

from .datenquelle import DatenquelleNichtErreichbar, LieferungUnbrauchbar, fordere_restaurantdaten_an
from .konfiguration import Konfiguration
from .vereinheitlichung import Restaurant, Vokabular, vereinheitliche, versehe_mit_pruefhinweis

log = logging.getLogger("restaurantintown.sf01")


def _ist_zahl(wert: object) -> bool:
    return isinstance(wert, (int, float)) and not isinstance(wert, bool) and math.isfinite(wert)


def externe_kennung(roh: object) -> str | None:
    """Kennung des Restaurants in seiner Datenquelle (technische Ergänzung für 1.6 und 1.7)."""
    if not isinstance(roh, dict):
        return None
    kennung = roh.get("id")
    if isinstance(kennung, bool) or not isinstance(kennung, (str, int)):
        return None
    kennung = str(kennung).strip()
    return kennung or None


def pruefe_pflichtangaben(roh: dict) -> str | None:
    """Aktion 1.3: Pflichtangaben des Restaurants prüfen. Liefert den Mangel oder None."""
    name = roh.get("name")
    if not isinstance(name, str) or not name.strip():
        return "Name fehlt"
    lat, lon = roh.get("lat"), roh.get("lon")
    if not _ist_zahl(lat) or not _ist_zahl(lon):
        return "Standort fehlt"
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return "Standort ungültig"
    return None


async def speichere(pool: AsyncConnectionPool, datenquelle: str, restaurant: Restaurant) -> None:
    """Aktion 1.6: Restaurant mit Speisekarte, Datenquelle und Aktualisierungszeitpunkt speichern (eine Transaktion)."""
    async with pool.connection() as conn, conn.transaction():
        zeile = await (await conn.execute(
            """
            INSERT INTO restaurant (datenquelle, externe_id, name, standort, letzte_aktualisierung, kuechenrichtungen)
            VALUES (%s, %s, %s, ST_SetSRID(ST_MakePoint(%s, %s), 4326)::geography, now(), %s::text[])
            ON CONFLICT (datenquelle, externe_id) DO UPDATE
               SET name = EXCLUDED.name,
                   standort = EXCLUDED.standort,
                   letzte_aktualisierung = EXCLUDED.letzte_aktualisierung,
                   kuechenrichtungen = EXCLUDED.kuechenrichtungen
            RETURNING id
            """,
            (datenquelle, restaurant.externe_id, restaurant.name, restaurant.laengengrad, restaurant.breitengrad,
             restaurant.kuechenrichtungen),
        )).fetchone()
        restaurant_id = zeile[0]
        await conn.execute("DELETE FROM essensangebot WHERE restaurant_id = %s", (restaurant_id,))
        if restaurant.angebote:
            async with conn.cursor() as cur:
                await cur.executemany(
                    """
                    INSERT INTO essensangebot (restaurant_id, bezeichnung, preis_euro, pruefhinweis,
                                               allergene, allergene_vollstaendig,
                                               ernaehrungsarten, ernaehrungsarten_vollstaendig, zutaten, kategorien)
                    VALUES (%s, %s, %s, %s, %s::text[], %s, %s::text[], %s, %s::text[], %s::text[])
                    """,
                    [(restaurant_id, a.bezeichnung, a.preis, a.pruefhinweis, a.allergene, a.allergene_vollstaendig,
                      a.ernaehrungsarten, a.ernaehrungsarten_vollstaendig, a.zutaten, a.kategorien)
                     for a in restaurant.angebote],
                )


async def entferne_nicht_mehr_gelieferte(pool: AsyncConnectionPool, datenquelle: str, geliefert: set[str]) -> int:
    """Aktion 1.7: Nicht mehr gelieferte Restaurants dieser Datenquelle entfernen."""
    async with pool.connection() as conn:
        ergebnis = await conn.execute(
            "DELETE FROM restaurant WHERE datenquelle = %s AND NOT (externe_id = ANY(%s::text[]))",
            (datenquelle, list(geliefert)),
        )
        return ergebnis.rowcount


async def aktualisiere(
    pool: AsyncConnectionPool, konf: Konfiguration, vokabular: Vokabular, client: httpx.AsyncClient
) -> None:
    """SF-01: alle Datenquellen nacheinander bearbeiten."""
    for datenquelle, url in konf.datenquellen:  # [weitere Datenquelle] … [alle Datenquellen bearbeitet]
        # Aktion 1.1: Restaurantdaten bei Datenquelle anfordern (Aktion 1.2: Datenquelle liefert)
        try:
            lieferung = await fordere_restaurantdaten_an(client, url, konf.datenquelle_timeout)
        except DatenquelleNichtErreichbar as grund:
            # [Datenquelle nicht erreichbar]: Restaurants dieser Quelle bleiben unverändert, weiter mit der nächsten
            log.warning("SF-01 %s: Datenquelle nicht erreichbar (%s), Bestand bleibt unverändert", datenquelle, grund)
            continue
        except LieferungUnbrauchbar as grund:
            # [Lieferung unbrauchbar]: Restaurants dieser Quelle bleiben unverändert, weiter mit der nächsten
            log.warning("SF-01 %s: Lieferung unbrauchbar (%s), Bestand bleibt unverändert", datenquelle, grund)
            continue

        # [Lieferung brauchbar]
        geliefert: set[str] = set()
        gespeichert = uebersprungen = 0
        for roh in lieferung:  # [weiteres Restaurant] … [alle Restaurants bearbeitet]
            kennung = externe_kennung(roh)
            if kennung is not None:
                geliefert.add(kennung)  # noch geliefert, also nicht entfernen (1.7), auch wenn ungültig
            # Aktion 1.3: Pflichtangaben des Restaurants prüfen
            mangel = "Kennung fehlt" if kennung is None else pruefe_pflichtangaben(roh)
            if mangel:
                # [Pflichtangaben fehlen oder ungültig]: bisheriger Stand bleibt erhalten
                log.warning("SF-01 %s: Restaurant %s übersprungen (%s)", datenquelle, kennung, mangel)
                uebersprungen += 1
                continue
            # [Pflichtangaben vollständig und gültig]
            restaurant = vereinheitliche(roh, kennung, vokabular)  # Aktion 1.4
            versehe_mit_pruefhinweis(restaurant)  # Aktion 1.5
            try:
                await speichere(pool, datenquelle, restaurant)  # Aktion 1.6
                gespeichert += 1
            except Exception as fehler:  # Transaktion zurückgerollt, Restaurant bleibt auf bisherigem Stand
                log.error("SF-01 %s: Restaurant %s nicht gespeichert (%s)", datenquelle, kennung, type(fehler).__name__)

        entfernt = await entferne_nicht_mehr_gelieferte(pool, datenquelle, geliefert)  # Aktion 1.7
        log.info("SF-01 %s: %d gespeichert, %d übersprungen, %d entfernt", datenquelle, gespeichert, uebersprungen, entfernt)
    # Datenbestand aktualisiert
