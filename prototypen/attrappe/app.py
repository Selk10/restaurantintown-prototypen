"""Attrappe für die Fremdsysteme der Prototypen (reine Testinfrastruktur, kein Teil des Moduls).

1. Datenquellen (DatenquellenSchnittstelle): GET /quellen/{satz}/{name}
   Liefert daten/{satz}/{phase}/{name}.json. Gibt es keinen Phasenordner, dann daten/{satz}/{name}.json.
   - {name}.nicht_erreichbar vorhanden: Die Antwort kommt erst nach ATTRAPPE_VERZOEGERUNG_NICHT_ERREICHBAR
     Sekunden, also nach dem Timeout des Moduls. Für das Modul ist die Quelle damit nicht erreichbar.
   - Der Dateiinhalt wird unverändert ausgeliefert, auch wenn er unbrauchbar ist (T1-6).
   Jeder Abruf wird mit Zeitpunkt und Phase protokolliert (GET /steuerung/abrufe).
   Die Phase wird mit POST /steuerung/phase umgeschaltet (P2).

2. HERE-Stub (nur P1, G-3): GET /here/v8/routes und /here/transit/v8/routes
   Antwortet nach ATTRAPPE_HERE_VERZOEGERUNG Sekunden mit einem festen Weg im HERE-v8-Format.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import os
import re
import time
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response

DATEN = Path(os.environ.get("ATTRAPPE_DATEN", "/daten"))
VERZOEGERUNG_NICHT_ERREICHBAR = float(os.environ.get("ATTRAPPE_VERZOEGERUNG_NICHT_ERREICHBAR", "10"))
HERE_VERZOEGERUNG = float(os.environ.get("ATTRAPPE_HERE_VERZOEGERUNG", "1.0"))

# Beispiel aus der Spezifikation der Flexible Polyline (github.com/heremaps/flexible-polyline)
STUB_POLYLINE = "BFoz5xJ67i1B1B7PzIhaxL7Y"
STUB_START = {"lat": 50.10228, "lng": 8.69821}
STUB_ZIEL = {"lat": 50.09878, "lng": 8.68752}

NAME_MUSTER = re.compile(r"^[A-Za-z0-9_\-]+$")

zustand = {"phase": os.environ.get("ATTRAPPE_PHASE", "T1-1")}
abrufe: list[dict] = []

app = FastAPI(title="Attrappe Datenquellen und HERE-Stub")


@app.get("/quellen/{satz}/{name}")
async def quelle(satz: str, name: str) -> Response:
    if not NAME_MUSTER.match(satz) or not NAME_MUSTER.match(name):
        raise HTTPException(404)
    phase = zustand["phase"]
    abrufe.append({"satz": satz, "quelle": name, "phase": phase, "zeit": time.time()})
    basis = DATEN / satz
    ordner = basis / phase if (basis / phase).is_dir() else basis
    if (ordner / f"{name}.nicht_erreichbar").exists():
        await asyncio.sleep(VERZOEGERUNG_NICHT_ERREICHBAR)
        return Response(status_code=504)
    datei = ordner / f"{name}.json"
    if not datei.is_file():
        return Response(status_code=404)
    return Response(content=datei.read_bytes(), media_type="application/json")


@app.post("/steuerung/phase")
async def setze_phase(request: Request) -> dict:
    daten = await request.json()
    phase = daten.get("phase") if isinstance(daten, dict) else None
    if not isinstance(phase, str) or not NAME_MUSTER.match(phase):
        raise HTTPException(422, "phase fehlt oder ist ungültig")
    zustand["phase"] = phase
    return {"phase": phase, "zeit": time.time()}


@app.get("/steuerung/abrufe")
async def liste_abrufe() -> dict:
    return {"phase": zustand["phase"], "jetzt": time.time(), "abrufe": abrufe}


async def _here_stub(request: Request) -> JSONResponse:
    await asyncio.sleep(HERE_VERZOEGERUNG)
    modus = request.query_params.get("transportMode", "pedestrian")
    jetzt = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    abschnitt = {
        "id": "stub-1",
        "type": "pedestrian" if modus == "pedestrian" else "vehicle",
        "departure": {"time": jetzt, "place": {"type": "place", "location": STUB_START}},
        "arrival": {"time": jetzt, "place": {"type": "place", "location": STUB_ZIEL}},
        "polyline": STUB_POLYLINE,
        "transport": {"mode": modus},
    }
    return JSONResponse({"routes": [{"id": "stub", "sections": [abschnitt]}]})


@app.get("/here/v8/routes")
async def here_routing(request: Request) -> JSONResponse:
    return await _here_stub(request)


@app.get("/here/transit/v8/routes")
async def here_transit(request: Request) -> JSONResponse:
    return await _here_stub(request)
