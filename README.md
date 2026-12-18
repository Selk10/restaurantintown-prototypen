# RestaurantInTown – Prototypen der technischen Machbarkeitsstudie

Lauffähige Prototypen für das Modul **RestaurantInTown** (Software Engineering 2, Gruppe 20). Sie belegen,
dass die gewählte Technik die Abläufe aus Kapitel 5 trägt. Jeder Prototyp führt seine Testfälle über die echte
Kommunikationsschnittstelle aus, prüft das erwartete Ergebnis automatisch und schreibt ein Protokoll nach
`ergebnisse/`. Das Protokoll enthält Testfall, erwartetes Ergebnis, tatsächliches Ergebnis, „erfüllt“ und die
Versionen der Technik.

| Prototyp | Ablauf | Testfälle | Kommunikationsschnittstellen |
|---|---|---|---|
| **P1** | Gesamtablauf (Abb. 4) und SF-02 (Abb. 6) | G-1 bis G-4, T2-1 bis T2-4, Lasttest nach Kap. 7.2 | HTTP `POST /suche`, `POST /weg`; SIGTERM zum Beenden |
| **P2** | SF-01 (Abb. 5) | T1-1 bis T1-7 | HTTP zur Datenquelle (JSON-Beispiellieferungen über eine Attrappe) |
| **P3** | SF-03 (Abb. 7) | T3-1 bis T3-5, T3-2 zusätzlich mit Fahrrad und Auto | HTTP `POST /weg`; HERE Routing API v8 und Public Transit API v8 |

Technik: Python 3.12.7, FastAPI, uvicorn, PostgreSQL 16 mit PostGIS 3, psycopg 3 (async, Verbindungspool), httpx,
Docker und Docker Compose. Alles läuft auf einem Mac mit Apple-Chip (arm64). Der Datenbankport wird nicht freigegeben.

## Voraussetzungen

- Docker Desktop mit Docker Compose ab v2.24 (wegen `env_file … required: false`)
- Für P3: eigener HERE-Schlüssel in `here.env`:
  ```bash
  cp here.env.vorlage here.env
  # in here.env den Platzhalter HIER_SCHLUESSEL_EINTRAGEN durch den Schlüssel ersetzen
  ```
  `here.env` steht in `.gitignore` und `.dockerignore`. Die Datei kommt nur zur Laufzeit in den Container
  `modul-p3` (`env_file`), nie ins Image und nie in Git. Das Modul protokolliert keine HERE-URLs, und der
  Mitschnitt für P3 enthält weder Schlüssel noch URL.

## Starten, Ausführen, Beenden

Alle Befehle laufen im Hauptordner. Jeder Prototyp beginnt mit einem leeren Datenbestand (`down -v`).

### P1 – Gesamtablauf und SF-02 mit Lasttest

P1 läuft über ein Skript auf dem Mac, weil G-4 das Modul wie der Betrieb beendet (SIGTERM per
`docker compose stop`):

```bash
./prototypen/p1/ausfuehren.sh
```

Das Skript startet Datenbank, Attrappe und `modul-p1`, führt Teil 1 aus (G-2, G-1, T2-1 bis T2-4, Befüllung mit
200.000 Restaurants, G-3, Lasttest) und danach G-4. Am Ende beendet es alles. Dauer: etwa 5 Minuten.
Falls das Skript abbricht, lässt sich alles von Hand beenden:

```bash
docker compose --profile p1 down -v
```

### P2 – SF-01

```bash
docker compose --profile p2 down -v                  # leerer Ausgangszustand
docker compose --profile p2 up -d --build --wait     # starten (DB, Attrappe, modul-p2)
docker compose --profile p2 run --rm p2-test         # ausführen (T1-1 bis T1-7, etwa 2 Minuten)
docker compose --profile p2 down -v                  # beenden
```

### P3 – SF-03 mit HERE

Bitte tagsüber ausführen, weil T3-3 öffentliche Verkehrsmittel braucht. Pro Lauf gehen höchstens 5 Anfragen an HERE.

```bash
docker compose --profile p3 down -v
docker compose --profile p3 up -d --build --wait     # starten (DB, Attrappe, modul-p3, modul-p3-ohne-here)
docker compose --profile p3 run --rm p3-test         # ausführen
docker compose --profile p3 down -v                  # beenden
```

### Nützlich

```bash
docker compose --profile p2 logs -f modul-p2         # Log eines Moduls verfolgen
docker compose --profile p3 run --rm --entrypoint python p3-test /prototypen/p3/test_flexpolyline.py  # nur Decoder-Test
```

