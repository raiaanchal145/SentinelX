"""
The S8a auto-incident migration (f3a4b5c6d7e8) against a scratch
database, so the real dev/test databases are never touched -- same
pattern and scratch-db plumbing as test_migration_invite_only.py:

- upgrade head from EMPTY: organization_settings gets the two new
  nullable columns, incident_alerts gets the new unique index on
  alert_id alone.
- downgrade -1: both columns and the index are gone; the migration
  below (f1a2b3c4d5e6) is otherwise undisturbed.
- upgrade head from POPULATED: an existing organization_settings row
  (with the two new columns absent) survives the upgrade with both new
  columns NULL; an existing incident_alerts row is untouched.
- upgrade FAILS on a database that already has the same alert linked
  to two different incidents -- the new unique index can't be created
  over duplicate data. This is a real, documented operational risk
  (docs/DECISIONS.md "S8a Auto-incident rule"): an operator hitting
  this needs to resolve the duplicate link(s) manually before this
  migration can apply. Proven here rather than assumed, since nothing
  in this prompt's own steps says what should happen in that case.
"""

import asyncio

import asyncpg
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from alembic import command
from alembic.config import Config

from app.config import settings

MIGRATION_HEAD = "f3a4b5c6d7e8"
PREVIOUS_REVISION = "f1a2b3c4d5e6"
SCRATCH_DB = "sentinelx_migration_scratch_s8a"


def _alembic_config() -> Config:
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", settings.database_url)
    return cfg


def _scratch_url() -> str:
    root, _, _dbname = settings.database_url.rpartition("/")
    return f"{root}/{SCRATCH_DB}"


async def _recreate_scratch_database():
    root, _, _dbname = settings.database_url.rpartition("/")
    maintenance_dsn = f"{root}/postgres".replace("postgresql+asyncpg://", "postgresql://")
    conn = await asyncpg.connect(maintenance_dsn)
    try:
        await conn.execute(f'DROP DATABASE IF EXISTS "{SCRATCH_DB}" WITH (FORCE)')
        await conn.execute(f'CREATE DATABASE "{SCRATCH_DB}"')
    finally:
        await conn.close()


async def _drop_scratch_database():
    root, _, _dbname = settings.database_url.rpartition("/")
    maintenance_dsn = f"{root}/postgres".replace("postgresql+asyncpg://", "postgresql://")
    conn = await asyncpg.connect(maintenance_dsn)
    try:
        await conn.execute(f'DROP DATABASE IF EXISTS "{SCRATCH_DB}" WITH (FORCE)')
    finally:
        await conn.close()


async def _column_exists(engine, table: str, column: str) -> bool:
    async with engine.connect() as conn:
        return bool(
            (
                await conn.execute(
                    text(
                        "SELECT 1 FROM information_schema.columns "
                        "WHERE table_name = :t AND column_name = :c"
                    ),
                    {"t": table, "c": column},
                )
            ).scalar()
        )


async def _index_exists(engine, index_name: str) -> bool:
    async with engine.connect() as conn:
        return bool(
            (
                await conn.execute(
                    text("SELECT 1 FROM pg_indexes WHERE indexname = :n"), {"n": index_name}
                )
            ).scalar()
        )


