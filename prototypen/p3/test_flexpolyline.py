"""Test des selbst geschriebenen Decoders für die HERE Flexible Polyline (modul/flexpolyline.py).

Grundlage ist das Beispiel aus der Spezifikation (https://github.com/heremaps/flexible-polyline, README,
Abschnitt „Example“):
    Eingabe (Präzision 5, keine dritte Dimension):
        (50.10228, 8.69821), (50.10201, 8.69567), (50.10063, 8.69150), (50.09878, 8.68752)
    Kodiert: BFoz5xJ67i1B1B7PzIhaxL7Y
Eigenständig ausführbar: python /prototypen/p3/test_flexpolyline.py
"""

from __future__ import annotations

import sys

sys.path.insert(0, "/app")  # Modulcode im Image

SPEZ_POLYLINE = "BFoz5xJ67i1B1B7PzIhaxL7Y"
SPEZ_PUNKTE = [(50.10228, 8.69821), (50.10201, 8.69567), (50.10063, 8.69150), (50.09878, 8.68752)]


def pruefe_decoder() -> tuple[str, bool]:
    from modul.flexpolyline import dekodiere

    punkte = dekodiere(SPEZ_POLYLINE)
    gleich = len(punkte) == len(SPEZ_PUNKTE) and all(
        abs(p[0] - s[0]) < 1e-9 and abs(p[1] - s[1]) < 1e-9 for p, s in zip(punkte, SPEZ_PUNKTE)
    )
    # Ungültige Eingaben müssen abgelehnt werden, statt stillschweigend falsche Punkte zu liefern
    abgelehnt = []
    for kaputt in ["", "B", "BFoz5xJ67i1B1B7PzIhaxL7", "BFoz5xJ67i1B1B7PzIhaxL7Y!"]:
        try:
            dekodiere(kaputt)
            abgelehnt.append(False)
        except ValueError:
            abgelehnt.append(True)
    ok = gleich and all(abgelehnt)
    return (f"„{SPEZ_POLYLINE}“ dekodiert zu {punkte}; erwartet laut Spezifikation {SPEZ_PUNKTE}; "
            f"übereinstimmend: {gleich}; ungültige Eingaben abgelehnt: {sum(abgelehnt)}/{len(abgelehnt)}"), ok


if __name__ == "__main__":
    text, erfuellt = pruefe_decoder()
    print(text)
    sys.exit(0 if erfuellt else 1)
