"""WegdatenSchnittstelle (benötigt, Abb. 9): ermittleWeg(start, ziel, fortbewegungsart, abfahrtAb): Wegdaten [0..1].

Fremdsystem HERE:
- zu Fuß, Fahrrad, Auto: Routing API v8 (transportMode pedestrian, bicycle, car)
- öffentliche Verkehrsmittel: Public Transit API v8
Gesendet werden nur Start, Ziel, Fortbewegungsart und Anfragezeitpunkt (departureTime), return=polyline.

Einordnung der HERE-Antworten (abgestimmt):
- 200 mit leerer routes-Liste                → kein Weg ermittelt
- andere 4xx (z. B. 400)                       → kein Weg ermittelt (Wegberechnung abgelehnt)
- 401, 403, 429, 5xx, Netzfehler, Timeout,
  200 mit unbrauchbarer Struktur               → Fremdsystem nicht erreichbar

Der Schlüssel wird nie protokolliert: Geloggt werden nur Fehlertypen und Statuscodes, keine URLs.
Im Testbetrieb (HERE_MITSCHNITT_VERZEICHNIS gesetzt) wird je Aufruf ein Mitschnitt ohne Schlüssel und URL geschrieben.
"""

from __future__ import annotations

import datetime as dt
import itertools
import json
import logging

import httpx

from .flexpolyline import dekodiere
from .konfiguration import Konfiguration

log = logging.getLogger("restaurantintown.here")

ZU_FUSS, FAHRRAD, AUTO, OEPNV = "zuFuss", "fahrrad", "auto", "oeffentlicheVerkehrsmittel"
FORTBEWEGUNGSARTEN = (ZU_FUSS, FAHRRAD, AUTO, OEPNV)
HERE_TRANSPORTMODUS = {ZU_FUSS: "pedestrian", FAHRRAD: "bicycle", AUTO: "car"}
# Routing API: transport.mode eines Abschnitts → Fortbewegungsart des Wegabschnitts
ROUTING_ABSCHNITT = {"pedestrian": ZU_FUSS, "bicycle": FAHRRAD, "car": AUTO, "ferry": OEPNV, "carShuttleTrain": OEPNV}

_laufnummer = itertools.count(1)


class FremdsystemNichtErreichbar(Exception):
    pass


class KeinWegErmittelt(Exception):
    def __init__(self, abgelehnt: bool) -> None:
        super().__init__("abgelehnt" if abgelehnt else "kein Weg")
        self.abgelehnt = abgelehnt


class _Unbrauchbar(Exception):
    pass


def _ort(wert: object) -> dict | None:
    if isinstance(wert, dict):
        ort = (wert.get("place") or {}).get("location")
        if isinstance(ort, dict):
            return {"lat": ort.get("lat"), "lng": ort.get("lng")}
    return None


