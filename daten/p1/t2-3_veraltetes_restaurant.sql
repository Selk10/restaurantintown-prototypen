-- Vorbedingung T2-3: Ein Restaurant wurde seit mindestens zwei Intervallen nicht aktualisiert.
-- Es gehört zur Datenquelle p1_altquelle, die nicht erreichbar ist.
-- Deshalb bleibt sein Stand bei jeder Aktualisierung erhalten.
-- Lage: rund 250 m in Richtung 110° vom Suchstandort (48.13743, 11.57549).
WITH r AS (
    INSERT INTO restaurant (datenquelle, externe_id, name, standort, letzte_aktualisierung, kuechenrichtungen)
    VALUES ('p1_altquelle', 'alt-1', 'Altes Wirtshaus',
            ST_SetSRID(ST_MakePoint(11.57865, 48.13666), 4326)::geography,
            now() - interval '30 days', ARRAY['Deutsch'])
    RETURNING id
)
INSERT INTO essensangebot (restaurant_id, bezeichnung, preis_euro, pruefhinweis,
                           allergene, allergene_vollstaendig, ernaehrungsarten, ernaehrungsarten_vollstaendig,
                           zutaten, kategorien)
SELECT r.id, a.bezeichnung, a.preis, NULL, a.allergene, true, a.ernaehrungsarten, true, a.zutaten, a.kategorien
FROM r, (VALUES
    ('Gemüsecurry',    9.50::numeric, ARRAY['Sellerie'], ARRAY['vegan', 'vegetarisch'], ARRAY['Kartoffel', 'Linsen'],         ARRAY['Curry']),
    ('Schweinebraten', 14.00::numeric, ARRAY[]::text[], ARRAY[]::text[],               ARRAY['Schweinefleisch', 'Kartoffel'], ARRAY['Hauptgericht'])
) AS a(bezeichnung, preis, allergene, ernaehrungsarten, zutaten, kategorien);
