"""P2 – SF-01 Restaurant- und Speisekartendaten aktualisieren (Abb. 5), Testfälle T1-1 bis T1-7.

Die Lieferungen der Datenquellen sind JSON-Beispieldateien aus daten/p2/<Phase>/. Eine HTTP-Attrappe liefert
sie aus. Das Modul (modul-p2) ruft sie selbst über httpx ab, ausgelöst durch den Ablauf seines Intervalls
(Aktion 0.2, 5 s). Der Runner schaltet je Testfall die Phase der Attrappe um und wartet, bis ein vollständiger
Aktualisierungslauf mit der neuen Phase beendet ist. Danach prüft er den Datenbestand per SQL.

Zeitlicher Ablauf je Phase:
  1. Warten, bis ein Lauf endet (modulzustand). Bis zum nächsten Lauf vergeht mindestens ein Intervall.
  2. Stand vorher festhalten und Phase umschalten.
  3. Warten auf den ersten Abruf von quelle_a nach dem Umschalten (Beginn des Laufs mit der neuen Phase)
     und danach auf das Ende dieses Laufs (modulzustand).
  4. Stand nachher festhalten und prüfen.

Aufruf: python /prototypen/p2/test_p2.py
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from decimal import Decimal
from pathlib import Path

import httpx
import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "gemeinsam"))
from hilfen import warte_auf_dienst  # noqa: E402
from protokoll import Protokoll, beende, ermittle_versionen  # noqa: E402

ATTRAPPE = os.environ.get("ATTRAPPE_URL", "http://attrappe:8080")
DATENBANK = os.environ["DATENBANK_URL"]
INSTANZ = os.environ.get("MODUL_INSTANZ", "modul-p2")
DATEN = Path("/daten/p2")
ERGEBNISSE = Path("/ergebnisse")

PROTOKOLL = Protokoll(
    "P2",
    "SF-01 Restaurant- und Speisekartendaten aktualisieren",
    "Prüft SF-01 (Abb. 5) mit den Testfällen T1-1 bis T1-7. Zwei Datenquellen (quelle_a, quelle_b) liefern "
    "JSON-Beispiellieferungen über eine HTTP-Attrappe. Das Modul ruft sie selbst ab, ausgelöst durch den Ablauf "
    "des Aktualisierungsintervalls (5 s). Geprüft wird der Datenbestand in PostgreSQL/PostGIS nach jedem Lauf.",
)

Stand = dict[tuple[str, str], dict]


# ---------------------------------------------------------------------------------------------
# Zugriff auf Attrappe und Datenbestand
# ---------------------------------------------------------------------------------------------
async def lies_laufende(conn: psycopg.AsyncConnection) -> float | None:
    zeile = await (await conn.execute(
        "SELECT extract(epoch FROM letzte_aktualisierung)::float8 FROM modulzustand WHERE instanz = %s", (INSTANZ,)
    )).fetchone()
    return zeile[0] if zeile else None


async def warte_auf_laufende_nach(conn: psycopg.AsyncConnection, nach: float | None, zeitlimit: float = 120) -> float:
    ende = time.monotonic() + zeitlimit
    while time.monotonic() < ende:
        wert = await lies_laufende(conn)
        if wert is not None and (nach is None or wert > nach):
            return wert
        await asyncio.sleep(0.1)
    raise TimeoutError("kein Ende eines Aktualisierungslaufs festgestellt")


async def abrufe(client: httpx.AsyncClient) -> list[dict]:
    return (await client.get(f"{ATTRAPPE}/steuerung/abrufe")).json()["abrufe"]


async def warte_auf_abruf_nach(client: httpx.AsyncClient, quelle: str, nach: float, zeitlimit: float = 120) -> float:
    ende = time.monotonic() + zeitlimit
    while time.monotonic() < ende:
        zeiten = sorted(a["zeit"] for a in await abrufe(client) if a["quelle"] == quelle and a["zeit"] > nach)
        if zeiten:
            return zeiten[0]
        await asyncio.sleep(0.1)
    raise TimeoutError(f"kein Abruf von {quelle}")


async def stand(conn: psycopg.AsyncConnection) -> Stand:
    """Datenbestand je (datenquelle, externe_id) mit Speisekarte."""
    restaurants: Stand = {}
    async with conn.cursor() as cur:
        await cur.execute(
            "SELECT id, datenquelle, externe_id, name, ST_Y(standort::geometry), ST_X(standort::geometry), "
            "extract(epoch FROM letzte_aktualisierung)::float8, kuechenrichtungen FROM restaurant"
        )
        for rid, quelle, ext, name, lat, lng, zeit, kueche in await cur.fetchall():
            restaurants[(quelle, ext)] = {
                "id": rid, "name": name, "lat": round(lat, 6), "lng": round(lng, 6), "zeit": zeit,
                "kueche": sorted(kueche), "angebote": {},
            }
        await cur.execute(
            "SELECT r.datenquelle, r.externe_id, e.bezeichnung, e.preis_euro, e.pruefhinweis, e.allergene, "
            "e.allergene_vollstaendig, e.ernaehrungsarten, e.ernaehrungsarten_vollstaendig, e.zutaten, e.kategorien "
            "FROM essensangebot e JOIN restaurant r ON r.id = e.restaurant_id"
        )
        for quelle, ext, bez, preis, hinweis, allergene, all_v, ern, ern_v, zutaten, kategorien in await cur.fetchall():
            restaurants[(quelle, ext)]["angebote"][bez] = {
                "preis": None if preis is None else str(Decimal(preis).quantize(Decimal("0.01"))),
                "pruefhinweis": hinweis,
                "allergene": sorted(allergene), "allergene_vollstaendig": all_v,
                "ernaehrungsarten": sorted(ern), "ernaehrungsarten_vollstaendig": ern_v,
                "zutaten": sorted(zutaten), "kategorien": sorted(kategorien),
            }
    return restaurants


def inhalt(eintrag: dict) -> dict:
    """Fachlicher Inhalt ohne technische Kennung und Zeitpunkt."""
    return {k: v for k, v in eintrag.items() if k not in ("id", "zeit")}


def erwartet_aus_lieferung(phase: str, quelle: str) -> Stand:
    """Erwarteter Bestand aus einer Lieferung, die bereits in Stammbezeichnungen geschrieben ist."""
    daten = json.loads((DATEN / phase / f"{quelle}.json").read_text(encoding="utf-8"))
    erwartet: Stand = {}
    for r in daten["restaurants"]:
        erwartet[(quelle, r["id"])] = {
            "name": r.get("name"), "lat": round(r["lat"], 6), "lng": round(r["lon"], 6), "kueche": sorted(r["kueche"]),
            "angebote": {
                g["name"]: {
                    "preis": f"{Decimal(str(g['preis'])):.2f}",
                    "pruefhinweis": None,
                    "allergene": sorted(g["allergene"]), "allergene_vollstaendig": True,
                    "ernaehrungsarten": sorted(g["ernaehrung"]), "ernaehrungsarten_vollstaendig": True,
                    "zutaten": sorted(g["zutaten"]), "kategorien": sorted(g["kategorien"]),
                } for g in r["gerichte"]
            },
        }
    return erwartet


def unterschiede(ist: Stand, soll: Stand) -> list[str]:
    meldungen = []
    for schluessel in sorted(set(ist) | set(soll)):
        if schluessel not in ist:
            meldungen.append(f"{schluessel} fehlt")
        elif schluessel not in soll:
            meldungen.append(f"{schluessel} unerwartet vorhanden")
        elif inhalt(ist[schluessel]) != soll[schluessel]:
            meldungen.append(f"{schluessel} weicht ab: ist {inhalt(ist[schluessel])} soll {soll[schluessel]}")
    return meldungen


# ---------------------------------------------------------------------------------------------
# Ablauf
# ---------------------------------------------------------------------------------------------
async def main() -> None:
    async with httpx.AsyncClient(timeout=30) as client, \
            await psycopg.AsyncConnection.connect(DATENBANK, autocommit=True) as conn:
        await warte_auf_dienst(client, f"{ATTRAPPE}/steuerung/abrufe")
        PROTOKOLL.versionen = await ermittle_versionen(DATENBANK)

        async def phase(name: str) -> tuple[Stand, Stand]:
            """Schaltet auf eine Phase um und wartet einen vollständigen Lauf mit ihr ab."""
            ende_davor = await warte_auf_laufende_nach(conn, await lies_laufende(conn))
            vorher = await stand(conn)
            t_umschalten = (await client.post(f"{ATTRAPPE}/steuerung/phase", json={"phase": name})).json()["zeit"]
            beginn = await warte_auf_abruf_nach(client, "quelle_a", t_umschalten)
            ende = await warte_auf_laufende_nach(conn, max(beginn, ende_davor))
            print(f"[P2] Phase {name}: Lauf {beginn:.2f} → {ende:.2f}", flush=True)
            return vorher, await stand(conn)

        # ---- T1-1: Datenbestand leer, Datenquelle erreichbar -----------------------------------
        async def t1_1() -> tuple[str, bool]:
            erster_abruf = min((a for a in await abrufe(client)), key=lambda a: a["zeit"], default=None)
            if erster_abruf is None:
                erster_abruf = {"zeit": await warte_auf_abruf_nach(client, "quelle_a", 0), "phase": "T1-1"}
            ende = await warte_auf_laufende_nach(conn, None)
            ist = await stand(conn)
            soll = {**erwartet_aus_lieferung("T1-1", "quelle_a"), **erwartet_aus_lieferung("T1-1", "quelle_b")}
            abw = unterschiede(ist, soll)
            mit_zeit = all(r["zeit"] is not None and r["zeit"] >= erster_abruf["zeit"] - 1 for r in ist.values())
            ok = erster_abruf["phase"] == "T1-1" and not abw and mit_zeit
            quellen = sorted({k[0] for k in ist})
            return (f"erster Lauf auf leerem Bestand (frisches Volume), Lieferphase {erster_abruf['phase']}; "
                    f"gespeichert: {len(ist)} Restaurants aus {quellen}, alle mit Zeitpunkt der Aktualisierung: {mit_zeit}; "
                    f"Abweichungen: {abw if abw else 'keine'}"), ok

        await PROTOKOLL.pruefe(
            "T1-1",
            "Datenbestand leer, Datenquellen erreichbar: Alle gelieferten Restaurants (a1–a3, b1–b2) sind mit "
            "Datenquelle und Zeitpunkt gespeichert, die Speisekarten vollständig.",
            t1_1,
        )

        # ---- T1-2: alle erreichbar, alle Angaben vollständig (uneinheitliche Schreibweisen) ------
        async def t1_2() -> tuple[str, bool]:
            vorher, nachher = await phase("T1-2")
            neuer_zeitpunkt = set(nachher) == set(vorher) and all(
                nachher[k]["zeit"] > vorher[k]["zeit"] for k in nachher
            )
            hinweise = [(k, b) for k, r in nachher.items() for b, a in r["angebote"].items() if a["pruefhinweis"]]
            soll = {**erwartet_aus_lieferung("T1-1", "quelle_a"), **erwartet_aus_lieferung("T1-1", "quelle_b")}
            soll[("quelle_a", "a1")]["angebote"]["Pizza Margherita"]["preis"] = "8.90"
            abw = unterschiede(nachher, soll)
            ok = neuer_zeitpunkt and not hinweise and not abw
            return (f"alle {len(nachher)} Restaurants mit neuem Zeitpunkt: {neuer_zeitpunkt}; Prüfhinweise: "
                    f"{hinweise if hinweise else 'keine'}; Vereinheitlichung (1.4) der uneinheitlichen Schreibweisen "
                    f"auf Stammbezeichnungen: {'korrekt' if not abw else abw}"), ok

        await PROTOKOLL.pruefe(
            "T1-2",
            "Alle Datenquellen erreichbar, alle Angaben vollständig (in uneinheitlichen Schreibweisen geliefert): Alle "
            "Restaurants tragen den neuen Zeitpunkt. Kein Prüfhinweis. Alle Bezeichnungen sind auf die Stammbezeichnungen "
            "vereinheitlicht.",
            t1_2,
        )

        # ---- T1-3: fehlende Allergene / nicht zuordenbare Bezeichnung ----------------------------
        async def t1_3() -> tuple[str, bool]:
            vorher, nachher = await phase("T1-3")
            a1, a2 = nachher.get(("quelle_a", "a1")), nachher.get(("quelle_a", "a2"))
            if not a1 or not a2:
                return "a1 oder a2 fehlt im Bestand", False
            gespeichert = a1["zeit"] > vorher[("quelle_a", "a1")]["zeit"] and a2["zeit"] > vorher[("quelle_a", "a2")]["zeit"]
            calzone, ramen, maki = a1["angebote"]["Calzone"], a2["angebote"]["Ramen"], a2["angebote"]["Maki Lachs"]
            faelle = {
                "Calzone (Allergene fehlen)": bool(calzone["pruefhinweis"]) and not calzone["allergene_vollstaendig"],
                "Ramen (Allergen 'Sojaa' nicht zuordenbar)": bool(ramen["pruefhinweis"])
                and not ramen["allergene_vollstaendig"] and ramen["allergene"] == ["Eier", "Gluten"],
                "Maki Lachs (Ernährungsart 'pescetarisch' nicht zuordenbar)": bool(maki["pruefhinweis"])
                and not maki["ernaehrungsarten_vollstaendig"],
            }
            erwartet_mit = {("a1", "Calzone"), ("a2", "Ramen"), ("a2", "Maki Lachs")}
            uebrige_ohne = all(
                not a["pruefhinweis"] for (q, ext), r in nachher.items() for b, a in r["angebote"].items()
                if (ext, b) not in erwartet_mit
            )
            ok = gespeichert and all(faelle.values()) and uebrige_ohne
            return (f"Restaurants a1, a2 mit neuem Zeitpunkt gespeichert: {gespeichert}; "
                    + "; ".join(f"{k}: Prüfhinweis {'ja' if v else 'NEIN'}" for k, v in faelle.items())
                    + f" („{calzone['pruefhinweis']}“); bei Ramen bleibt das bekannte Allergen erhalten: {ramen['allergene']}; "
                    f"übrige Angebote ohne Prüfhinweis: {uebrige_ohne}"), ok

        await PROTOKOLL.pruefe(
            "T1-3",
            "Bei einem Essensangebot fehlen die Allergene oder eine Bezeichnung ist nicht zuordenbar: Das Angebot hat einen "
            "Prüfhinweis. Das Restaurant ist trotzdem gespeichert.",
            t1_3,
        )

        # ---- T1-4: Restaurant wird nicht mehr geliefert -----------------------------------------
        async def t1_4() -> tuple[str, bool]:
            vorher, nachher = await phase("T1-4")
            a3_vorher = ("quelle_a", "a3") in vorher
            a3_entfernt = ("quelle_a", "a3") not in nachher
            b_erhalten = all(k in nachher for k in [("quelle_b", "b1"), ("quelle_b", "b2")])
            a_erhalten = all(k in nachher for k in [("quelle_a", "a1"), ("quelle_a", "a2")])
            ok = a3_vorher and a3_entfernt and b_erhalten and a_erhalten
            return (f"a3 vorher vorhanden: {a3_vorher}, nachher entfernt: {a3_entfernt}; Restaurants der anderen "
                    f"Datenquelle (b1, b2) erhalten: {b_erhalten}; übrige von quelle_a erhalten: {a_erhalten}"), ok

        await PROTOKOLL.pruefe(
            "T1-4",
            "Ein Restaurant (a3) wird von seiner Datenquelle nicht mehr geliefert: Das Restaurant ist entfernt. "
            "Restaurants anderer Datenquellen bleiben erhalten.",
            t1_4,
        )

        # ---- T1-5 und T1-6: Datenquelle nicht erreichbar / Lieferung unbrauchbar -----------------
        async def quelle_b_unveraendert(name: str) -> tuple[str, bool]:
            vorher, nachher = await phase(name)
            b = [("quelle_b", "b1"), ("quelle_b", "b2")]
            a = [("quelle_a", "a1"), ("quelle_a", "a2")]
            b_vorhanden = all(k in vorher and k in nachher for k in b)
            b_unveraendert = b_vorhanden and all(nachher[k] == vorher[k] for k in b)
            a_aktualisiert = all(k in nachher and nachher[k]["zeit"] > vorher[k]["zeit"] for k in a)
            ok = b_vorhanden and b_unveraendert and a_aktualisiert
            return (f"Restaurants von quelle_b nicht entfernt: {b_vorhanden}; unverändert (Zeitpunkt, Name, Standort, "
                    f"Speisekarte): {b_unveraendert}; übrige (quelle_a) normal aktualisiert: {a_aktualisiert}"), ok

        await PROTOKOLL.pruefe(
            "T1-5",
            "Eine Datenquelle (quelle_b) ist nicht erreichbar (antwortet nicht innerhalb des Timeouts): Ihre Restaurants "
            "sind unverändert und nicht entfernt. Die übrigen werden normal aktualisiert.",
            lambda: quelle_b_unveraendert("T1-5"),
        )
        await PROTOKOLL.pruefe(
            "T1-6 (HTML statt JSON)",
            "Eine Datenquelle (quelle_b) ist erreichbar, ihre Lieferung ist aber unbrauchbar (HTML statt JSON): Ihre "
            "Restaurants sind unverändert und nicht entfernt. Die übrigen werden normal aktualisiert.",
            lambda: quelle_b_unveraendert("T1-6"),
        )
        await PROTOKOLL.pruefe(
            "T1-6 (leere Liste)",
            "Eine Datenquelle (quelle_b) ist erreichbar, ihre Lieferung ist aber unbrauchbar (leere Liste "
            "{\"restaurants\": []}): Ihre Restaurants sind unverändert und nicht entfernt. Die übrigen werden normal "
            "aktualisiert.",
            lambda: quelle_b_unveraendert("T1-6-leer"),
        )

        # ---- T1-7: Name fehlt / Standort ungültig ----------------------------------------------
        async def t1_7() -> tuple[str, bool]:
            vorher, nachher = await phase("T1-7")
            ohne_name, ungueltig = ("quelle_a", "a1"), ("quelle_a", "a2")
            unveraendert = {
                "a1 (Name fehlt)": ohne_name in vorher and nachher.get(ohne_name) == vorher[ohne_name],
                "a2 (Breitengrad 123.4)": ungueltig in vorher and nachher.get(ungueltig) == vorher[ungueltig],
            }
            neu = nachher.get(("quelle_a", "a5"))
            soll_neu = erwartet_aus_lieferung("T1-7", "quelle_a")[("quelle_a", "a5")]
            neu_ok = neu is not None and inhalt(neu) == soll_neu
            b_ok = all(nachher[k]["zeit"] > vorher[k]["zeit"] for k in [("quelle_b", "b1"), ("quelle_b", "b2")])
            ok = all(unveraendert.values()) and neu_ok and b_ok
            return ("; ".join(f"{k} unverändert und nicht entfernt: {v}" for k, v in unveraendert.items())
                    + f"; übrige normal aktualisiert: neues Restaurant a5 gespeichert: {neu_ok}, quelle_b aktualisiert: {b_ok}"), ok

        await PROTOKOLL.pruefe(
            "T1-7",
            "Bei einem Restaurant fehlt der Name (a1), bei einem anderen ist der Standort ungültig (a2): Diese Restaurants "
            "sind unverändert. Die übrigen werden normal aktualisiert.",
            t1_7,
        )

    PROTOKOLL.schreibe(ERGEBNISSE)
    beende(PROTOKOLL)


if __name__ == "__main__":
    asyncio.run(main())
