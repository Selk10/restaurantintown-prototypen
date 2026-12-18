-- Lasttest P1: Datenbestand nach dem Mengengerüst aus Kap. 7.2, reduziert (abgestimmt):
-- 200.000 Restaurants mit je 10 statt 50 Essensangeboten, also 2 Mio. Essensangebote.
-- Die Hälfte liegt gehäuft um zehn Großstädte (etwa ±10 km), der Rest verteilt sich
-- gleichmäßig über das Gebiet Deutschland (Begrenzungsrechteck).
-- Datenquelle 'lasttest' ist im Modul nicht eingetragen. SF-01 lässt diese Restaurants daher unverändert.

SELECT setseed(0.20261218);

INSERT INTO restaurant (datenquelle, externe_id, name, standort, letzte_aktualisierung, kuechenrichtungen)
SELECT 'lasttest',
       'L' || g,
       'Lasttest-Restaurant ' || g,
       CASE WHEN g % 2 = 0 THEN
           ST_SetSRID(ST_MakePoint(
               (ARRAY[13.4050, 9.9937, 11.5755, 6.9603, 8.6821, 9.1829, 6.7735, 12.3731, 7.4653, 7.0116])[1 + (g / 2) % 10]
                   + (random() - 0.5) * 0.30,
               (ARRAY[52.5200, 53.5511, 48.1374, 50.9375, 50.1109, 48.7758, 51.2277, 51.3397, 51.5136, 51.4556])[1 + (g / 2) % 10]
                   + (random() - 0.5) * 0.20), 4326)::geography
       ELSE
           ST_SetSRID(ST_MakePoint(5.9 + random() * 9.1, 47.3 + random() * 7.7), 4326)::geography
       END,
       now(),
       ARRAY[(ARRAY['Italienisch', 'Asiatisch', 'Deutsch', 'Griechisch', 'Indisch', 'Türkisch'])[1 + g % 6]]
FROM generate_series(1, 200000) AS g;

INSERT INTO essensangebot (restaurant_id, bezeichnung, preis_euro, pruefhinweis,
                           allergene, allergene_vollstaendig, ernaehrungsarten, ernaehrungsarten_vollstaendig,
                           zutaten, kategorien)
SELECT r.id,
       'Gericht ' || n,
       CASE WHEN (r.id + n) % 25 = 0 THEN NULL ELSE round((4 + random() * 21)::numeric, 2) END,
       CASE WHEN (r.id + n) % 25 = 0 OR (r.id + n) % 20 = 0
            THEN 'Angaben unvollständig. Bitte fehlende Angaben selbst im Restaurant prüfen.' END,
       CASE (r.id + n) % 5
            WHEN 0 THEN ARRAY['Gluten', 'Milch']
            WHEN 1 THEN ARRAY['Eier']
            WHEN 2 THEN ARRAY[]::text[]
            WHEN 3 THEN ARRAY['Soja', 'Sesam']
            ELSE ARRAY['Fisch'] END,
       (r.id + n) % 20 <> 0,
       CASE (r.id + n) % 3
            WHEN 0 THEN ARRAY['vegan', 'vegetarisch']
            WHEN 1 THEN ARRAY['vegetarisch']
            ELSE ARRAY[]::text[] END,
       true,
       CASE (r.id + n) % 4
            WHEN 0 THEN ARRAY['Tomate', 'Mozzarella']
            WHEN 1 THEN ARRAY['Reis', 'Tofu']
            WHEN 2 THEN ARRAY['Kartoffel', 'Rindfleisch']
            ELSE ARRAY['Nudeln', 'Pilze'] END,
       CASE (r.id + n) % 4
            WHEN 0 THEN ARRAY['Pizza']
            WHEN 1 THEN ARRAY['Bowl']
            WHEN 2 THEN ARRAY['Hauptgericht']
            ELSE ARRAY['Pasta'] END
FROM restaurant r
CROSS JOIN generate_series(1, 10) AS n
WHERE r.datenquelle = 'lasttest';

ANALYZE restaurant;
ANALYZE essensangebot;
