"""Gemeinsame Hilfen der Test-Runner. Sie sind unabhängig vom Code des Moduls.

Ob ein Restaurant im Blickfeld liegt, rechnen die Tests mit Vincenty auf dem
WGS84-Ellipsoid selbst nach. PostGIS rechnet mit geography ebenfalls auf dem
Ellipsoid. Die Abweichung liegt deshalb im Millimeterbereich.
"""

from __future__ import annotations

import asyncio
import math
import time

import httpx

# WGS84
_A = 6378137.0
_F = 1 / 298.257223563
_B = (1 - _F) * _A


def vincenty(lat1: float, lon1: float, lat2: float, lon2: float) -> tuple[float, float]:
    """Inverse Aufgabe nach Vincenty: Entfernung in Metern und Anfangsazimut in Grad (0 = Nord, im Uhrzeigersinn)."""
    if lat1 == lat2 and lon1 == lon2:
        return 0.0, 0.0
    L = math.radians(lon2 - lon1)
    U1 = math.atan((1 - _F) * math.tan(math.radians(lat1)))
    U2 = math.atan((1 - _F) * math.tan(math.radians(lat2)))
    sinU1, cosU1 = math.sin(U1), math.cos(U1)
    sinU2, cosU2 = math.sin(U2), math.cos(U2)
    lam = L
    for _ in range(200):
        sin_lam, cos_lam = math.sin(lam), math.cos(lam)
        sin_sigma = math.hypot(cosU2 * sin_lam, cosU1 * sinU2 - sinU1 * cosU2 * cos_lam)
        if sin_sigma == 0:
            return 0.0, 0.0
        cos_sigma = sinU1 * sinU2 + cosU1 * cosU2 * cos_lam
        sigma = math.atan2(sin_sigma, cos_sigma)
        sin_alpha = cosU1 * cosU2 * sin_lam / sin_sigma
        cos2_alpha = 1 - sin_alpha**2
        cos_2sm = cos_sigma - 2 * sinU1 * sinU2 / cos2_alpha if cos2_alpha != 0 else 0.0
        C = _F / 16 * cos2_alpha * (4 + _F * (4 - 3 * cos2_alpha))
        lam_alt = lam
        lam = L + (1 - C) * _F * sin_alpha * (
            sigma + C * sin_sigma * (cos_2sm + C * cos_sigma * (-1 + 2 * cos_2sm**2))
        )
        if abs(lam - lam_alt) < 1e-12:
            break
    u2 = cos2_alpha * (_A**2 - _B**2) / _B**2
    A = 1 + u2 / 16384 * (4096 + u2 * (-768 + u2 * (320 - 175 * u2)))
    B = u2 / 1024 * (256 + u2 * (-128 + u2 * (74 - 47 * u2)))
    delta_sigma = B * sin_sigma * (
        cos_2sm
        + B / 4 * (cos_sigma * (-1 + 2 * cos_2sm**2) - B / 6 * cos_2sm * (-3 + 4 * sin_sigma**2) * (-3 + 4 * cos_2sm**2))
    )
    entfernung = _B * A * (sigma - delta_sigma)
    azimut = math.degrees(math.atan2(cosU2 * math.sin(lam), cosU1 * sinU2 - sinU1 * cosU2 * math.cos(lam)))
    return entfernung, azimut % 360.0


def winkelabstand(a: float, b: float) -> float:
    d = (a - b) % 360.0
    return min(d, 360.0 - d)


def pruefe_im_blickfeld(
    standort: dict, blickfeld: dict, punkt: dict, toleranz_m: float = 0.05, toleranz_grad: float = 0.01
) -> tuple[bool, str]:
    """Prüft unabhängig vom Modul, ob punkt im Blickfeld liegt."""
    meter, azimut = vincenty(
        standort["breitengrad"], standort["laengengrad"], punkt["breitengrad"], punkt["laengengrad"]
    )
    if meter > blickfeld["reichweiteInMetern"] + toleranz_m:
        return False, f"Entfernung {meter:.2f} m > Reichweite {blickfeld['reichweiteInMetern']} m"
    if blickfeld["oeffnungswinkelInGrad"] < 360 and meter > 0:
        abweichung = winkelabstand(azimut, blickfeld["blickrichtungInGrad"])
        if abweichung > blickfeld["oeffnungswinkelInGrad"] / 2 + toleranz_grad:
            return False, f"Richtung {azimut:.3f}° weicht {abweichung:.3f}° ab (erlaubt {blickfeld['oeffnungswinkelInGrad'] / 2}°)"
    return True, f"{meter:.1f} m, {azimut:.1f}°"


async def warte_auf_dienst(client: httpx.AsyncClient, url: str, zeitlimit: float = 180.0) -> None:
    """Wartet, bis ein Dienst HTTP-Anfragen beantwortet."""
    ende = time.monotonic() + zeitlimit
    while True:
        try:
            antwort = await client.get(url, timeout=5)
            if antwort.status_code < 500:
                return
        except httpx.HTTPError:
            pass
        if time.monotonic() > ende:
            raise TimeoutError(f"{url} antwortet nicht innerhalb von {zeitlimit:.0f} s")
        await asyncio.sleep(0.5)


async def post_json(client: httpx.AsyncClient, url: str, body: object, **kwargs) -> tuple[int, object]:
    antwort = await client.post(url, json=body, **kwargs)
    try:
        daten = antwort.json()
    except ValueError:
        daten = antwort.text
    return antwort.status_code, daten


def perzentil(werte: list[float], p: float) -> float:
    """Perzentil nach dem Nearest-Rank-Verfahren."""
    if not werte:
        return float("nan")
    sortiert = sorted(werte)
    rang = max(1, math.ceil(p / 100 * len(sortiert)))
    return sortiert[rang - 1]
