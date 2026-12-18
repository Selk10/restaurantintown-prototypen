"""P3 – SF-03 Lauf- oder Fahrweg zu einem Restaurant ermitteln (Abb. 7), Testfälle T3-1 bis T3-5.

- modul-p3 fragt das echte HERE an (Routing API v8 und Public Transit API v8). Der Schlüssel kommt aus
  here.env und wird nur zur Laufzeit übergeben. Pro Lauf gehen höchstens 5 Anfragen an HERE:
  T3-2 zu Fuß, T3-2 Fahrrad, T3-2 Auto, T3-3 öffentliche Verkehrsmittel, T3-5.
- modul-p3-ohne-here ist auf einen nicht auflösbaren HERE-Host eingestellt (T3-1, T3-4).
  Bei T3-1 beweist der Korrekturhinweis (HTTP 422, Aktion 3.2) statt des Hinweises „Keine Wegdaten verfügbar“
  (Aktion 3.7), dass Aktion 3.3 nicht erreicht und das Fremdsystem nicht angefragt wurde.
- Im Testbetrieb schreibt modul-p3 je HERE-Aufruf einen Mitschnitt nach ergebnisse/here_mitschnitt/:
  HTTP-Status, Anzahl der Routen und je Abschnitt departure.place.location, arrival.place.location und Polyline.
  Schlüssel und URL stehen nicht darin. Damit werden die Wegdaten der Antwort gegen die HERE-Daten geprüft.

Aufruf: python /prototypen/p3/test_p3.py
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import os
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "gemeinsam"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from hilfen import post_json, vincenty, warte_auf_dienst  # noqa: E402
from protokoll import Protokoll, beende, ermittle_versionen, kurz  # noqa: E402
from test_flexpolyline import pruefe_decoder  # noqa: E402

MODUL = os.environ.get("MODUL_URL", "http://modul-p3:8000")
OHNE_HERE = os.environ.get("MODUL_OHNE_HERE_URL", "http://modul-p3-ohne-here:8000")
DATENBANK = os.environ["DATENBANK_URL"]
MITSCHNITT = Path(os.environ.get("HERE_MITSCHNITT_VERZEICHNIS", "/ergebnisse/here_mitschnitt"))
ERGEBNISSE = Path("/ergebnisse")
MAX_HERE_ANFRAGEN = 5

TEXT_KEIN_WEG = "Keine Wegdaten verfügbar: Das Fremdsystem hat keinen Weg ermittelt."
TEXT_ABGELEHNT = "Keine Wegdaten verfügbar: Das Fremdsystem hat die Wegberechnung abgelehnt."
TEXT_NICHT_ERREICHBAR = "Keine Wegdaten verfügbar: Das Fremdsystem ist nicht erreichbar."

MARIENPLATZ = {"breitengrad": 48.13743, "laengengrad": 11.57549}
NEW_YORK = {"breitengrad": 40.71280, "laengengrad": -74.00600}

PROTOKOLL = Protokoll(
    "P3",
    "SF-03 Lauf- oder Fahrweg zu einem Restaurant ermitteln",
    "Prüft SF-03 (Abb. 7) mit den Testfällen T3-1 bis T3-5 über POST /weg. Neben T3-2 zu Fuß werden auch Fahrrad "
    "und Auto geprüft, weil alle vier Fortbewegungsarten verlangt sind. Fremdsystem ist HERE (Routing API v8, "
    f"Public Transit API v8), höchstens {MAX_HERE_ANFRAGEN} HERE-Anfragen pro Lauf. Zusätzlich wird der "
    "selbst geschriebene Decoder der Flexible Polyline mit dem Beispiel aus der HERE-Spezifikation geprüft.",
)


class HereBudget:
    def __init__(self) -> None:
        self.verbraucht = 0

    def nimm(self) -> None:
        if self.verbraucht >= MAX_HERE_ANFRAGEN:
            raise RuntimeError(f"HERE-Budget von {MAX_HERE_ANFRAGEN} Anfragen erschöpft – Anfrage nicht gesendet")
        self.verbraucht += 1


def mitschnitt_dateien() -> set[Path]:
    return set(MITSCHNITT.glob("*.json")) if MITSCHNITT.is_dir() else set()


def praezision(polyline: str) -> int:
    """Liest nur den Kopf der Flexible Polyline (Version und Header) und daraus die Präzision der Koordinaten."""
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
    werte, wert, verschiebung = [], 0, 0
    for zeichen in polyline:
        z = alphabet.index(zeichen)
        wert |= (z & 0x1F) << verschiebung
        if z & 0x20:
            verschiebung += 5
        else:
            werte.append(wert)
            wert, verschiebung = 0, 0
            if len(werte) == 2:
                return werte[1] & 0x0F
    raise ValueError("Polyline ohne Kopf")


def pruefe_verlauf(wegdaten: dict, mitschnitt: dict, endpunkte_bewerten: bool = True) -> tuple[bool, list[str]]:
    """Verlaufsprüfungen: jeder Verlauf ≥ 2 Punkte, mindestens ein Abschnitt > 2 Punkte, Anzahl und Reihenfolge der
    Abschnitte wie bei HERE, erster und letzter Punkt gleich departure bzw. arrival (nur Rundungsabweichung).

    Mit endpunkte_bewerten=False (T3-3, Public Transit API) wird die Abweichung von Anfang und Ende nur in Metern
    protokolliert, aber nicht bewertet: Dort nennen departure und arrival die Haltestelle, der Verlauf folgt dem Weg."""
    if not endpunkte_bewerten:
        return pruefe_verlauf_ohne_endpunkte(wegdaten, mitschnitt)
    meldungen, ok = [], True
    abschnitte = wegdaten.get("wegabschnitt", [])
    here = mitschnitt.get("abschnitte", [])
    if len(abschnitte) != len(here):
        return False, [f"Anzahl Abschnitte {len(abschnitte)} ≠ HERE {len(here)}"]
    if not any(len(a["verlauf"]) > 2 for a in abschnitte):
        ok = False
        meldungen.append("kein Abschnitt mit mehr als 2 Punkten (Polyline nicht genutzt?)")
    for i, (a, h) in enumerate(zip(abschnitte, here), start=1):
        verlauf = a["verlauf"]
        if len(verlauf) < 2:
            ok = False
            meldungen.append(f"Abschnitt {i}: nur {len(verlauf)} Punkt(e)")
            continue
        toleranz = 0.5 * 10 ** (-praezision(h["polyline"])) + 1e-9
        for name, punkt, ort in (("Anfang", verlauf[0], h["departure_location"]),
                                 ("Ende", verlauf[-1], h["arrival_location"])):
            d_lat = abs(punkt["breitengrad"] - ort["lat"])
            d_lng = abs(punkt["laengengrad"] - ort["lng"])
            if d_lat > toleranz or d_lng > toleranz:
                ok = False
                meldungen.append(f"Abschnitt {i} {name}: Abweichung {d_lat:.7f}/{d_lng:.7f}° > {toleranz:.7f}°")
        meldungen.append(f"A{i} {a['fortbewegungsart']}: {len(verlauf)} Punkte, Anfang/Ende ≤ {toleranz:.6f}°")
    return ok, meldungen


def pruefe_verlauf_ohne_endpunkte(wegdaten: dict, mitschnitt: dict) -> tuple[bool, list[str]]:
    """Wie pruefe_verlauf, aber Anfang und Ende werden nur in Metern (Vincenty) protokolliert, nicht bewertet."""
    meldungen, ok = [], True
    abschnitte = wegdaten.get("wegabschnitt", [])
    here = mitschnitt.get("abschnitte", [])
    if len(abschnitte) != len(here):
        return False, [f"Anzahl Abschnitte {len(abschnitte)} ≠ HERE {len(here)}"]
    if not any(len(a["verlauf"]) > 2 for a in abschnitte):
        ok = False
        meldungen.append("kein Abschnitt mit mehr als 2 Punkten (Polyline nicht genutzt?)")
    for i, (a, h) in enumerate(zip(abschnitte, here), start=1):
        verlauf = a["verlauf"]
        if len(verlauf) < 2:
            ok = False
            meldungen.append(f"Abschnitt {i}: nur {len(verlauf)} Punkt(e)")
            continue
        abstaende = []
        for name, punkt, ort in (("Anfang", verlauf[0], h["departure_location"]),
                                 ("Ende", verlauf[-1], h["arrival_location"])):
            meter, _ = vincenty(punkt["breitengrad"], punkt["laengengrad"], ort["lat"], ort["lng"])
            abstaende.append(f"{name} {meter:.1f} m")
        meldungen.append(f"A{i} {a['fortbewegungsart']}: {len(verlauf)} Punkte, Abweichung zu departure/arrival "
                         f"(nur protokolliert): {', '.join(abstaende)}")
    return ok, meldungen


async def main() -> None:
    budget = HereBudget()
    async with httpx.AsyncClient(timeout=httpx.Timeout(60, connect=10)) as client:
        await warte_auf_dienst(client, f"{MODUL}/openapi.json")
        await warte_auf_dienst(client, f"{OHNE_HERE}/openapi.json")
        PROTOKOLL.versionen = await ermittle_versionen(DATENBANK)

        # ---- Decoder der Flexible Polyline -----------------------------------------------------
        async def decoder() -> tuple[str, bool]:
            return pruefe_decoder()

        await PROTOKOLL.pruefe(
            "Polyline-Decoder",
            "Der selbst geschriebene Decoder liefert für das Beispiel der HERE-Spezifikation genau die Koordinaten der "
            "Spezifikation und lehnt ungültige Polylines ab.",
            decoder,
        )

        # ---- Restaurants des Testbestands über /suche ermitteln (SF-01 von modul-p3 hat sie geladen) -----
        ids: dict[str, int] = {}
        for _ in range(240):
            status, daten = await post_json(client, f"{MODUL}/suche", {
                "standort": MARIENPLATZ,
                "blickfeld": {"blickrichtungInGrad": 0, "oeffnungswinkelInGrad": 360, "reichweiteInMetern": 10000},
            })
            if status == 200:
                ids = {r["name"]: r["id"] for r in daten["passendesRestaurant"]}
                if len(ids) >= 3:
                    break
            await asyncio.sleep(0.5)
        viktualienmarkt = ids.get("Wirtshaus am Viktualienmarkt")
        biergarten = ids.get("Biergarten am Chinesischen Turm")
        olympiapark = ids.get("Trattoria am Olympiapark")
        if None in (viktualienmarkt, biergarten, olympiapark):
            PROTOKOLL.eintrag("Vorbereitung", "Testrestaurants aus daten/p3 im Bestand",
                              f"gefunden: {sorted(ids)}", False)

        MITSCHNITT.mkdir(parents=True, exist_ok=True)
        for alt in MITSCHNITT.glob("*.json"):
            alt.unlink()

        # ---- T3-1 --------------------------------------------------------------------------
        async def t3_1() -> tuple[str, bool]:
            gueltig = {"startstandort": MARIENPLATZ, "zielrestaurant": viktualienmarkt, "fortbewegungsart": "zuFuss"}
            faelle = {
                "Startstandort fehlt": {k: v for k, v in gueltig.items() if k != "startstandort"},
                "Startstandort ungültig (Breitengrad 95)": {**gueltig, "startstandort": {"breitengrad": 95, "laengengrad": 11.5}},
                "Zielrestaurant fehlt": {k: v for k, v in gueltig.items() if k != "zielrestaurant"},
                "Zielrestaurant unbekannt": {**gueltig, "zielrestaurant": 987654321},
                "Fortbewegungsart fehlt": {k: v for k, v in gueltig.items() if k != "fortbewegungsart"},
                "Fortbewegungsart ungültig": {**gueltig, "fortbewegungsart": "teleportation"},
            }
            vorher = mitschnitt_dateien()
            teile, ok = [], True
            for name, body in faelle.items():
                status, daten = await post_json(client, f"{OHNE_HERE}/weg", body)
                hinweis = daten.get("hinweis") if isinstance(daten, dict) else None
                fall_ok = (status == 422 and isinstance(hinweis, str) and hinweis != ""
                           and not hinweis.startswith("Keine Wegdaten verfügbar") and "wegabschnitt" not in daten)
                ok &= fall_ok
                teile.append(f"{name}: HTTP {status} „{kurz(hinweis, 120)}“")
            kein_mitschnitt = mitschnitt_dateien() == vorher
            return "; ".join(teile) + f"; kein HERE-Mitschnitt entstanden: {kein_mitschnitt}", ok and kein_mitschnitt

        await PROTOKOLL.pruefe(
            "T3-1",
            "Startstandort, Zielrestaurant oder Fortbewegungsart fehlt oder ist ungültig: Die Wegabfrage bricht mit einem "
            "Hinweis zur Korrektur ab (HTTP 422). Das Fremdsystem wird nicht angefragt. Nachweis: Gesendet wird an die "
            "Instanz mit nicht erreichbarem HERE. Hätte sie HERE angefragt, käme der Hinweis aus 3.7 statt aus 3.2.",
            t3_1,
        )

        # ---- T3-4 --------------------------------------------------------------------------
        async def t3_4() -> tuple[str, bool]:
            status, daten = await post_json(client, f"{OHNE_HERE}/weg", {
                "startstandort": MARIENPLATZ, "zielrestaurant": viktualienmarkt, "fortbewegungsart": "zuFuss"})
            hinweis = daten.get("hinweis") if isinstance(daten, dict) else None
            return f"HTTP {status}, Hinweis „{hinweis}“", status == 503 and hinweis == TEXT_NICHT_ERREICHBAR

        await PROTOKOLL.pruefe(
            "T3-4",
            f"Das Fremdsystem ist nicht erreichbar (HERE-Host nicht auflösbar): Die Wegabfrage bricht ab (HTTP 503) mit "
            f"dem Hinweis „{TEXT_NICHT_ERREICHBAR}“",
            t3_4,
        )

        # ---- Anfragen an das echte HERE -------------------------------------------------------
        async def weg_ueber_here(body: dict) -> tuple[int, object, dict | None, str]:
            budget.nimm()
            vorher = mitschnitt_dateien()
            status, daten = await post_json(client, f"{MODUL}/weg", body)
            neu = sorted(mitschnitt_dateien() - vorher)
            if len(neu) != 1:
                return status, daten, None, f"{len(neu)} neue Mitschnitt-Dateien statt genau 1"
            return status, daten, json.loads(neu[0].read_text(encoding="utf-8")), ""

        def gemeinsame_pruefung(status, daten, mitschnitt, problem, endpunkte_bewerten=True) -> tuple[bool, list[str]]:
            if status != 200:
                return False, [f"HTTP {status}: {kurz(daten, 200)}"]
            if problem or mitschnitt is None:
                return False, [problem or "kein Mitschnitt"]
            if mitschnitt.get("http_status") != 200:
                return False, [f"HERE-Status laut Mitschnitt: {mitschnitt.get('http_status')}"]
            if len(daten.get("wegabschnitt", [])) < 1:
                return False, ["keine Wegabschnitte"]
            return pruefe_verlauf(daten, mitschnitt, endpunkte_bewerten)

        async def t3_2(art: str) -> tuple[str, bool]:
            status, daten, mitschnitt, problem = await weg_ueber_here(
                {"startstandort": MARIENPLATZ, "zielrestaurant": biergarten, "fortbewegungsart": art})
            ok, meldungen = gemeinsame_pruefung(status, daten, mitschnitt, problem)
            if ok:
                abschnitte = daten["wegabschnitt"]
                arten = [a["fortbewegungsart"] for a in abschnitte]
                passend = art in arten
                ohne_linie = all(a["linie"] is None and a["abfahrtszeit"] is None
                                 for a in abschnitte if a["fortbewegungsart"] != "oeffentlicheVerkehrsmittel")
                ok = passend and ohne_linie
                meldungen.insert(0, f"HTTP 200, {len(abschnitte)} Wegabschnitt(e) {arten}; Fortbewegungsart {art} "
                                    f"enthalten: {passend}; ohne Linie/Abfahrtszeit: {ohne_linie}")
            return "; ".join(meldungen), ok

        erwartet_t3_2 = ("Gültige Anfrage ({}) Marienplatz → Biergarten am Chinesischen Turm: Die Basis-App erhält "
                         "Wegdaten mit mindestens einem Wegabschnitt der gewählten Fortbewegungsart. Verlaufsprüfung "
                         "gegen den HERE-Mitschnitt: jeder Verlauf ≥ 2 Punkte, mindestens ein Abschnitt > 2 Punkte, Anzahl "
                         "und Reihenfolge der Abschnitte wie bei HERE, Anfang und Ende gleich departure bzw. arrival "
                         "(nur Rundungsabweichung der Polyline).")
        await PROTOKOLL.pruefe("T3-2 zu Fuß", erwartet_t3_2.format("zu Fuß"), lambda: t3_2("zuFuss"))
        await PROTOKOLL.pruefe("T3-2 Fahrrad", erwartet_t3_2.format("Fahrrad"), lambda: t3_2("fahrrad"))
        await PROTOKOLL.pruefe("T3-2 Auto", erwartet_t3_2.format("Auto"), lambda: t3_2("auto"))

        # ---- T3-3 --------------------------------------------------------------------------
        async def t3_3() -> tuple[str, bool]:
            anfragezeitpunkt = dt.datetime.now(dt.timezone.utc)
            status, daten, mitschnitt, problem = await weg_ueber_here(
                {"startstandort": MARIENPLATZ, "zielrestaurant": olympiapark,
                 "fortbewegungsart": "oeffentlicheVerkehrsmittel"})
            ok, meldungen = gemeinsame_pruefung(status, daten, mitschnitt, problem, endpunkte_bewerten=False)
            if status == 200 and isinstance(daten, dict) and daten.get("wegabschnitt"):
                abschnitte = daten["wegabschnitt"]
                oev = [a for a in abschnitte if a["fortbewegungsart"] == "oeffentlicheVerkehrsmittel"]
                fuss = [a for a in abschnitte if a["fortbewegungsart"] == "zuFuss"]
                oev_ok = bool(oev) and all(isinstance(a["linie"], str) and a["linie"] and a["abfahrtszeit"] for a in oev)
                ab_anfrage = oev_ok and all(
                    dt.datetime.fromisoformat(a["abfahrtszeit"]) >= anfragezeitpunkt - dt.timedelta(seconds=60) for a in oev
                )
                fuss_ok = all(a["linie"] is None and a["abfahrtszeit"] is None for a in fuss)
                ok = ok and oev_ok and ab_anfrage and fuss_ok
                meldungen.insert(0, (
                    f"Abschnitte: {[(a['fortbewegungsart'], a['linie'], a['abfahrtszeit']) for a in abschnitte]}; "
                    f"ÖPNV-Abschnitte mit Linie und Abfahrtszeit: {oev_ok}; Abfahrten ab Anfragezeitpunkt "
                    f"{anfragezeitpunkt.isoformat(timespec='seconds')} (−60 s Rundung): {ab_anfrage}; "
                    f"Fußabschnitte ohne Linie/Abfahrtszeit: {fuss_ok}"))
            return "; ".join(meldungen), ok

        await PROTOKOLL.pruefe(
            "T3-3",
            "Gültige Anfrage mit öffentlichen Verkehrsmitteln (Marienplatz → Trattoria am Olympiapark): Die Wegdaten "
            "gelten ab dem Anfragezeitpunkt. Abschnitte mit öffentlichen Verkehrsmitteln haben Linie und Abfahrtszeit, "
            "Abschnitte zu Fuß nicht. Dazu die Verlaufsprüfung wie bei T3-2, nur die Abweichung von Anfang und Ende zu "
            "departure bzw. arrival wird in Metern protokolliert und nicht bewertet (die Public Transit API nennt dort "
            "die Haltestelle, der Verlauf folgt dem Weg).",
            t3_3,
        )

        # ---- T3-5 --------------------------------------------------------------------------
        async def t3_5() -> tuple[str, bool]:
            status, daten, mitschnitt, problem = await weg_ueber_here(
                {"startstandort": NEW_YORK, "zielrestaurant": viktualienmarkt, "fortbewegungsart": "auto"})
            hinweis = daten.get("hinweis") if isinstance(daten, dict) else None
            here_status = mitschnitt.get("http_status") if mitschnitt else None
            routen = mitschnitt.get("routen_anzahl") if mitschnitt else None
            ok = (status == 503 and hinweis == TEXT_KEIN_WEG and not problem
                  and here_status == 200 and routen == 0)
            return (f"HTTP {status}, Hinweis „{hinweis}“; HERE laut Mitschnitt: HTTP {here_status}, Routen: {routen}"
                    + (f"; {problem}" if problem else "")), ok

        await PROTOKOLL.pruefe(
            "T3-5",
            "Das Fremdsystem ermittelt keinen Weg (Auto von New York nach München): Die Wegabfrage bricht ab (HTTP 503) "
            f"mit dem Hinweis „{TEXT_KEIN_WEG}“. Erfüllt nur, wenn HERE wirklich mit HTTP 200 und einer leeren "
            "routes-Liste geantwortet hat.",
            t3_5,
        )

    PROTOKOLL.abschnitt(
        "HERE-Anfragen",
        f"An HERE gesendet: {budget.verbraucht} von höchstens {MAX_HERE_ANFRAGEN} Anfragen. Die Mitschnitte liegen in "
        "ergebnisse/here_mitschnitt/ (in .gitignore).",
    )
    PROTOKOLL.schreibe(ERGEBNISSE)
    beende(PROTOKOLL)


if __name__ == "__main__":
    asyncio.run(main())
