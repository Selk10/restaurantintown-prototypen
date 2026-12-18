# Datenbank für RestaurantInTown: PostgreSQL 16 mit PostGIS 3.
# Gebaut aus postgres:16-bookworm, weil es dieses Image nativ für arm64
# (Mac mit Apple-Chip) gibt. PostGIS kommt aus dem PGDG-Paket.
FROM postgres:16-bookworm

RUN apt-get update \
 && apt-get install -y --no-install-recommends postgresql-16-postgis-3 \
 && rm -rf /var/lib/apt/lists/*

# Wird beim ersten Start mit leerem Volume in dieser Reihenfolge ausgeführt.
COPY 01_schema.sql 02_stammdaten.sql /docker-entrypoint-initdb.d/
