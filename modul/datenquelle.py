"""DatenquellenSchnittstelle (benötigt, Abb. 9: liefereRestaurants(): Restaurant [0..*]).

Format der Lieferung (Annahme für den Prototyp, solange es keinen Zugang zu speisekarte.de gibt):
    {"restaurants": [{"id", "name", "lat", "lon", "kueche": [...],
                      "gerichte": [{"name", "preis", "allergene", "ernaehrung", "zutaten", "kategorien"}]}]}
"""

from __future__ import annotations

import logging

import httpx

log = logging.getLogger("restaurantintown.datenquelle")


class DatenquelleNichtErreichbar(Exception):
    pass


class LieferungUnbrauchbar(Exception):
    pass


async def fordere_restaurantdaten_an(client: httpx.AsyncClient, url: str, timeout: float) -> list:
    """Aktion 1.1: Restaurantdaten bei der Datenquelle anfordern. Die Antwort ist Aktion 1.2 der Datenquelle."""
    try:
        antwort = await client.get(url, timeout=timeout)
    except httpx.HTTPError as fehler:  # Verbindungsfehler, Zeitüberschreitung
        raise DatenquelleNichtErreichbar(type(fehler).__name__) from None
    if antwort.status_code >= 500:
        raise DatenquelleNichtErreichbar(f"HTTP {antwort.status_code}")
    if antwort.status_code != 200:
        raise LieferungUnbrauchbar(f"HTTP {antwort.status_code}")
    try:
        daten = antwort.json()
    except ValueError:
        raise LieferungUnbrauchbar("kein gültiges JSON") from None
    if not isinstance(daten, dict) or not isinstance(daten.get("restaurants"), list):
        raise LieferungUnbrauchbar("Struktur ungültig: Liste 'restaurants' fehlt")
    if not daten["restaurants"]:
        # Eine leere Lieferung würde in Aktion 1.7 alle Restaurants der Quelle entfernen.
        # Nach Kap. 2 bleibt bei unbrauchbaren Daten der bisherige Bestand, daher gilt sie als unbrauchbar.
        raise LieferungUnbrauchbar("leere Liste 'restaurants'")
    return daten["restaurants"]
