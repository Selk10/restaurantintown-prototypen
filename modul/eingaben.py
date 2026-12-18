"""Gemeinsame Prüfungen der Eingaben aus der Basis-App (Aktionen 2.1 und 3.1).

Einschränkungen laut Glossar und Abb. 3:
- Standort: -90 ≤ breitengrad ≤ 90, -180 ≤ laengengrad ≤ 180
- Blickfeld: 0 ≤ blickrichtungInGrad < 360, 0 < oeffnungswinkelInGrad ≤ 360, reichweiteInMetern > 0
- Geldbetrag: betragInEuro ≥ 0
"""

from __future__ import annotations

import math


def ist_zahl(wert: object) -> bool:
    return isinstance(wert, (int, float)) and not isinstance(wert, bool) and math.isfinite(wert)


def unbekannte_felder(objekt: dict, erlaubt: set[str], name: str, fehler: list[str]) -> None:
    for feld in sorted(set(objekt) - erlaubt):
        fehler.append(f"{name}: unbekanntes Feld „{feld}“")


def pruefe_standort(wert: object, name: str, fehler: list[str]) -> dict | None:
    if wert is None:
        fehler.append(f"{name} fehlt")
        return None
    if not isinstance(wert, dict):
        fehler.append(f"{name} muss ein Objekt mit breitengrad und laengengrad sein")
        return None
    unbekannte_felder(wert, {"breitengrad", "laengengrad"}, name, fehler)
    lat, lng = wert.get("breitengrad"), wert.get("laengengrad")
    gueltig = True
    if not ist_zahl(lat) or not -90 <= lat <= 90:
        fehler.append(f"{name}.breitengrad fehlt oder liegt nicht zwischen -90 und 90")
        gueltig = False
    if not ist_zahl(lng) or not -180 <= lng <= 180:
        fehler.append(f"{name}.laengengrad fehlt oder liegt nicht zwischen -180 und 180")
        gueltig = False
    return {"breitengrad": float(lat), "laengengrad": float(lng)} if gueltig else None


def pruefe_blickfeld(wert: object, fehler: list[str]) -> dict | None:
    if wert is None:
        fehler.append("blickfeld fehlt")
        return None
    if not isinstance(wert, dict):
        fehler.append("blickfeld muss ein Objekt sein")
        return None
    unbekannte_felder(wert, {"blickrichtungInGrad", "oeffnungswinkelInGrad", "reichweiteInMetern"}, "blickfeld", fehler)
    richtung = wert.get("blickrichtungInGrad")
    winkel = wert.get("oeffnungswinkelInGrad")
    reichweite = wert.get("reichweiteInMetern")
    gueltig = True
    if not ist_zahl(richtung) or not 0 <= richtung < 360:
        fehler.append("blickfeld.blickrichtungInGrad fehlt oder liegt nicht in 0 bis unter 360")
        gueltig = False
    if not ist_zahl(winkel) or not 0 < winkel <= 360:
        fehler.append("blickfeld.oeffnungswinkelInGrad fehlt oder liegt nicht in über 0 bis 360")
        gueltig = False
    if not ist_zahl(reichweite) or not reichweite > 0:
        fehler.append("blickfeld.reichweiteInMetern fehlt oder ist nicht größer als 0")
        gueltig = False
    if not gueltig:
        return None
    return {"blickrichtungInGrad": float(richtung), "oeffnungswinkelInGrad": float(winkel),
            "reichweiteInMetern": float(reichweite)}


def pruefe_geldbetrag(wert: object, name: str, fehler: list[str]) -> float | None:
    if wert is None:
        return None
    if not isinstance(wert, dict) or set(wert) != {"betragInEuro"}:
        fehler.append(f"{name} muss ein Geldbetrag {{\"betragInEuro\": Zahl}} sein")
        return None
    betrag = wert["betragInEuro"]
    if not ist_zahl(betrag) or betrag < 0:
        fehler.append(f"{name}.betragInEuro muss eine Zahl größer oder gleich 0 sein")
        return None
    return float(betrag)


def hinweis_zur_korrektur(fehler: list[str]) -> str:
    return "Anfrage abgebrochen, bitte korrigieren: " + "; ".join(fehler) + "."
