"""Decoder für die HERE Flexible Polyline (selbst geschrieben, weil requirements.txt fest vorgegeben ist).

Spezifikation: https://github.com/heremaps/flexible-polyline
- Zeichen aus dem Alphabet A–Z a–z 0–9 - _ tragen je 5 Datenbits. Bit 0x20 bedeutet: weiteres Zeichen folgt.
  Die Teile kommen niederwertigste zuerst.
- Erster Wert: Version (nur 1 definiert). Zweiter Wert: Header mit Präzision (Bits 0–3),
  Typ der dritten Dimension (Bits 4–6) und deren Präzision (Bits 7–10).
- Danach folgen vorzeichenbehaftete Werte (ZigZag): der erste Punkt absolut, alle weiteren als Differenz.
  Koordinaten sind mit 10^Präzision multipliziert und gerundet.
"""

from __future__ import annotations

ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
_WERT = {zeichen: i for i, zeichen in enumerate(ALPHABET)}


def _vorzeichenlose_werte(polyline: str) -> list[int]:
    werte: list[int] = []
    wert = verschiebung = 0
    offen = False
    for zeichen in polyline:
        if zeichen not in _WERT:
            raise ValueError(f"ungültiges Zeichen in Polyline: {zeichen!r}")
        teil = _WERT[zeichen]
        wert |= (teil & 0x1F) << verschiebung
        if teil & 0x20:
            verschiebung += 5
            offen = True
        else:
            werte.append(wert)
            wert = verschiebung = 0
            offen = False
    if offen:
        raise ValueError("Polyline endet mitten in einem Wert")
    return werte


def _mit_vorzeichen(wert: int) -> int:
    return -((wert + 1) >> 1) if wert & 1 else wert >> 1


def praezision(polyline: str) -> int:
    werte = _vorzeichenlose_werte(polyline)
    if len(werte) < 2:
        raise ValueError("Polyline ohne Header")
    return werte[1] & 0x0F


def dekodiere(polyline: str) -> list[tuple[float, float]]:
    """Liefert die Punkte als (Breitengrad, Längengrad). Eine dritte Dimension wird überlesen."""
    werte = _vorzeichenlose_werte(polyline)
    if len(werte) < 2:
        raise ValueError("Polyline ohne Version oder Header")
    version, header = werte[0], werte[1]
    if version != 1:
        raise ValueError(f"nicht unterstützte Polyline-Version {version}")
    faktor = 10 ** (header & 0x0F)
    dritte_dimension = (header >> 4) & 0x07
    schritt = 3 if dritte_dimension else 2
    daten = werte[2:]
    if not daten or len(daten) % schritt:
        raise ValueError("Polyline unvollständig")
    punkte: list[tuple[float, float]] = []
    lat = lng = 0
    for i in range(0, len(daten), schritt):
        lat += _mit_vorzeichen(daten[i])
        lng += _mit_vorzeichen(daten[i + 1])
        punkte.append((lat / faktor, lng / faktor))
    return punkte