Die Schnittstellenbeschreibung erzeugt FastAPI automatisch unter `/docs` bzw. `/openapi.json` des jeweiligen
Moduls. Im Compose-Netz ist sie zum Beispiel unter `http://modul-p2:8000/docs` erreichbar.

## Aufbau

```
modul/        Code des Moduls (kommt ins Image)
prototypen/   Test-Runner P1–P3, gemeinsame Hilfen, Attrappe für Datenquellen und HERE-Stub
daten/        JSON-Beispiellieferungen (P2 je Testfall in daten/p2/T1-x/), Testdaten P1/P3, SQL für den Lasttest
db/           Datenbank-Image (postgres:16-bookworm + postgresql-16-postgis-3), Schema und Stammlisten
ergebnisse/   Protokolle der Prototypen; here_mitschnitt/ (P3, in .gitignore)
```

| Compose-Dienst | Aufgabe |
|---|---|
| `db` | PostgreSQL 16 + PostGIS 3, ohne freigegebenen Port |
| `attrappe` | Datenquellen (je Phase umschaltbar, Abruf-Protokoll) und HERE-Stub für P1. Nur Testinfrastruktur |
| `modul-p1` | Modul mit 15 s Intervall, Quellen aus der Attrappe, HERE-Stub |
| `modul-p2` | Modul mit 5 s Intervall, Quellen `quelle_a` und `quelle_b` aus der Attrappe |
| `modul-p3` | Modul mit echtem HERE (Schlüssel aus `here.env`), Mitschnitt nach `ergebnisse/here_mitschnitt/` |
| `modul-p3-ohne-here` | Modul mit nicht auflösbarem HERE-Host (`here.invalid`) für T3-1 und T3-4 |
| `p1-test`, `p2-test`, `p3-test` | Test-Runner (Profil `runner`, starten nur über `docker compose run`) |

## Schnittstelle zur Basis-App (BasisAppSchnittstelle, Abb. 9)

Die JSON-Schlüssel folgen dem Fachklassenmodell (Abb. 2/3), geschrieben ohne Umlaute. Als technische Ergänzung
kommt die `id` des Restaurants hinzu: Sie steht im Suchergebnis und ist das Zielrestaurant der Weganfrage.

| Fall | HTTP | Inhalt |
|---|---|---|
| Suchergebnis (auch ohne Treffer, dann mit `anpassungsvorschlag`) | 200 | `{"passendesRestaurant": [...], "anpassungsvorschlag": null \| "..."}` |
| Wegdaten | 200 | `{"wegabschnitt": [{"fortbewegungsart", "verlauf": [Standort, ...], "linie", "abfahrtszeit"}]}` |
| Abbruch mit Hinweis zur Korrektur (2.2, 3.2) | 422 | `{"hinweis": "Anfrage abgebrochen, bitte korrigieren: ..."}` |
| Keine Wegdaten verfügbar (3.7) | 503 | `{"hinweis": "Keine Wegdaten verfügbar: ..."}` |

Suchanfrage (`POST /suche`), `filterkriterien` optional:

```json
{
  "standort": {"breitengrad": 48.13743, "laengengrad": 11.57549},
  "blickfeld": {"blickrichtungInGrad": 90, "oeffnungswinkelInGrad": 90, "reichweiteInMetern": 500},
  "filterkriterien": {
    "mindestpreis": {"betragInEuro": 5}, "hoechstpreis": {"betragInEuro": 12},
    "gewuenschteErnaehrungsart": ["vegan"], "ausgeschlossenesAllergen": ["Sesam"],
    "bevorzugteZutat": ["Brokkoli"], "abgelehnteZutat": [],
    "bevorzugteKategorie": ["Italienisch"], "abgelehnteKategorie": []
  }
}
```

Weganfrage (`POST /weg`), Fortbewegungsart `zuFuss`, `fahrrad`, `auto` oder `oeffentlicheVerkehrsmittel`:

```json
{"startstandort": {"breitengrad": 48.13743, "laengengrad": 11.57549}, "zielrestaurant": 1, "fortbewegungsart": "zuFuss"}
```

Feste Hinweise bei Aktion 3.7:

| HERE-Antwort | Hinweis |
|---|---|
| HTTP 200 mit leerer `routes`-Liste | Keine Wegdaten verfügbar: Das Fremdsystem hat keinen Weg ermittelt. |
| anderes 4xx (z. B. 400) | Keine Wegdaten verfügbar: Das Fremdsystem hat die Wegberechnung abgelehnt. |
| 401, 403, 429, 5xx, Netzfehler, Zeitüberschreitung, unbrauchbare 200-Antwort | Keine Wegdaten verfügbar: Das Fremdsystem ist nicht erreichbar. |