async def test_upgrade_empty_downgrade_and_upgrade_populated(monkeypatch):
    scratch_url = _scratch_url()
    monkeypatch.setattr(settings, "database_url", scratch_url)
    await _recreate_scratch_database()
    try:
        engine = create_async_engine(scratch_url, poolclass=NullPool)

        # --------------------------------------------------------------
        # 1. Empty database -> upgrade head: both columns + the unique
        #    index exist.
        # --------------------------------------------------------------
        await asyncio.to_thread(command.upgrade, _alembic_config(), "head")

        async with engine.connect() as conn:
            version = (await conn.execute(text("SELECT version_num FROM alembic_version"))).scalar()
            assert version == MIGRATION_HEAD

        assert await _column_exists(engine, "organization_settings", "auto_incident_threshold")
        assert await _column_exists(engine, "organization_settings", "auto_incident_min_confidence")
        assert await _index_exists(engine, "uq_incident_alerts_alert_id")

        # --------------------------------------------------------------
        # 2. Downgrade -1: both columns and the index are gone again.
        # --------------------------------------------------------------
        await asyncio.to_thread(command.downgrade, _alembic_config(), "-1")

        async with engine.connect() as conn:
            version = (await conn.execute(text("SELECT version_num FROM alembic_version"))).scalar()
            assert version == PREVIOUS_REVISION

        assert not await _column_exists(engine, "organization_settings", "auto_incident_threshold")
        assert not await _column_exists(engine, "organization_settings", "auto_incident_min_confidence")
        assert not await _index_exists(engine, "uq_incident_alerts_alert_id")

        # --------------------------------------------------------------
        # 3. Populated database -> upgrade head: an existing
        #    organization_settings row (pre-dating the new columns)
        #    survives with both new columns NULL; an existing
        #    incident_alerts row is untouched.
        # --------------------------------------------------------------
        async with engine.begin() as conn:
            org_id = (
                await conn.execute(
                    text(
                        "INSERT INTO organizations (id, name, status, soc_mode, created_via) "
                        "VALUES (gen_random_uuid(), 'S8a Populated Org', 'active', 'managed', 'self_signup') "
                        "RETURNING id"
                    )
                )
            ).scalar()
            await conn.execute(
                text(
                    "INSERT INTO organization_settings (id, organization_id, auto_ticket_threshold, "
                    "auto_ticket_min_confidence) VALUES (gen_random_uuid(), :org, 'high', 0.5)"
                ),
                {"org": org_id},
            )

            alert_id = (
                await conn.execute(
                    text(
                        "INSERT INTO alerts (id, organization_id, kind, severity, status, title, "
                        "first_seen_at, last_seen_at, event_count) "
                        "VALUES (gen_random_uuid(), :org, 'detection', 'high', 'new', 'Pre-existing alert', "
                        "now(), now(), 1) RETURNING id"
                    ),
                    {"org": org_id},
                )
            ).scalar()
            incident_id = (
                await conn.execute(
                    text(
                        "INSERT INTO incidents (id, organization_id, title, severity, status) "
                        "VALUES (gen_random_uuid(), :org, 'Pre-existing incident', 'high', 'new') RETURNING id"
                    ),
                    {"org": org_id},
                )
            ).scalar()
            await conn.execute(
                text("INSERT INTO incident_alerts (incident_id, alert_id) VALUES (:i, :a)"),
                {"i": incident_id, "a": alert_id},
            )

        await asyncio.to_thread(command.upgrade, _alembic_config(), "head")

        async with engine.connect() as conn:
            row = (
                await conn.execute(
                    text(
                        "SELECT auto_incident_threshold, auto_incident_min_confidence, auto_ticket_threshold "
                        "FROM organization_settings WHERE organization_id = :org"
                    ),
                    {"org": org_id},
                )
            ).one()
            assert row.auto_incident_threshold is None
            assert row.auto_incident_min_confidence is None
            assert row.auto_ticket_threshold == "high"  # untouched, pre-existing data

            linked = (
                await conn.execute(
                    text("SELECT 1 FROM incident_alerts WHERE incident_id = :i AND alert_id = :a"),
                    {"i": incident_id, "a": alert_id},
                )
            ).scalar()
            assert linked == 1

        await engine.dispose()
    finally:
        await _drop_scratch_database()


async def test_upgrade_fails_when_an_alert_is_already_linked_to_two_incidents(monkeypatch):
    """A real, documented operational risk: on a database where the
    pre-existing lack of a unique constraint let one alert be linked to
    two different incidents (the manual POST /incidents/from-alerts gap
    this migration also closes -- docs/DECISIONS.md "S8a Auto-incident
    rule"), the new unique index cannot be created and this migration
    must fail loudly rather than silently drop one of the links."""
    scratch_url = _scratch_url()
    monkeypatch.setattr(settings, "database_url", scratch_url)
    await _recreate_scratch_database()
    try:
        await asyncio.to_thread(command.upgrade, _alembic_config(), PREVIOUS_REVISION)

        engine = create_async_engine(scratch_url, poolclass=NullPool)
        async with engine.begin() as conn:
            org_id = (
                await conn.execute(
                    text(
                        "INSERT INTO organizations (id, name, status, soc_mode, created_via) "
                        "VALUES (gen_random_uuid(), 'S8a Duplicate Org', 'active', 'managed', 'self_signup') "
                        "RETURNING id"
                    )
                )
            ).scalar()
            alert_id = (
                await conn.execute(
                    text(
                        "INSERT INTO alerts (id, organization_id, kind, severity, status, title, "
                        "first_seen_at, last_seen_at, event_count) "
                        "VALUES (gen_random_uuid(), :org, 'detection', 'high', 'triaged', 'Doubly-linked alert', "
                        "now(), now(), 1) RETURNING id"
                    ),
                    {"org": org_id},
                )
            ).scalar()
            for title in ("First incident", "Second incident"):
                incident_id = (
                    await conn.execute(
                        text(
                            "INSERT INTO incidents (id, organization_id, title, severity, status) "
                            "VALUES (gen_random_uuid(), :org, :title, 'high', 'new') RETURNING id"
                        ),
                        {"org": org_id, "title": title},
                    )
                ).scalar()
                await conn.execute(
                    text("INSERT INTO incident_alerts (incident_id, alert_id) VALUES (:i, :a)"),
                    {"i": incident_id, "a": alert_id},
                )

        try:
            with pytest.raises(DBAPIError):
                await asyncio.to_thread(command.upgrade, _alembic_config(), "head")
        finally:
            await engine.dispose()
    finally:
        await _drop_scratch_database()
