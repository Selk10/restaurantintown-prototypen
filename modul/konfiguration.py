"""Einstellungen des Moduls aus Umgebungsvariablen.

Die Einstellungen werden nur beim Start gelesen. Ein geändertes Aktualisierungsintervall gilt deshalb
ab dem nächsten Start (Betriebsschnittstelle, Kap. 6.1).
"""

from __future__ import annotations

import datetime as dt
import os
from dataclasses import dataclass, field
from pathlib import Path

STANDARD_INTERVALL_SEKUNDEN = 7 * 24 * 3600  # eine Woche (Glossar: Aktualisierungsintervall)


@dataclass(frozen=True)
class Konfiguration:
    instanz: str
    datenbank_url: str = field(repr=False)
    intervall: dt.timedelta
    datenquellen: tuple[tuple[str, str], ...]
    datenquelle_timeout: float
    here_router_url: str
    here_transit_url: str
    here_api_key: str = field(repr=False)
    here_timeout: float
    here_mitschnitt: Path | None
    pool_max: int


def _datenquellen(text: str) -> tuple[tuple[str, str], ...]:
    """DATENQUELLEN="name=url,name=url". Die Reihenfolge ist die Bearbeitungsreihenfolge in SF-01."""
    quellen = []
    for teil in filter(None, (t.strip() for t in text.split(","))):
        name, _, url = teil.partition("=")
        if not name.strip() or not url.strip():
            raise ValueError(f"Datenquelle ungültig eingetragen: {teil!r} (erwartet name=url)")
        quellen.append((name.strip(), url.strip()))
    namen = [q[0] for q in quellen]
    if len(set(namen)) != len(namen):
        raise ValueError("Datenquellen dürfen sich nicht überschneiden (Name doppelt)")
    return tuple(quellen)


def lade_konfiguration() -> Konfiguration:
    intervall = float(os.environ.get("AKTUALISIERUNGSINTERVALL_SEKUNDEN", STANDARD_INTERVALL_SEKUNDEN))
    if not intervall > 0:  # Betriebsschnittstelle: {intervall > 0}
        raise ValueError("AKTUALISIERUNGSINTERVALL_SEKUNDEN muss größer als 0 sein")
    mitschnitt = os.environ.get("HERE_MITSCHNITT_VERZEICHNIS", "").strip()
    return Konfiguration(
        instanz=os.environ.get("MODUL_INSTANZ", "restaurantintown"),
        datenbank_url=os.environ["DATENBANK_URL"],
        intervall=dt.timedelta(seconds=intervall),
        datenquellen=_datenquellen(os.environ.get("DATENQUELLEN", "")),
        datenquelle_timeout=float(os.environ.get("DATENQUELLE_TIMEOUT_SEKUNDEN", "30")),
        here_router_url=os.environ.get("HERE_ROUTER_URL", "https://router.hereapi.com/v8/routes"),
        here_transit_url=os.environ.get("HERE_TRANSIT_URL", "https://transit.router.hereapi.com/v8/routes"),
        here_api_key=os.environ.get("HERE_API_KEY", "").strip(),
        here_timeout=float(os.environ.get("HERE_TIMEOUT_SEKUNDEN", "15")),
        here_mitschnitt=Path(mitschnitt) if mitschnitt else None,
        pool_max=int(os.environ.get("DB_POOL_MAX", "20")),
    )