def _schreibe_mitschnitt(konf: Konfiguration, art: str, status: int | None, daten: object, bemerkung: str = "") -> None:
    """Nur im Testbetrieb: Werte, die P3 zum Abgleich braucht. Ohne Schlüssel und ohne URL."""
    if konf.here_mitschnitt is None:
        return
    routen = daten.get("routes") if isinstance(daten, dict) else None
    abschnitte = []
    if isinstance(routen, list) and routen and isinstance(routen[0], dict):
        for s in routen[0].get("sections") or []:
            if isinstance(s, dict):
                abschnitte.append({
                    "departure_location": _ort(s.get("departure")),
                    "arrival_location": _ort(s.get("arrival")),
                    "polyline": s.get("polyline"),
                })
    eintrag = {
        "zeitpunkt": dt.datetime.now(dt.timezone.utc).isoformat(),
        "fortbewegungsart": art,
        "http_status": status,
        "routen_anzahl": len(routen) if isinstance(routen, list) else None,
        "abschnitte": abschnitte,
        "bemerkung": bemerkung,
    }
    try:
        konf.here_mitschnitt.mkdir(parents=True, exist_ok=True)
        name = f"{dt.datetime.now(dt.timezone.utc).strftime('%Y%m%dT%H%M%S%f')}_{next(_laufnummer):04d}.json"
        (konf.here_mitschnitt / name).write_text(json.dumps(eintrag, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError as fehler:
        log.warning("Mitschnitt nicht geschrieben (%s)", type(fehler).__name__)


def _wegabschnitt(abschnitt: object, oepnv_api: bool) -> dict:
    """Wandelt einen HERE-Abschnitt in einen Wegabschnitt (Abb. 2) um."""
    if not isinstance(abschnitt, dict) or not isinstance(abschnitt.get("polyline"), str):
        raise _Unbrauchbar("Abschnitt ohne Polyline")
    transport = abschnitt.get("transport") if isinstance(abschnitt.get("transport"), dict) else {}
    if oepnv_api:
        typ = abschnitt.get("type")
        if typ == "pedestrian":
            art = ZU_FUSS
        elif typ == "transit":
            art = OEPNV
        else:
            raise _Unbrauchbar(f"unbekannter Abschnittstyp {typ!r}")
    else:
        art = ROUTING_ABSCHNITT.get(transport.get("mode"))
        if art is None:
            raise _Unbrauchbar(f"unbekannter Transportmodus {transport.get('mode')!r}")
    try:
        punkte = dekodiere(abschnitt["polyline"])
    except ValueError as fehler:
        raise _Unbrauchbar(f"Polyline ungültig: {fehler}") from None
    if len(punkte) < 2:
        raise _Unbrauchbar("Verlauf mit weniger als zwei Standorten")
    linie = abfahrtszeit = None
    if art == OEPNV:  # {linie und abfahrtszeit nur bei fortbewegungsart = öffentlicheVerkehrsmittel}
        linie = transport.get("shortName") or transport.get("name")
        abfahrt = abschnitt.get("departure")
        abfahrtszeit = abfahrt.get("time") if isinstance(abfahrt, dict) else None
    return {
        "fortbewegungsart": art,
        "verlauf": [{"breitengrad": lat, "laengengrad": lng} for lat, lng in punkte],
        "linie": linie,
        "abfahrtszeit": abfahrtszeit,
    }


async def ermittle_weg(
    client: httpx.AsyncClient,
    konf: Konfiguration,
    start: dict,
    ziel: dict,
    fortbewegungsart: str,
    abfahrt_ab: dt.datetime,
) -> dict:
    """WegdatenSchnittstelle.ermittleWeg. Aktion 3.3 auf unserer Seite, Aktionen 3.4 und 3.5 im Fremdsystem."""
    oepnv = fortbewegungsart == OEPNV
    parameter = {
        "origin": f"{start['breitengrad']},{start['laengengrad']}",
        "destination": f"{ziel['breitengrad']},{ziel['laengengrad']}",
        "departureTime": abfahrt_ab.isoformat(timespec="seconds"),  # Weg ab dem Zeitpunkt der Anfrage
        "return": "polyline",
    }
    if not oepnv:
        parameter["transportMode"] = HERE_TRANSPORTMODUS[fortbewegungsart]
    url = konf.here_transit_url if oepnv else konf.here_router_url

    if not konf.here_api_key:
        log.warning("HERE-Schlüssel nicht gesetzt: Fremdsystem nicht nutzbar")
        _schreibe_mitschnitt(konf, fortbewegungsart, None, None, "kein HERE-Schlüssel gesetzt, keine Anfrage gesendet")
        raise FremdsystemNichtErreichbar()
    parameter["apiKey"] = konf.here_api_key

    try:
        antwort = await client.get(url, params=parameter, timeout=konf.here_timeout)
    except httpx.HTTPError as fehler:
        # [Fremdsystem nicht erreichbar]. Bewusst nur der Fehlertyp: Die URL enthält den Schlüssel.
        log.warning("HERE nicht erreichbar (%s)", type(fehler).__name__)
        _schreibe_mitschnitt(konf, fortbewegungsart, None, None, type(fehler).__name__)
        raise FremdsystemNichtErreichbar() from None

    status = antwort.status_code
    try:
        daten = antwort.json()
    except ValueError:
        daten = None
    _schreibe_mitschnitt(konf, fortbewegungsart, status, daten)

    if status in (401, 403, 429) or status >= 500:
        log.warning("HERE antwortet mit HTTP %d: als nicht erreichbar gewertet", status)
        raise FremdsystemNichtErreichbar()
    if 400 <= status < 500:
        log.info("HERE lehnt die Wegberechnung ab (HTTP %d)", status)
        raise KeinWegErmittelt(abgelehnt=True)
    if status != 200 or not isinstance(daten, dict) or not isinstance(daten.get("routes"), list):
        log.warning("HERE-Antwort unbrauchbar (HTTP %d)", status)
        raise FremdsystemNichtErreichbar()
    if not daten["routes"]:
        # Aktion 3.4: [kein Weg ermittelt]
        raise KeinWegErmittelt(abgelehnt=False)

    # Aktion 3.5: Wegdaten liefern (erste Route)
    route = daten["routes"][0]
    abschnitte = route.get("sections") if isinstance(route, dict) else None
    try:
        if not isinstance(abschnitte, list) or not abschnitte:
            raise _Unbrauchbar("Route ohne Abschnitte")
        wegabschnitte = [_wegabschnitt(s, oepnv) for s in abschnitte]
    except _Unbrauchbar as grund:
        log.warning("HERE-Antwort unbrauchbar (%s)", grund)
        raise FremdsystemNichtErreichbar() from None
    return {"wegabschnitt": wegabschnitte}
