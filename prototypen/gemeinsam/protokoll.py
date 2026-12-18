"""Protokoll der Prototypen P1 bis P3.

Jeder Prototyp schreibt nach ergebnisse/ eine Markdown-Datei mit der Tabelle
Testfall | erwartet | Ergebnis | erfüllt und mit den Versionen der Technik.
"""

from __future__ import annotations

import datetime as dt
import importlib.metadata
import json
import platform
import sys
import traceback
from pathlib import Path
from typing import Awaitable, Callable

import psycopg

PAKETE = ["fastapi", "uvicorn", "psycopg", "psycopg-pool", "httpx"]

HERE_SCHNITTSTELLEN = [
    ("HERE Routing API", "v8 (https://router.hereapi.com/v8/routes): zu Fuß, Fahrrad, Auto"),
    ("HERE Public Transit API", "v8 (https://transit.router.hereapi.com/v8/routes): öffentliche Verkehrsmittel"),
]

IMAGES = [
    ("Image Modul und Test-Runner", "python:3.12.7-slim"),
    ("Image Datenbank", "postgres:16-bookworm mit Paket postgresql-16-postgis-3"),
]


def jetzt() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _zelle(text: object) -> str:
    return str(text).replace("|", "\\|").replace("\n", "<br>")


async def ermittle_versionen(datenbank_url: str) -> list[tuple[str, str]]:
    """Versionen der eingesetzten Technik. Die Python-Pakete werden im selben Image wie das Modul gelesen."""
    versionen: list[tuple[str, str]] = [("Python", platform.python_version())]
    for paket in PAKETE:
        try:
            versionen.append((paket, importlib.metadata.version(paket)))
        except importlib.metadata.PackageNotFoundError:
            versionen.append((paket, "nicht installiert"))
    try:
        async with await psycopg.AsyncConnection.connect(datenbank_url) as conn:
            pg = (await (await conn.execute("SHOW server_version")).fetchone())[0]
            postgis = (await (await conn.execute("SELECT postgis_full_version()")).fetchone())[0]
        versionen.append(("PostgreSQL", pg))
        versionen.append(("PostGIS", postgis))
    except Exception as fehler:  # Versionen sind Beiwerk, das Protokoll soll trotzdem entstehen
        versionen.append(("PostgreSQL/PostGIS", f"nicht ermittelbar ({type(fehler).__name__})"))
    versionen.extend(HERE_SCHNITTSTELLEN)
    versionen.extend(IMAGES)
    return versionen


class Protokoll:
    def __init__(self, kennung: str, titel: str, beschreibung: str) -> None:
        self.kennung = kennung
        self.titel = titel
        self.beschreibung = beschreibung
        self.beginn = jetzt()
        self.eintraege: list[dict] = []
        self.abschnitte: list[tuple[str, str]] = []
        self.versionen: list[tuple[str, str]] = []

    # ---- Einträge -------------------------------------------------------------------
    def eintrag(self, testfall: str, erwartet: str, ergebnis: str, erfuellt: bool) -> None:
        self.eintraege.append(
            {"testfall": testfall, "erwartet": erwartet, "ergebnis": ergebnis, "erfuellt": bool(erfuellt)}
        )
        zeichen = "erfüllt" if erfuellt else "NICHT erfüllt"
        print(f"[{self.kennung}] {testfall}: {zeichen} – {ergebnis}", flush=True)

    async def pruefe(
        self,
        testfall: str,
        erwartet: str,
        pruefung: Callable[[], Awaitable[tuple[str, bool]]],
    ) -> bool:
        """Führt eine Prüfung aus. Eine Ausnahme gilt als nicht erfüllt und wird protokolliert."""
        try:
            ergebnis, erfuellt = await pruefung()
        except Exception as fehler:
            traceback.print_exc()
            ergebnis, erfuellt = f"Fehler bei der Ausführung: {type(fehler).__name__}: {fehler}", False
        self.eintrag(testfall, erwartet, ergebnis, erfuellt)
        return erfuellt

    def abschnitt(self, titel: str, text: str) -> None:
        self.abschnitte.append((titel, text))

    @property
    def alle_erfuellt(self) -> bool:
        return bool(self.eintraege) and all(e["erfuellt"] for e in self.eintraege)

    # ---- Zwischenstand (P1 läuft in zwei Teilen) -----------------------------------------
    def als_dict(self) -> dict:
        return {
            "beginn": self.beginn.isoformat(),
            "eintraege": self.eintraege,
            "abschnitte": self.abschnitte,
            "versionen": self.versionen,
        }

    def lade_dict(self, daten: dict) -> None:
        self.beginn = dt.datetime.fromisoformat(daten["beginn"])
        self.eintraege = list(daten["eintraege"])
        self.abschnitte = [tuple(a) for a in daten["abschnitte"]]
        self.versionen = [tuple(v) for v in daten["versionen"]]

    # ---- Ausgabe ------------------------------------------------------------------------
    def schreibe(self, ordner: Path) -> Path:
        ende = jetzt()
        ordner.mkdir(parents=True, exist_ok=True)
        datei = ordner / f"{self.kennung}_protokoll_{ende.strftime('%Y-%m-%d_%H-%M-%S')}.md"
        anzahl = len(self.eintraege)
        erfuellt = sum(1 for e in self.eintraege if e["erfuellt"])
        zeilen = [
            f"# {self.kennung}: {self.titel}",
            "",
            self.beschreibung,
            "",
            f"- Beginn: {self.beginn.isoformat(timespec='seconds')}",
            f"- Ende: {ende.isoformat(timespec='seconds')}",
            f"- Gesamtergebnis: {erfuellt} von {anzahl} Testfällen erfüllt"
            + (" – **alle erfüllt**" if self.alle_erfuellt else " – **nicht alle erfüllt**"),
            "",
            "## Testfälle",
            "",
            "| Testfall | erwartet | Ergebnis | erfüllt |",
            "|---|---|---|---|",
        ]
        for e in self.eintraege:
            zeilen.append(
                f"| {_zelle(e['testfall'])} | {_zelle(e['erwartet'])} | {_zelle(e['ergebnis'])} | "
                f"{'ja' if e['erfuellt'] else '**nein**'} |"
            )
        for titel, text in self.abschnitte:
            zeilen += ["", f"## {titel}", "", text]
        zeilen += ["", "## Versionen der Technik", "", "| Komponente | Version |", "|---|---|"]
        for name, version in self.versionen:
            zeilen.append(f"| {_zelle(name)} | {_zelle(version)} |")
        zeilen.append("")
        datei.write_text("\n".join(zeilen), encoding="utf-8")
        print(f"[{self.kennung}] Protokoll geschrieben: {datei}", flush=True)
        return datei


def kurz(wert: object, laenge: int = 300) -> str:
    text = wert if isinstance(wert, str) else json.dumps(wert, ensure_ascii=False)
    return text if len(text) <= laenge else text[: laenge - 1] + "…"


def beende(protokoll: Protokoll) -> None:
    sys.exit(0 if protokoll.alle_erfuellt else 1)
