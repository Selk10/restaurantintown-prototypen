"""Zugriff auf PostgreSQL/PostGIS mit psycopg 3 (async) und Verbindungspool."""

from __future__ import annotations

from psycopg_pool import AsyncConnectionPool

from .konfiguration import Konfiguration


async def oeffne_pool(konf: Konfiguration) -> AsyncConnectionPool:
    pool = AsyncConnectionPool(
        konf.datenbank_url,
        min_size=2,
        max_size=konf.pool_max,
        open=False,
        timeout=60,
        name="restaurantintown",
    )
    await pool.open(wait=True, timeout=60)
    return pool


async def sekunden_bis_intervallablauf(pool: AsyncConnectionPool, instanz: str, intervall_s: float) -> float | None:
    """Sekunden bis zum Ablauf des Intervalls, gezählt ab dem Ende des letzten Laufs.
    None heißt: Es gab noch keinen Lauf, das Intervall gilt als abgelaufen."""
    async with pool.connection() as conn:
        zeile = await (await conn.execute(
            "SELECT extract(epoch FROM (letzte_aktualisierung + make_interval(secs => %s) - clock_timestamp()))::float8 "
            "FROM modulzustand WHERE instanz = %s",
            (intervall_s, instanz),
        )).fetchone()
    return None if zeile is None else zeile[0]


async def schreibe_laufende(pool: AsyncConnectionPool, instanz: str) -> None:
    """Hält das Ende eines Aktualisierungslaufs fest."""
    async with pool.connection() as conn:
        await conn.execute(
            "INSERT INTO modulzustand (instanz, letzte_aktualisierung) VALUES (%s, clock_timestamp()) "
            "ON CONFLICT (instanz) DO UPDATE SET letzte_aktualisierung = EXCLUDED.letzte_aktualisierung",
            (instanz,),
        )
