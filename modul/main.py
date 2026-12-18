"""RestaurantInTown – Gesamtablauf (Abb. 4) und BasisAppSchnittstelle (Abb. 9).

Betriebsschnittstelle (Abb. 9):
- starten()                 Container starten (docker compose up), Lebenszyklus „lifespan“ unten
- beenden()                 SIGTERM (docker compose stop): uvicorn nimmt keine neuen Verbindungen mehr an
                            und beantwortet die laufenden Anfragen. Danach schließt das Modul einen laufenden
                            SF-01-Lauf vollständig ab.
- stelleIntervallEin(d)     Umgebungsvariable AKTUALISIERUNGSINTERVALL_SEKUNDEN, gilt ab dem nächsten Start

BasisAppSchnittstelle: POST /suche (suche) und POST /weg (ermittleWeg).
"""

from __future__ import annotations

import asyncio
import json
import logging
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse

from . import sf01_aktualisieren, sf02_suchen, sf03_weg
from .datenbank import oeffne_pool, schreibe_laufende, sekunden_bis_intervallablauf
from .konfiguration import lade_konfiguration
from .modelle import Hinweis, Suchanfrage, Suchergebnis, Weganfrage, Wegdaten
from .vereinheitlichung import Vokabular

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
# httpx protokolliert sonst jede URL, bei HERE samt Schlüssel im Query-Parameter
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
log = logging.getLogger("restaurantintown")


async def aktualisierungsschleife(app: FastAPI, stopp: asyncio.Event) -> None:
    """Linker Zweig von Abb. 4: auf den Ablauf des Intervalls warten und SF-01 ausführen."""
    konf, pool = app.state.konf, app.state.pool
    intervall_s = konf.intervall.total_seconds()
    while not stopp.is_set():
        # Aktion 0.2: Aktualisierungsintervall abgelaufen?
        # Es zählt ab dem Ende des letzten Laufs. Gab es noch keinen, gilt es als abgelaufen.
        rest = await sekunden_bis_intervallablauf(pool, konf.instanz, intervall_s)
        if rest is not None and rest > 0:
            try:
                await asyncio.wait_for(stopp.wait(), timeout=rest)
                break  # Beenden angefordert, während auf den Ablauf gewartet wurde
            except TimeoutError:
                pass
            continue  # erneut prüfen
        # Aktion 0.3: SF-01 Restaurant- und Speisekartendaten aktualisieren
        log.info("Aktion 0.3: SF-01 beginnt")
        try:
            await sf01_aktualisieren.aktualisiere(pool, konf, app.state.vokabular, app.state.client)
        except Exception:
            log.exception("SF-01 mit Fehler beendet")
        await schreibe_laufende(pool, konf.instanz)
        log.info("Aktion 0.3: SF-01 beendet")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Betriebsschnittstelle starten()
    konf = lade_konfiguration()  # Aktion 0.1: Eingestelltes Aktualisierungsintervall übernehmen
    log.info("Aktion 0.1: Instanz %s, Aktualisierungsintervall %s, Datenquellen %s",
             konf.instanz, konf.intervall, [q[0] for q in konf.datenquellen])
    app.state.konf = konf
    app.state.pool = await oeffne_pool(konf)
    app.state.vokabular = await Vokabular.lade(app.state.pool)
    app.state.client = httpx.AsyncClient(follow_redirects=False)
    stopp = asyncio.Event()
    # Gabelung in Abb. 4: Aktualisierung (0.2/0.3) läuft parallel zur Annahme von Anfragen (0.4–0.7)
    aufgabe = asyncio.create_task(aktualisierungsschleife(app, stopp), name="aktualisierung")
    try:
        yield
    finally:
        # Aktion 0.8: Beenden angefordert. Wenn uvicorn hier ankommt, nimmt es bereits keine neuen
        # Anfragen mehr an und hat alle laufenden Anfragen beantwortet.
        log.info("Aktion 0.8: Beenden angefordert")
        # Aktion 0.9: Keine neuen Anfragen annehmen und laufende Vorgänge abschließen.
        # Ein laufender SF-01-Lauf wird vollständig abgeschlossen, ein neuer beginnt nicht mehr.
        stopp.set()
        await aufgabe
        await app.state.client.aclose()
        await app.state.pool.close()
        log.info("Aktion 0.9: Modul beendet")


app = FastAPI(
    title="RestaurantInTown",
    summary="Modul für die Basis-App BestFoodInTown (Prototyp der Machbarkeitsstudie)",
    version="0.1.0",
    lifespan=lifespan,
)


async def _lies_json(request: Request) -> object:
    try:
        return json.loads(await request.body())
    except ValueError:
        return None  # wird in 2.1 bzw. 3.1 als ungültig erkannt


@app.post(
    "/suche",
    summary="BasisAppSchnittstelle.suche – passende Restaurants und Essensangebote im Blickfeld (SF-02)",
    responses={200: {"model": Suchergebnis}, 422: {"model": Hinweis, "description": "Abbruch mit Hinweis zur Korrektur"}},
)
async def suche(request: Request) -> JSONResponse:
    anfrage = await _lies_json(request)  # Aktion 0.4: Suchanfrage empfangen
    # Aktion 0.5: SF-02 Passende Restaurants und Essensangebote im Blickfeld suchen
    status, antwort = await sf02_suchen.suche(request.app.state.pool, request.app.state.konf,
                                              request.app.state.vokabular, anfrage)
    return JSONResponse(antwort, status_code=status)


@app.post(
    "/weg",
    summary="BasisAppSchnittstelle.ermittleWeg – Lauf- oder Fahrweg zu einem Restaurant (SF-03)",
    responses={
        200: {"model": Wegdaten},
        422: {"model": Hinweis, "description": "Abbruch mit Hinweis zur Korrektur"},
        503: {"model": Hinweis, "description": "Keine Wegdaten verfügbar"},
    },
)
async def weg(request: Request) -> JSONResponse:
    anfrage = await _lies_json(request)  # Aktion 0.6: Weganfrage empfangen
    # Aktion 0.7: SF-03 Lauf- oder Fahrweg zu einem Restaurant ermitteln
    status, antwort = await sf03_weg.ermittle_weg(request.app.state.pool, request.app.state.konf,
                                                  request.app.state.client, anfrage)
    return JSONResponse(antwort, status_code=status)


def _openapi() -> dict:
    """Schnittstellenbeschreibung mit den Anfragemodellen, die das Modul selbst prüft (2.1, 3.1)."""
    if app.openapi_schema:
        return app.openapi_schema
    schema = get_openapi(title=app.title, version=app.version, summary=app.summary, routes=app.routes)
    komponenten = schema.setdefault("components", {}).setdefault("schemas", {})
    for pfad, modell in (("/suche", Suchanfrage), ("/weg", Weganfrage)):
        teil = modell.model_json_schema(ref_template="#/components/schemas/{model}")
        komponenten.update(teil.pop("$defs", {}))
        komponenten[modell.__name__] = teil
        schema["paths"][pfad]["post"]["requestBody"] = {
            "required": True,
            "content": {"application/json": {"schema": {"$ref": f"#/components/schemas/{modell.__name__}"}}},
        }
    app.openapi_schema = schema
    return schema


app.openapi = _openapi
