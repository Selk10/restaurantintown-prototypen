#!/usr/bin/env bash
# P1 – Gesamtablauf und SF-02 mit Lasttest.
# Läuft auf dem Host (Mac), weil G-4 das Modul wie der Betrieb beenden muss (docker compose stop = SIGTERM).
# Aufruf aus dem Hauptordner:  ./prototypen/p1/ausfuehren.sh
set -uo pipefail
cd "$(dirname "$0")/../.."

COMPOSE=(docker compose --profile p1)

echo "== P1: Ausgangszustand herstellen (leerer Datenbestand) =="
"${COMPOSE[@]}" down -v --remove-orphans
"${COMPOSE[@]}" build || exit 1
rm -f ergebnisse/.p1_teil1.json ergebnisse/.p1_g4_bereit

echo "== P1: Datenbank und Attrappe starten =="
"${COMPOSE[@]}" up -d --wait db attrappe || exit 1

echo "== P1: Modul starten (Betriebsschnittstelle: starten) =="
MODUL_START=$(date +%s)
"${COMPOSE[@]}" up -d modul-p1 || exit 1

echo "== P1: Teil 1 (G-1, G-2, T2-1 bis T2-4, G-3, Lasttest) =="
"${COMPOSE[@]}" run --rm -e MODUL_START="$MODUL_START" p1-test teil1 || exit 1

echo "== P1: G-4 (Beenden während laufender Anfragen) =="
"${COMPOSE[@]}" run --rm -T p1-test g4 &
RUNNER=$!
for _ in $(seq 1 600); do
  [ -f ergebnisse/.p1_g4_bereit ] && break
  sleep 0.2
done
sleep 2
echo "== P1: Betriebsschnittstelle: beenden (SIGTERM an modul-p1) =="
"${COMPOSE[@]}" stop modul-p1
wait "$RUNNER"
ERGEBNIS=$?

echo "== P1: Umgebung beenden =="
"${COMPOSE[@]}" down -v --remove-orphans

if [ "$ERGEBNIS" -eq 0 ]; then
  echo "P1: alle Testfälle erfüllt. Protokoll siehe ergebnisse/."
else
  echo "P1: nicht alle Testfälle erfüllt. Protokoll siehe ergebnisse/."
fi
exit "$ERGEBNIS"