## Format der Datenquellen-Lieferung (Annahme)

Solange es keinen Zugang zu speisekarte.de gibt, nutzen die Prototypen dieses Format (`daten/`):

```json
{"restaurants": [{"id": "a1", "name": "Pizzeria Roma", "lat": 52.52, "lon": 13.405, "kueche": ["Italienisch"],
  "gerichte": [{"name": "Pizza Margherita", "preis": 8.5, "allergene": ["Gluten", "Milch"],
                "ernaehrung": ["vegetarisch"], "zutaten": ["Tomate"], "kategorien": ["Pizza"]}]}]}
```

`null` oder ein fehlendes Feld heißt „Angabe fehlt“, `[]` heißt „bekannt: keine“. Relevante Angaben sind Preis,
Allergene und Ernährungsarten. Fehlen sie oder sind sie nicht zuordenbar, bekommt das Angebot einen Prüfhinweis.

## Aktion im Diagramm → Datei/Funktion

| Aktion | Bezeichnung im Diagramm | Datei / Funktion |
|---|---|---|
| 0.1 | Eingestelltes Aktualisierungsintervall übernehmen | `modul/main.py` `lifespan` → `modul/konfiguration.py` `lade_konfiguration` |
| 0.2 | Aktualisierungsintervall abgelaufen | `modul/main.py` `aktualisierungsschleife`, `modul/datenbank.py` `sekunden_bis_intervallablauf` |
| 0.3 | SF-01 Restaurant- und Speisekartendaten aktualisieren | `modul/main.py` `aktualisierungsschleife` → `modul/sf01_aktualisieren.py` `aktualisiere`; Laufende: `modul/datenbank.py` `schreibe_laufende` |
| 0.4 | Suchanfrage empfangen | `modul/main.py` `suche` (Route `POST /suche`) |
| 0.5 | SF-02 Passende Restaurants und Essensangebote im Blickfeld suchen | `modul/main.py` `suche` → `modul/sf02_suchen.py` `suche` |
| 0.6 | Weganfrage empfangen | `modul/main.py` `weg` (Route `POST /weg`) |
| 0.7 | SF-03 Lauf- oder Fahrweg zu einem Restaurant ermitteln | `modul/main.py` `weg` → `modul/sf03_weg.py` `ermittle_weg` |
| 0.8 | Beenden angefordert | SIGTERM an uvicorn; `modul/main.py` `lifespan` (Teil nach `yield`) |
| 0.9 | Keine neuen Anfragen annehmen und laufende Vorgänge abschließen | uvicorn (keine neuen Verbindungen, laufende Anfragen fertig); `modul/main.py` `lifespan`: `stopp.set()`, `await aufgabe` |
| 1.1 | Restaurantdaten bei Datenquelle anfordern | `modul/sf01_aktualisieren.py` `aktualisiere` → `modul/datenquelle.py` `fordere_restaurantdaten_an` |
| 1.2 | Restaurants mit Speisekarten liefern (Datenquelle) | Fremdsystem; im Prototyp `prototypen/attrappe/app.py` `quelle` |
| 1.3 | Pflichtangaben des Restaurants prüfen | `modul/sf01_aktualisieren.py` `pruefe_pflichtangaben` (und `externe_kennung`) |
| 1.4 | Unterschiedliche Schreibweisen vereinheitlichen | `modul/vereinheitlichung.py` `vereinheitliche`, `Vokabular.ordne_zu`, `Vokabular.ordne_liste_zu` |
| 1.5 | Unvollständige Essensangebote mit Prüfhinweis versehen | `modul/vereinheitlichung.py` `versehe_mit_pruefhinweis` |
| 1.6 | Restaurant mit Speisekarte, Datenquelle und Aktualisierungszeitpunkt speichern | `modul/sf01_aktualisieren.py` `speichere` |
| 1.7 | Nicht mehr gelieferte Restaurants dieser Datenquelle entfernen | `modul/sf01_aktualisieren.py` `entferne_nicht_mehr_gelieferte` |
| 2.1 | Angaben der Suchanfrage prüfen | `modul/sf02_suchen.py` `pruefe_suchanfrage` (Hilfen in `modul/eingaben.py`) |
| 2.2 | Abbruch mit Hinweis zur Korrektur an Basis-App melden | `modul/sf02_suchen.py` `suche` (HTTP 422) |
| 2.3 | Restaurants im Blickfeld ermitteln | `modul/sf02_suchen.py` `SQL_SUCHE`, Teil `im_blickfeld` |
| 2.4 | Passende Essensangebote ermitteln | `modul/sf02_suchen.py` `SQL_SUCHE`, Teil `passend` |
| 2.5 | Aktualitätshinweis für veraltete Restaurants ermitteln | `modul/sf02_suchen.py` `suche` (`AKTUALITAETSHINWEIS`) |
| 2.6 | Anpassungsvorschlag für Filter oder Blickfeld erstellen | `modul/sf02_suchen.py` `anpassungsvorschlag` |
| 2.7 | Suchergebnis erstellen | `modul/sf02_suchen.py` `suche` |
| 2.8 | Suchergebnis an Basis-App übergeben | `modul/sf02_suchen.py` `suche` → `modul/main.py` `suche` (HTTP 200) |
| 3.1 | Angaben der Weganfrage prüfen | `modul/sf03_weg.py` `pruefe_weganfrage` (Hilfen in `modul/eingaben.py`) |
| 3.2 | Abbruch mit Hinweis zur Korrektur an Basis-App melden | `modul/sf03_weg.py` `ermittle_weg` (HTTP 422) |
| 3.3 | Wegdaten ab dem Anfragezeitpunkt beim Fremdsystem anfordern | `modul/sf03_weg.py` `ermittle_weg` → `modul/here_wegdaten.py` `ermittle_weg` |
| 3.4 | Weg ermitteln (Fremdsystem) | HERE; Auswertung der Antwort in `modul/here_wegdaten.py` `ermittle_weg` |
| 3.5 | Wegdaten liefern (Fremdsystem) | HERE; Umwandlung in `modul/here_wegdaten.py` `_wegabschnitt`, `modul/flexpolyline.py` `dekodiere` |
| 3.6 | Wegdaten an Basis-App übergeben | `modul/sf03_weg.py` `ermittle_weg` → `modul/main.py` `weg` (HTTP 200) |
| 3.7 | Abbruch mit Hinweis auf fehlende Wegdaten an Basis-App melden | `modul/sf03_weg.py` `ermittle_weg` (HTTP 503, `HINWEIS_*`) |

