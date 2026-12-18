-- Eigener Datenbestand von RestaurantInTown (Fachklassenmodell Abb. 2, Datentypen Abb. 3).
-- Gespeichert werden nur Restaurants mit Speisekarten und Essensangeboten sowie
-- Zutaten, Allergene, Ernährungsarten und Kategorien (Kap. 4.1). Alle übrigen
-- Klassen (Suchanfrage, Filterkriterien, Suchergebnis, Weganfrage, Wegdaten,
-- Wegabschnitt) bestehen nur für die Dauer einer Anfrage.

CREATE EXTENSION IF NOT EXISTS postgis;

-- Stammlisten für das Vereinheitlichen (Aktion 1.4) und den exakten Filterabgleich (Aktion 2.1).
-- art: allergen | ernaehrungsart | zutat | kategorie (Kategorie = Küchenrichtung oder Speiseart)
CREATE TABLE stammbezeichnung (
    art          text NOT NULL CHECK (art IN ('allergen', 'ernaehrungsart', 'zutat', 'kategorie')),
    bezeichnung  text NOT NULL,
    PRIMARY KEY (art, bezeichnung)
);

-- Bekannte Schreibweisen je Stammbezeichnung. Die Schreibweise ist bereits
-- normalisiert gespeichert: getrimmt, Leerräume zusammengefasst, Unicode NFC, klein.
CREATE TABLE synonym (
    art          text NOT NULL,
    schreibweise text NOT NULL,
    bezeichnung  text NOT NULL,
    PRIMARY KEY (art, schreibweise),
    FOREIGN KEY (art, bezeichnung) REFERENCES stammbezeichnung (art, bezeichnung)
);

-- Restaurant (Abb. 2): name, standort, letzteAktualisierung, datenquelle, Rolle küchenrichtung.
-- Technische Ergänzungen (abgestimmt):
--   id          interne Kennung; im Suchergebnis enthalten und Zielrestaurant der Weganfrage
--   externe_id  Kennung des Restaurants in seiner Datenquelle; mit datenquelle eindeutig,
--               dient dem Abgleich in Aktion 1.6 und 1.7
-- Der Aktualitätshinweis ist abgeleitet (/aktualitätshinweis) und wird beim Suchen berechnet.
CREATE TABLE restaurant (
    id                     bigserial PRIMARY KEY,
    datenquelle            text NOT NULL,
    externe_id             text NOT NULL,
    name                   text NOT NULL CHECK (name <> ''),
    standort               geography(Point, 4326) NOT NULL,
    letzte_aktualisierung  timestamptz NOT NULL,
    kuechenrichtungen      text[] NOT NULL DEFAULT '{}',
    UNIQUE (datenquelle, externe_id)
);

-- Räumlicher Index für die Suche im Blickfeld (Aktion 2.3)
CREATE INDEX restaurant_standort_gist ON restaurant USING gist (standort);

-- Essensangebot (Abb. 2): bezeichnung, preis [0..1], prüfhinweis [0..1] und die
-- Rollen enthaltenesAllergen, zutreffendeErnährungsart, enthalteneZutat, angebotskategorie.
-- Die Speisekarte (Abb. 2, ohne Attribute) ist die Menge der Angebote eines Restaurants.
-- Die Merkmale stehen als Stammbezeichnungen in Arrays. Für die relevanten Angaben
-- Allergene und Ernährungsarten hält *_vollstaendig fest, ob die Lieferung vollständig
-- und ganz zuordenbar war. Ein fehlender Preis ist NULL.
CREATE TABLE essensangebot (
    id                             bigserial PRIMARY KEY,
    restaurant_id                  bigint NOT NULL REFERENCES restaurant (id) ON DELETE CASCADE,
    bezeichnung                    text NOT NULL CHECK (bezeichnung <> ''),
    preis_euro                     numeric(10, 2) CHECK (preis_euro >= 0),
    pruefhinweis                   text,
    allergene                      text[] NOT NULL DEFAULT '{}',
    allergene_vollstaendig         boolean NOT NULL,
    ernaehrungsarten               text[] NOT NULL DEFAULT '{}',
    ernaehrungsarten_vollstaendig  boolean NOT NULL,
    zutaten                        text[] NOT NULL DEFAULT '{}',
    kategorien                     text[] NOT NULL DEFAULT '{}'
);

CREATE INDEX essensangebot_restaurant_idx ON essensangebot (restaurant_id);

-- Zeitpunkt, an dem der letzte Aktualisierungslauf (SF-01) einer Modulinstanz endete.
-- Das Aktualisierungsintervall zählt ab hier. Gibt es keine Zeile, gilt es als abgelaufen (Aktion 0.2).
CREATE TABLE modulzustand (
    instanz                text PRIMARY KEY,
    letzte_aktualisierung  timestamptz NOT NULL
);
