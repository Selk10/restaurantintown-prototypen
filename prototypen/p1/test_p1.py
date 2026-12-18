"""P1 – Gesamtablauf (Abb. 4) und SF-02 (Abb. 6) mit Lasttest nach dem Mengengerüst (Kap. 7.2).

Aufruf im Container (gestartet von prototypen/p1/ausfuehren.sh):
    python /prototypen/p1/test_p1.py teil1   G-1, G-2, T2-1 bis T2-4, Lasttest-Befüllung, G-3, Lasttest
    python /prototypen/p1/test_p1.py g4      G-4 (Beenden). Das Host-Skript stoppt währenddessen das Modul.

Die Tests sprechen das Modul nur über seine HTTP-Schnittstelle an (BasisAppSchnittstelle).
Die Datenbank wird nur gelesen, um Vorbedingungen herzustellen (T2-3, Lasttest) und um das
Ende eines Aktualisierungslaufs festzustellen (G-1).
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import os
import random
import statistics
import sys
import time
from pathlib import Path

import httpx
import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "gemeinsam"))
from hilfen import perzentil, post_json, pruefe_im_blickfeld, warte_auf_dienst  # noqa: E402
from protokoll import Protokoll, beende, ermittle_versionen, kurz  # noqa: E402

MODUL = os.environ.get("MODUL_URL", "http://modul-p1:8000")
ATTRAPPE = os.environ.get("ATTRAPPE_URL", "http://attrappe:8080")
DATENBANK = os.environ["DATENBANK_URL"]
INSTANZ = os.environ.get("MODUL_INSTANZ", "modul-p1")
INTERVALL = float(os.environ.get("INTERVALL_SEKUNDEN", "15"))
MODUL_START = float(os.environ.get("MODUL_START", "0") or 0)

DATEN = Path("/daten/p1")
ERGEBNISSE = Path("/ergebnisse")
ZWISCHENSTAND = ERGEBNISSE / ".p1_teil1.json"
BEREIT = ERGEBNISSE / ".p1_g4_bereit"

QUELLE = "p1_quelle"

# Suchstandort und Blickfeld für T2-1 bis T2-4: München, Marienplatz, Blick nach Osten
STANDORT = {"breitengrad": 48.13743, "laengengrad": 11.57549}
BLICKFELD = {"blickrichtungInGrad": 90, "oeffnungswinkelInGrad": 90, "reichweiteInMetern": 500}

# Erwartete Treffer laut daten/p1 (Lage zum Standort von Hand nachgerechnet und im Test zusätzlich per Vincenty geprüft)
ERWARTET_T2_2 = {
    "Trattoria Est": {"Pizza Margherita", "Pasta Arrabbiata", "Insalata Vegana"},
    "Bowl Bar": {"Tofu Bowl", "Brokkoli Bowl", "Lachs Bowl"},
    "Leere Küche": set(),
    "Altes Wirtshaus": {"Gemüsecurry", "Schweinebraten"},
}
FILTER_T2_3 = {"gewuenschteErnaehrungsart": ["vegan"], "ausgeschlossenesAllergen": ["Sesam"]}
ERWARTET_T2_3 = {
    "Trattoria Est": {"Pasta Arrabbiata", "Insalata Vegana"},
    "Bowl Bar": {"Brokkoli Bowl"},
    "Altes Wirtshaus": {"Gemüsecurry"},
}
VERALTET = "Altes Wirtshaus"

# Weitere Fälle zu T2-3: je ein Filter, gleicher Standort und gleiches Blickfeld wie T2-2.
# Im Blickfeld liegen (siehe ERWARTET_T2_2, daten/p1/p1_quelle.json und t2-3_veraltetes_restaurant.sql):
#   Trattoria Est (Küche Italienisch):  Pizza Margherita 8,50 € [Tomate, Mozzarella, Basilikum | Pizza],
#                                       Pasta Arrabbiata 9,00 € [Nudeln, Tomate, Knoblauch | Pasta],
#                                       Insalata Vegana 7,00 € [Tomate, Gurke, Avocado | Salat]
#   Bowl Bar (Küche Asiatisch):         Tofu Bowl 11,00 € [Tofu, Reis | Bowl], Brokkoli Bowl 10,50 € [Brokkoli, Reis | Bowl],
#                                       Lachs Bowl 13,00 € [Lachs, Reis | Bowl]
#   Altes Wirtshaus (Küche Deutsch):    Gemüsecurry 9,50 € [Kartoffel, Linsen | Curry],
#                                       Schweinebraten 14,00 € [Schweinefleisch, Kartoffel | Hauptgericht]
#   Leere Küche:                        keine Angebote, erscheint daher bei gesetztem Filter nie
# Regeln (sf02_suchen.py): Innerhalb eines Filters genügt ein Treffer. Preisgrenzen gehören dazu. Bevorzugte und
# abgelehnte Kategorien gelten auch für die Küchenrichtung des Restaurants.
FAELLE_T2_3 = [
    (
        "T2-3 (Preisspanne mit Treffern)",
        {"mindestpreis": {"betragInEuro": 9.00}, "hoechstpreis": {"betragInEuro": 11.00}},
        "Preisspanne 9,00 € bis 11,00 €, beide Grenzen eingeschlossen: Pasta Arrabbiata (9,00, Untergrenze), "
        "Gemüsecurry (9,50), Brokkoli Bowl (10,50) und Tofu Bowl (11,00, Obergrenze) passen; Pizza Margherita (8,50), "
        "Insalata Vegana (7,00), Lachs Bowl (13,00) und Schweinebraten (14,00) nicht.",
        {
            "Trattoria Est": {"Pasta Arrabbiata"},
            "Bowl Bar": {"Tofu Bowl", "Brokkoli Bowl"},
            "Altes Wirtshaus": {"Gemüsecurry"},
        },
    ),
    (
        "T2-3 (bevorzugte Zutat)",
        {"bevorzugteZutat": ["Mozzarella", "Linsen"]},
        "Bevorzugte Zutaten Mozzarella oder Linsen, eine genügt: nur Pizza Margherita (Mozzarella) und Gemüsecurry "
        "(Linsen). Die Bowl Bar hat kein passendes Angebot und fehlt.",
        {
            "Trattoria Est": {"Pizza Margherita"},
            "Altes Wirtshaus": {"Gemüsecurry"},
        },
    ),
    (
        "T2-3 (bevorzugte Kategorie)",
        {"bevorzugteKategorie": ["Pasta", "Asiatisch"]},
        "Bevorzugte Kategorien Pasta oder Asiatisch, eine genügt: Pasta Arrabbiata (Kategorie Pasta) und alle drei "
        "Angebote der Bowl Bar (Küchenrichtung Asiatisch). Das Alte Wirtshaus hat kein passendes Angebot und fehlt.",
        {
            "Trattoria Est": {"Pasta Arrabbiata"},
            "Bowl Bar": {"Tofu Bowl", "Brokkoli Bowl", "Lachs Bowl"},
        },
    ),
    (
        "T2-3 (abgelehnte Zutat)",
        {"abgelehnteZutat": ["Mozzarella", "Schweinefleisch"]},
        "Abgelehnte Zutaten Mozzarella und Schweinefleisch, ein Treffer schließt aus: Pizza Margherita (Mozzarella) "
        "und Schweinebraten (Schweinefleisch) fehlen, alle übrigen Angebote sind enthalten.",
        {
            "Trattoria Est": {"Pasta Arrabbiata", "Insalata Vegana"},
            "Bowl Bar": {"Tofu Bowl", "Brokkoli Bowl", "Lachs Bowl"},
            "Altes Wirtshaus": {"Gemüsecurry"},
        },
    ),
    (
        "T2-3 (abgelehnte Kategorie)",
        {"abgelehnteKategorie": ["Pizza", "Asiatisch"]},
        "Abgelehnte Kategorien Pizza und Asiatisch, ein Treffer schließt aus: Pizza Margherita (Kategorie Pizza) "
        "fehlt, die Bowl Bar fehlt ganz (Küchenrichtung Asiatisch), alle übrigen Angebote sind enthalten.",
        {
            "Trattoria Est": {"Pasta Arrabbiata", "Insalata Vegana"},
            "Altes Wirtshaus": {"Gemüsecurry", "Schweinebraten"},
        },
    ),
]

STAEDTE = [
    (52.5200, 13.4050), (53.5511, 9.9937), (48.1374, 11.5755), (50.9375, 6.9603), (50.1109, 8.6821),
    (48.7758, 9.1829), (51.2277, 6.7735), (51.3397, 12.3731), (51.5136, 7.4653), (51.4556, 7.0116),
]
FILTERVARIANTEN = [
    None,
    {"gewuenschteErnaehrungsart": ["vegan"]},
    {"ausgeschlossenesAllergen": ["Gluten", "Milch"]},
    {"mindestpreis": {"betragInEuro": 5}, "hoechstpreis": {"betragInEuro": 12}},
    {"bevorzugteKategorie": ["Pizza"]},
    {"abgelehnteZutat": ["Rindfleisch"], "gewuenschteErnaehrungsart": ["vegetarisch"]},
]

LAST_RATE = 60          # Suchanfragen pro Sekunde (Ausbau-Spitze, Kap. 7.2)
LAST_DAUER = 60         # Sekunden

PROTOKOLL = Protokoll(
    "P1",
    "Gesamtablauf und SF-02 Passende Restaurants und Essensangebote im Blickfeld suchen",
    "Prüft den Gesamtablauf (Abb. 4) mit den Prüfungen G-1 bis G-4 und SF-02 (Abb. 6) mit den Testfällen "
    "T2-1 bis T2-4 über die HTTP-Schnittstelle des Moduls (POST /suche, POST /weg). Dazu kommt ein Lasttest nach "
    "dem Mengengerüst aus Kap. 7.2: 200.000 Restaurants mit je 10 Essensangeboten (abgestimmte Reduktion von 50 "
    "auf 10), eine Minute lang 60 Suchanfragen pro Sekunde. Die Datenquelle ist eine HTTP-Attrappe, der HERE-Stub "
    "antwortet nach 1 s.",
)


# ---------------------------------------------------------------------------------------------
# Hilfen
# ---------------------------------------------------------------------------------------------
def suchanfrage(filterkriterien: dict | None = None, standort=None, blickfeld=None) -> dict:
    body = {"standort": standort or STANDORT, "blickfeld": blickfeld or BLICKFELD}
    if filterkriterien is not None:
        body["filterkriterien"] = filterkriterien
    return body


def treffer(ergebnis: dict) -> dict[str, set[str]]:
    return {
        r["name"]: {a["bezeichnung"] for a in r["passendesAngebot"]} for r in ergebnis["passendesRestaurant"]
    }


def nach_name(ergebnis: dict) -> dict[str, dict]:
    return {r["name"]: r for r in ergebnis["passendesRestaurant"]}


async def lies_laufende(conn: psycopg.AsyncConnection) -> float | None:
    zeile = await (
        await conn.execute(
            "SELECT extract(epoch FROM letzte_aktualisierung)::float8 FROM modulzustand WHERE instanz = %s",
            (INSTANZ,),
        )
    ).fetchone()
    return zeile[0] if zeile else None


async def warte_auf_laufende_nach(conn: psycopg.AsyncConnection, nach: float | None, zeitlimit: float = 120) -> float:
    """Wartet, bis ein Aktualisierungslauf endet, der nach `nach` endete (Wert aus modulzustand)."""
    ende = time.monotonic() + zeitlimit
    while time.monotonic() < ende:
        wert = await lies_laufende(conn)
        if wert is not None and (nach is None or wert > nach):
            return wert
        await asyncio.sleep(0.1)
    raise TimeoutError("kein Ende eines Aktualisierungslaufs festgestellt")


async def abrufe(client: httpx.AsyncClient, quelle: str) -> list[float]:
    daten = (await client.get(f"{ATTRAPPE}/steuerung/abrufe")).json()
    return sorted(a["zeit"] for a in daten["abrufe"] if a["quelle"] == quelle)


async def warte_auf_abruf_nach(client: httpx.AsyncClient, quelle: str, nach: float, zeitlimit: float = 120) -> float:
    ende = time.monotonic() + zeitlimit
    while time.monotonic() < ende:
        spaeter = [z for z in await abrufe(client, quelle) if z > nach]
        if spaeter:
            return spaeter[0]
        await asyncio.sleep(0.1)
    raise TimeoutError(f"kein Abruf von {quelle} nach {nach}")


def pruefe_suchergebnis(body: dict, status: int, daten: object) -> tuple[bool, str]:
    """Unabhängige Prüfung eines Suchergebnisses (Lasttest, G-3)."""
    if status != 200:
        return False, f"HTTP {status}: {kurz(daten, 120)}"
    if not isinstance(daten, dict) or not isinstance(daten.get("passendesRestaurant"), list):
        return False, "Struktur ungültig (passendesRestaurant fehlt)"
    if "anpassungsvorschlag" not in daten:
        return False, "Struktur ungültig (anpassungsvorschlag fehlt)"
    restaurants = daten["passendesRestaurant"]
    if not restaurants and not daten["anpassungsvorschlag"]:
        return False, "keine Treffer, aber kein Anpassungsvorschlag"
    if restaurants and daten["anpassungsvorschlag"] is not None:
        return False, "Treffer und trotzdem Anpassungsvorschlag"
    f = body.get("filterkriterien") or {}
    gefiltert = any(v not in (None, [], {}) for v in f.values())
    for r in restaurants:
        ok, grund = pruefe_im_blickfeld(body["standort"], body["blickfeld"], r["standort"])
        if not ok:
            return False, f"Restaurant {r.get('id')} nicht im Blickfeld: {grund}"
        angebote = r.get("passendesAngebot")
        if not isinstance(angebote, list):
            return False, "passendesAngebot fehlt"
        if gefiltert and not angebote:
            return False, f"Restaurant {r.get('id')} ohne passendes Angebot trotz Filter"
        for a in angebote:
            hinweis = a.get("pruefhinweis")
            if f.get("ausgeschlossenesAllergen") and set(f["ausgeschlossenesAllergen"]) & set(a["enthaltenesAllergen"]):
                return False, f"Angebot {a['id']} enthält ausgeschlossenes Allergen"
            if f.get("gewuenschteErnaehrungsart") and not (
                set(f["gewuenschteErnaehrungsart"]) & set(a["zutreffendeErnaehrungsart"]) or hinweis
            ):
                return False, f"Angebot {a['id']} hat keine gewünschte Ernährungsart"
            if f.get("abgelehnteZutat") and set(f["abgelehnteZutat"]) & set(a["enthalteneZutat"]):
                return False, f"Angebot {a['id']} enthält abgelehnte Zutat"
            preis = a.get("preis")
            if preis is not None:
                if f.get("mindestpreis") and preis["betragInEuro"] < f["mindestpreis"]["betragInEuro"]:
                    return False, f"Angebot {a['id']} unter Mindestpreis"
                if f.get("hoechstpreis") and preis["betragInEuro"] > f["hoechstpreis"]["betragInEuro"]:
                    return False, f"Angebot {a['id']} über Höchstpreis"
            elif not hinweis:
                return False, f"Angebot {a['id']} ohne Preis und ohne Prüfhinweis"
            if f.get("bevorzugteKategorie") and not (
                set(f["bevorzugteKategorie"]) & (set(a["angebotskategorie"]) | set(r["kuechenrichtung"]))
            ):
                return False, f"Angebot {a['id']} passt nicht zur bevorzugten Kategorie"
    return True, f"{len(restaurants)} Restaurants"


def zufaellige_suchanfrage(rng: random.Random) -> dict:
    if rng.random() < 0.7:
        lat, lng = rng.choice(STAEDTE)
        lat += rng.uniform(-0.08, 0.08)
        lng += rng.uniform(-0.12, 0.12)
    else:
        lat, lng = rng.uniform(47.3, 55.0), rng.uniform(5.9, 15.0)
    body = suchanfrage(
        rng.choice(FILTERVARIANTEN),
        standort={"breitengrad": round(lat, 6), "laengengrad": round(lng, 6)},
        blickfeld={
            "blickrichtungInGrad": round(rng.uniform(0, 359.9), 1),
            "oeffnungswinkelInGrad": rng.choice([45, 90, 180, 360]),
            "reichweiteInMetern": round(rng.uniform(200, 1500)),
        },
    )
    if body.get("filterkriterien") is None:
        body.pop("filterkriterien", None)
    return body


# ---------------------------------------------------------------------------------------------
# Teil 1
# ---------------------------------------------------------------------------------------------
async def teil1() -> None:
    limits = httpx.Limits(max_connections=1000, max_keepalive_connections=200)
    async with httpx.AsyncClient(timeout=httpx.Timeout(120, connect=10), limits=limits) as client, \
            await psycopg.AsyncConnection.connect(DATENBANK, autocommit=True) as conn:
        await warte_auf_dienst(client, f"{MODUL}/openapi.json")
        PROTOKOLL.versionen = await ermittle_versionen(DATENBANK)
        ids: dict[str, int] = {}

        # ---- G-2 (Aktionen 0.2/0.3): erster Start → SF-01 sofort, Bestand befüllt -------------
        async def g2() -> tuple[str, bool]:
            await warte_auf_laufende_nach(conn, None)
            erster = (await abrufe(client, QUELLE))[0]
            status, daten = await post_json(
                client, f"{MODUL}/suche",
                suchanfrage(blickfeld={"blickrichtungInGrad": 0, "oeffnungswinkelInGrad": 360, "reichweiteInMetern": 3000}),
            )
            namen = set(treffer(daten)) if status == 200 else set()
            erwartet = {"Trattoria Est", "Bowl Bar", "Westend Grill", "Weit Weg Döner", "Leere Küche"}
            if MODUL_START <= 0:
                return "Startzeitpunkt des Moduls fehlt (MODUL_START, gesetzt durch ausfuehren.sh)", False
            abstand = erster - MODUL_START
            ok = abstand < INTERVALL and erwartet <= namen
            return (f"erster Abruf der Datenquelle {abstand:.1f} s nach dem Start des Moduls (Intervall {INTERVALL:.0f} s, "
                    f"Startzeit auf ganze Sekunden genau); per /suche gefunden: {sorted(namen)}"), ok

        await PROTOKOLL.pruefe(
            "G-2 (0.2, 0.3)",
            "Beim ersten Start gilt das Intervall als abgelaufen: SF-01 läuft sofort (vor Ablauf eines Intervalls) "
            "und befüllt den leeren Datenbestand. Die gelieferten Restaurants sind über /suche auffindbar.",
            g2,
        )

        # ---- G-1 (Aktion 0.1): eingestelltes Intervall wird übernommen ------------------------
        async def g1() -> tuple[str, bool]:
            messungen = []
            letztes = await lies_laufende(conn)
            for _ in range(2):
                ende = await warte_auf_laufende_nach(conn, letztes)
                naechster = await warte_auf_abruf_nach(client, QUELLE, ende)
                messungen.append(naechster - ende)
                letztes = ende
            ok = all(INTERVALL <= m <= 2 * INTERVALL for m in messungen)
            text = ", ".join(f"{m:.2f} s" for m in messungen)
            return f"Abstand Ende des Laufs → nächster Abruf: {text} (eingestellt {INTERVALL:.0f} s)", ok

        await PROTOKOLL.pruefe(
            "G-1 (0.1)",
            f"Das eingestellte Intervall ({INTERVALL:.0f} s) wird übernommen: Der nächste Abruf kommt frühestens "
            f"{INTERVALL:.0f} s und spätestens {2 * INTERVALL:.0f} s nach dem Ende des letzten Laufs "
            "(früher: Intervall nicht eingehalten, später: Lauf übersprungen). Zwei Intervalle gemessen.",
            g1,
        )

        # ---- Vorbedingung T2-3: veraltetes Restaurant einer nicht erreichbaren Datenquelle ---------
        await conn.execute((DATEN / "t2-3_veraltetes_restaurant.sql").read_text(encoding="utf-8"))

        # ---- T2-1 ---------------------------------------------------------------------------
        async def t2_1() -> tuple[str, bool]:
            faelle = {
                "Standort fehlt": {"blickfeld": BLICKFELD},
                "Blickfeld fehlt": {"standort": STANDORT},
                "Reichweite 0": suchanfrage(blickfeld={**BLICKFELD, "reichweiteInMetern": 0}),
                "Mindestpreis über Höchstpreis": suchanfrage(
                    {"mindestpreis": {"betragInEuro": 10}, "hoechstpreis": {"betragInEuro": 5}}
                ),
            }
            teile, ok = [], True
            for name, body in faelle.items():
                status, daten = await post_json(client, f"{MODUL}/suche", body)
                fall_ok = (
                    status == 422 and isinstance(daten, dict) and isinstance(daten.get("hinweis"), str)
                    and daten["hinweis"] and "passendesRestaurant" not in daten
                )
                ok &= fall_ok
                teile.append(f"{name}: HTTP {status}, Hinweis „{kurz(daten.get('hinweis') if isinstance(daten, dict) else daten, 140)}“")
            return "; ".join(teile), ok

        await PROTOKOLL.pruefe(
            "T2-1",
            "Standort oder Blickfeld fehlt, Reichweite nicht > 0 oder Mindestpreis über Höchstpreis: Die Suche bricht ab "
            "(HTTP 422, kein Suchergebnis). Die Basis-App erhält einen Hinweis zur Korrektur.",
            t2_1,
        )

        # ---- T2-2 ---------------------------------------------------------------------------
        async def t2_2() -> tuple[str, bool]:
            status, daten = await post_json(client, f"{MODUL}/suche", suchanfrage())
            if status != 200:
                return f"HTTP {status}: {kurz(daten)}", False
            gefunden = treffer(daten)
            for r in daten["passendesRestaurant"]:
                ids[r["name"]] = r["id"]
            lage = [pruefe_im_blickfeld(STANDORT, BLICKFELD, r["standort"]) for r in daten["passendesRestaurant"]]
            ok = gefunden == ERWARTET_T2_2 and all(l[0] for l in lage) and daten["anpassungsvorschlag"] is None
            return (f"HTTP 200, Treffer: { {k: sorted(v) for k, v in gefunden.items()} }; "
                    f"Lage geprüft: {', '.join(l[1] for l in lage)}"), ok

        await PROTOKOLL.pruefe(
            "T2-2",
            "Gültige Anfrage ohne Filter: Alle Restaurants im Blickfeld werden mit allen Essensangeboten übergeben, "
            f"auch eines ohne Angebote. Erwartet: { {k: sorted(v) for k, v in ERWARTET_T2_2.items()} }.",
            t2_2,
        )

        # ---- T2-3 ---------------------------------------------------------------------------
        async def t2_3() -> tuple[str, bool]:
            status, daten = await post_json(client, f"{MODUL}/suche", suchanfrage(FILTER_T2_3))
            if status != 200:
                return f"HTTP {status}: {kurz(daten)}", False
            gefunden = treffer(daten)
            restaurants = nach_name(daten)
            angebote = [a for r in daten["passendesRestaurant"] for a in r["passendesAngebot"]]
            ohne_sesam = all("Sesam" not in a["enthaltenesAllergen"] for a in angebote)
            brokkoli = next((a for a in angebote if a["bezeichnung"] == "Brokkoli Bowl"), None)
            mit_pruefhinweis = bool(brokkoli and brokkoli.get("pruefhinweis"))
            veraltet = bool(restaurants.get(VERALTET, {}).get("aktualitaetshinweis"))
            andere_aktuell = all(r["aktualitaetshinweis"] is None for n, r in restaurants.items() if n != VERALTET)
            ok = gefunden == ERWARTET_T2_3 and ohne_sesam and mit_pruefhinweis and veraltet and andere_aktuell
            return (f"Treffer: { {k: sorted(v) for k, v in gefunden.items()} }; kein Angebot mit Sesam: {ohne_sesam}; "
                    f"Brokkoli Bowl mit Prüfhinweis: {mit_pruefhinweis} („{kurz(brokkoli.get('pruefhinweis') if brokkoli else None, 100)}“); "
                    f"{VERALTET} mit Aktualitätshinweis: {veraltet}; übrige ohne Aktualitätshinweis: {andere_aktuell}"), ok

        await PROTOKOLL.pruefe(
            "T2-3 (vegan, ohne Sesam)",
            "Filter vegan und Allergen Sesam ausgeschlossen, ein Restaurant seit mindestens zwei Intervallen nicht "
            "aktualisiert: Nur passende Angebote, keines mit Sesam. Angebote mit Prüfhinweis (Brokkoli Bowl, Allergene "
            "fehlen) bleiben enthalten. Das veraltete Restaurant hat einen Aktualitätshinweis. Erwartet: "
            f"{ {k: sorted(v) for k, v in ERWARTET_T2_3.items()} }.",
            t2_3,
        )

        # ---- T2-3, weitere Fälle: je ein Filter (Preisspanne, Zutaten, Kategorien) -----------------
        async def t2_3_fall(filterkriterien: dict, erwartet: dict[str, set[str]]) -> tuple[str, bool]:
            status, daten = await post_json(client, f"{MODUL}/suche", suchanfrage(filterkriterien))
            if status != 200:
                return f"HTTP {status}: {kurz(daten)}", False
            gefunden = treffer(daten)
            lage = [pruefe_im_blickfeld(STANDORT, BLICKFELD, r["standort"]) for r in daten["passendesRestaurant"]]
            ok = gefunden == erwartet and all(l[0] for l in lage) and daten["anpassungsvorschlag"] is None
            return (f"HTTP 200, Treffer: { {k: sorted(v) for k, v in gefunden.items()} }; "
                    f"alle im Blickfeld: {all(l[0] for l in lage)}"), ok

        for testfall, filterkriterien, erklaerung, erwartet in FAELLE_T2_3:
            await PROTOKOLL.pruefe(
                testfall,
                f"Filter {json.dumps(filterkriterien, ensure_ascii=False)}. {erklaerung} Erwartet: "
                f"{ {k: sorted(v) for k, v in erwartet.items()} }.",
                lambda f=filterkriterien, e=erwartet: t2_3_fall(f, e),
            )

        # ---- T2-4 ---------------------------------------------------------------------------
        async def t2_4() -> tuple[str, bool]:
            status, daten = await post_json(
                client, f"{MODUL}/suche", suchanfrage({"hoechstpreis": {"betragInEuro": 1.00}})
            )
            ok = (status == 200 and daten["passendesRestaurant"] == []
                  and isinstance(daten["anpassungsvorschlag"], str) and daten["anpassungsvorschlag"] != "")
            return f"HTTP {status}, Treffer: {len(daten.get('passendesRestaurant', [])) if isinstance(daten, dict) else '-'}, " \
                   f"Anpassungsvorschlag: „{kurz(daten.get('anpassungsvorschlag') if isinstance(daten, dict) else daten, 160)}“", ok

        await PROTOKOLL.pruefe(
            "T2-4",
            "Gültige Anfrage, kein Angebot passt (Höchstpreis 1,00 €): Suchergebnis ohne Treffer mit Anpassungsvorschlag.",
            t2_4,
        )

        # ---- Lasttest: Datenbestand nach Mengengerüst ---------------------------------------------
        print("[P1] Befülle Datenbestand für den Lasttest (200.000 Restaurants, 2 Mio. Angebote) …", flush=True)
        t = time.perf_counter()
        await conn.execute((DATEN / "lasttest_befuellen.sql").read_text(encoding="utf-8"))
        befuelldauer = time.perf_counter() - t
        anzahl_r, anzahl_a = await (await conn.execute(
            "SELECT (SELECT count(*) FROM restaurant), (SELECT count(*) FROM essensangebot)"
        )).fetchone()
        groesse = (await (await conn.execute(
            "SELECT pg_size_pretty(pg_total_relation_size('restaurant') + pg_total_relation_size('essensangebot'))"
        )).fetchone())[0]
        PROTOKOLL.abschnitt(
            "Datenbestand Lasttest",
            f"- Restaurants gesamt: {anzahl_r:,}\n- Essensangebote gesamt: {anzahl_a:,}\n"
            f"- Größe der Tabellen inkl. Indizes: {groesse}\n- Dauer der Befüllung per SQL: {befuelldauer:.1f} s".replace(",", "."),
        )

        # ---- G-3 (Aktionen 0.4–0.7): Stoß gleichzeitiger Anfragen ---------------------------------
        async def g3() -> tuple[str, bool]:
            rng = random.Random(3)
            such = [zufaellige_suchanfrage(rng) for _ in range(30)]
            arten = ["zuFuss", "fahrrad", "auto", "oeffentlicheVerkehrsmittel"]
            ziel = ids.get("Trattoria Est")
            if ziel is None:
                return "Zielrestaurant-ID aus T2-2 fehlt", False
            weg = [{"startstandort": STANDORT, "zielrestaurant": ziel, "fortbewegungsart": arten[i % 4]} for i in range(30)]

            async def sende(pfad: str, body: dict) -> dict:
                start = time.perf_counter()
                status, daten = await post_json(client, f"{MODUL}{pfad}", body)
                return {"pfad": pfad, "body": body, "status": status, "daten": daten, "start": start, "ende": time.perf_counter()}

            aufgaben = [sende("/suche", b) for b in such] + [sende("/weg", b) for b in weg]
            rng.shuffle(aufgaben)
            ergebnisse = await asyncio.gather(*aufgaben)
            wege = [e for e in ergebnisse if e["pfad"] == "/weg"]
            suchen = [e for e in ergebnisse if e["pfad"] == "/suche"]
            weg_dauer = max(e["ende"] for e in wege) - min(e["start"] for e in wege)
            weg_ok = all(e["status"] == 200 and len(e["daten"].get("wegabschnitt", [])) >= 1 for e in wege)
            such_pruef = [pruefe_suchergebnis(e["body"], e["status"], e["daten"]) for e in suchen]
            such_ok = all(p[0] for p in such_pruef)
            gesamt = max(e["ende"] for e in ergebnisse) - min(e["start"] for e in ergebnisse)
            ok = weg_ok and such_ok and weg_dauer < 3.0
            fehler = [p[1] for p in such_pruef if not p[0]][:3]
            return (f"30 Weganfragen (HERE-Stub je 1 s) zusammen in {weg_dauer:.2f} s, alle korrekt: {weg_ok}; "
                    f"30 Suchanfragen korrekt: {sum(p[0] for p in such_pruef)}/30 {fehler if fehler else ''}; "
                    f"gesamter Stoß {gesamt:.2f} s (seriell wären es mindestens 30 s)"), ok

        await PROTOKOLL.pruefe(
            "G-3 (0.4–0.7)",
            "Stoß aus 30 Such- und 30 Weganfragen gleichzeitig: Das Modul wartet bereits auf die nächste Anfrage, "
            "während es andere bearbeitet. Alle Antworten sind korrekt, und die 30 Weganfragen bleiben zusammen unter 3 s.",
            g3,
        )

        # ---- Lasttest -------------------------------------------------------------------------
        async def lasttest() -> tuple[str, bool]:
            rng = random.Random(7)
            anzahl = LAST_RATE * LAST_DAUER
            anfragen = [zufaellige_suchanfrage(rng) for _ in range(anzahl)]
            beginn = time.perf_counter() + 1.0

            async def eine(i: int, body: dict) -> dict:
                geplant = beginn + i / LAST_RATE
                await asyncio.sleep(max(0.0, geplant - time.perf_counter()))
                start = time.perf_counter()
                try:
                    status, daten = await post_json(client, f"{MODUL}/suche", body)
                except httpx.HTTPError as fehler:
                    return {"start": start, "verzug": start - geplant, "dauer": time.perf_counter() - start,
                            "ok": False, "grund": f"{type(fehler).__name__}", "treffer": 0}
                dauer = time.perf_counter() - start
                ok, grund = pruefe_suchergebnis(body, status, daten)
                n = len(daten["passendesRestaurant"]) if ok else 0
                return {"start": start, "verzug": start - geplant, "dauer": dauer, "ok": ok, "grund": grund, "treffer": n}

            ergebnisse = await asyncio.gather(*(eine(i, b) for i, b in enumerate(anfragen)))
            dauern = [e["dauer"] * 1000 for e in ergebnisse]
            korrekt = sum(e["ok"] for e in ergebnisse)
            sendespanne = max(e["start"] for e in ergebnisse) - min(e["start"] for e in ergebnisse)
            max_verzug = max(e["verzug"] for e in ergebnisse)
            fehler = [e["grund"] for e in ergebnisse if not e["ok"]][:5]
            treffer_mittel = statistics.mean(e["treffer"] for e in ergebnisse)
            PROTOKOLL.abschnitt(
                "Messwerte Lasttest",
                "| Größe | Wert |\n|---|---|\n"
                f"| Suchanfragen gesendet | {anzahl} ({LAST_RATE} pro Sekunde über {LAST_DAUER} s, offene Last) |\n"
                f"| Zeitspanne des Sendens | {sendespanne:.2f} s (größte Verspätung gegenüber Plan {max_verzug * 1000:.0f} ms) |\n"
                f"| korrekt beantwortet | {korrekt} von {anzahl} |\n"
                f"| Antwortzeit Mittelwert | {statistics.mean(dauern):.1f} ms |\n"
                f"| Antwortzeit p95 | {perzentil(dauern, 95):.1f} ms |\n"
                f"| Antwortzeit p99 | {perzentil(dauern, 99):.1f} ms |\n"
                f"| Antwortzeit Maximum | {max(dauern):.1f} ms |\n"
                f"| Restaurants je Suchergebnis (Mittel) | {treffer_mittel:.1f} |\n\n"
                "Die Antwortzeiten werden nur protokolliert, nicht bewertet (abgestimmt). Der Lastgenerator läuft in "
                "derselben Docker-VM wie Modul und Datenbank.",
            )
            return (f"{korrekt} von {anzahl} Suchanfragen korrekt beantwortet; Mittelwert {statistics.mean(dauern):.1f} ms, "
                    f"p95 {perzentil(dauern, 95):.1f} ms, p99 {perzentil(dauern, 99):.1f} ms"
                    + (f"; Fehler (Auszug): {fehler}" if fehler else "")), korrekt == anzahl

        await PROTOKOLL.pruefe(
            "Lasttest (Kap. 7.2)",
            f"200.000 Restaurants mit je 10 Essensangeboten. Eine Minute lang {LAST_RATE} Suchanfragen pro Sekunde "
            f"({LAST_RATE * LAST_DAUER} Anfragen), alle korrekt beantwortet: HTTP 200, gültige Struktur, jedes Restaurant "
            "liegt nachweislich im Blickfeld, die Filter sind eingehalten.",
            lasttest,
        )

    ZWISCHENSTAND.write_text(json.dumps(PROTOKOLL.als_dict(), ensure_ascii=False), encoding="utf-8")
    print("[P1] Teil 1 abgeschlossen.", flush=True)


# ---------------------------------------------------------------------------------------------
# G-4 (Aktionen 0.8/0.9): Beenden
# ---------------------------------------------------------------------------------------------
async def g4() -> None:
    if ZWISCHENSTAND.exists():
        PROTOKOLL.lade_dict(json.loads(ZWISCHENSTAND.read_text(encoding="utf-8")))
    else:
        PROTOKOLL.eintrag("Teil 1", "Zwischenstand von Teil 1 vorhanden", "fehlt", False)

    # Jede Anfrage auf eigener Verbindung, damit abgelehnte Verbindungen erkennbar sind
    limits = httpx.Limits(max_connections=1000, max_keepalive_connections=0)
    anfragen: list[dict] = []

    async def g4_pruefung() -> tuple[str, bool]:
        async with httpx.AsyncClient(timeout=httpx.Timeout(120, connect=3), limits=limits) as client:
            await warte_auf_dienst(client, f"{MODUL}/openapi.json")

            # Weganfragen statt Suchanfragen: Der HERE-Stub antwortet erst nach 1 s, deshalb läuft beim Beenden
            # sicher eine Anfrage. Das Zielrestaurant kommt wie in G-3 aus /suche.
            status, daten = await post_json(client, f"{MODUL}/suche", suchanfrage())
            ziel = None
            if status == 200:
                ziel = next((r["id"] for r in daten["passendesRestaurant"] if r["name"] == "Trattoria Est"), None)
            if ziel is None:
                return f"Zielrestaurant-ID für die Weganfragen nicht per /suche gefunden (HTTP {status})", False
            body = {"startstandort": STANDORT, "zielrestaurant": ziel, "fortbewegungsart": "zuFuss"}

            async def eine() -> None:
                eintrag = {"start": time.time(), "ende": None, "art": None, "detail": ""}
                anfragen.append(eintrag)
                try:
                    antwort = await client.post(f"{MODUL}/weg", json=body)
                    daten = antwort.json()
                    if antwort.status_code == 200 and len(daten.get("wegabschnitt") or []) >= 1:
                        eintrag["art"], eintrag["detail"] = "ok", f"{len(daten['wegabschnitt'])} Wegabschnitte"
                    else:
                        eintrag["art"], eintrag["detail"] = "abgebrochen", f"HTTP {antwort.status_code}"
                except (httpx.ConnectError, httpx.ConnectTimeout) as fehler:
                    # Verbindung abgelehnt oder Dienst nicht mehr auffindbar: Anfrage nicht angenommen
                    eintrag["art"], eintrag["detail"] = "nicht angenommen", type(fehler).__name__
                except Exception as fehler:
                    # z. B. Verbindung während der Bearbeitung getrennt
                    eintrag["art"], eintrag["detail"] = "abgebrochen", type(fehler).__name__
                eintrag["ende"] = time.time()

            BEREIT.write_text("bereit", encoding="utf-8")
            print("[P1] G-4: sende Weganfragen; das Host-Skript stoppt jetzt das Modul …", flush=True)
            laeufer = []
            grenze = time.monotonic() + 90
            while time.monotonic() < grenze:
                laeufer.append(asyncio.create_task(eine()))
                await asyncio.sleep(0.05)
                abgelehnt = [a for a in anfragen if a["art"] == "nicht angenommen"]
                if len(abgelehnt) >= 20:
                    break
            await asyncio.gather(*laeufer)

        abgelehnte = [a for a in anfragen if a["art"] == "nicht angenommen"]
        if not abgelehnte:
            return f"Das Modul hat innerhalb von 90 s keine Anfrage abgelehnt ({len(anfragen)} gesendet) – nicht beendet?", False
        t_ablehnung = min(a["start"] for a in abgelehnte)
        davor = [a for a in anfragen if a["start"] < t_ablehnung]
        danach = [a for a in anfragen if a["start"] >= t_ablehnung]
        laufend = [a for a in davor if a["ende"] > t_ablehnung]
        davor_ok = all(a["art"] == "ok" for a in davor)
        laufend_ok = bool(laufend) and all(a["art"] == "ok" for a in laufend)
        danach_abgelehnt = all(a["art"] == "nicht angenommen" for a in danach)
        abgebrochen = [a for a in anfragen if a["art"] == "abgebrochen"]
        ok = davor_ok and laufend_ok and danach_abgelehnt and not abgebrochen
        return (f"{len(anfragen)} Anfragen gesendet; vor der ersten Ablehnung angenommen: {len(davor)}, davon ok: "
                f"{sum(a['art'] == 'ok' for a in davor)}; beim Beenden noch in Bearbeitung und danach mit 200 beantwortet: "
                f"{sum(a['art'] == 'ok' for a in laufend)} von {len(laufend)} "
                f"(längste Nachlaufzeit {max((a['ende'] - t_ablehnung for a in laufend), default=0):.2f} s); "
                f"danach gesendet: {len(danach)}, davon abgelehnt: {sum(a['art'] == 'nicht angenommen' for a in danach)}; "
                f"abgebrochen: {len(abgebrochen)} {[a['detail'] for a in abgebrochen][:3] if abgebrochen else ''}"), ok

    await PROTOKOLL.pruefe(
        "G-4 (0.8, 0.9)",
        "Beenden per SIGTERM (docker compose stop) während laufender Weganfragen (HERE-Stub je 1 s): Das Modul nimmt "
        "keine neuen "
        "Anfragen mehr an, beantwortet alle laufenden noch vollständig mit HTTP 200 und bricht keine ab.",
        g4_pruefung,
    )
    PROTOKOLL.schreibe(ERGEBNISSE)
    for datei in (ZWISCHENSTAND, BEREIT):
        datei.unlink(missing_ok=True)
    beende(PROTOKOLL)


if __name__ == "__main__":
    teil = sys.argv[1] if len(sys.argv) > 1 else "teil1"
    if teil == "teil1":
        asyncio.run(teil1())
    elif teil == "g4":
        asyncio.run(g4())
    else:
        sys.exit(f"unbekannter Teil: {teil}")