## Festlegungen für die Prototypen

- **Blickfeld:** Ein Restaurant liegt im Blickfeld, wenn es höchstens `reichweiteInMetern` entfernt ist
  (`ST_DWithin` auf dem Ellipsoid) und die Richtung (`ST_Azimuth`) höchstens um Öffnungswinkel/2 von der
  Blickrichtung abweicht. Bei 360° zählt nur die Entfernung.
- **Treffer:** Ohne Filter erscheinen alle Restaurants im Blickfeld, auch solche ohne Angebote. Mit Filter erscheinen
  nur Restaurants mit mindestens einem passenden Angebot.
- **Filter:** Ein Angebot passt nur, wenn es alle gesetzten Filter erfüllt. Innerhalb eines Filters genügt ein
  Treffer. Abneigungen und Allergene schließen schon bei einem Treffer aus. Ein bekanntes ausgeschlossenes Allergen
  schließt auch bei unvollständiger Allergenangabe aus. Fehlt die Angabe zu einem gesetzten Filter (Preis,
  Ernährungsart), bleibt das Angebot mit Prüfhinweis enthalten. Filterwerte werden exakt mit den Stammbezeichnungen
  (`db/02_stammdaten.sql`) verglichen. Unbekannte Werte führen zu 2.2.
- **Intervall:** `AKTUALISIERUNGSINTERVALL_SEKUNDEN`, Standard eine Woche, wird nur beim Start gelesen (0.1). Es
  zählt ab dem Ende des letzten Laufs (Tabelle `modulzustand`). Gab es noch keinen Lauf, gilt es als abgelaufen.
- **Aktualitätshinweis:** gesetzt, wenn die letzte Aktualisierung mindestens zwei Intervalle zurückliegt.
- **Beenden:** Laufende Such- und Weganfragen werden fertig beantwortet. Ein laufender SF-01-Lauf wird vollständig
  abgeschlossen (`stop_grace_period: 10m`).
- **Lasttest:** 200.000 Restaurants mit je 10 statt 50 Essensangeboten, eine Minute lang 60 Suchanfragen pro Sekunde.
  Erfüllt, wenn alle korrekt beantwortet werden. Mittelwert, p95 und p99 werden nur protokolliert.

## KI-Exporte

`ki_exporte/` enthält die Verläufe von Claude Code zu Anhang A der Arbeit.
