"""
Fixtures for tests that need a real Postgres.

Unique indexes, ON CONFLICT, migrations and jsonb sizes cannot be tested on
SQLite or a mocked session. `pg` gives a test its own freshly migrated database,
`pg_unmigrated` an empty one.

Where the server comes from:
  TEST_DATABASE_URL, if set; otherwise DATABASE_URL, but only when APP_ENV=test
  (which is what CI sets).
The host must be this machine. Any other host is refused, so these tests can
never touch production. They create databases named rs_test_* on that server and
drop them afterwards; the database named in the URL is not modified. With no
usable server the tests are skipped and say why.
"""

import os
import subprocess
import sys
import uuid
from pathlib import Path

import psycopg2
import pytest
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

BACKEND_DIR = Path(__file__).resolve().parent.parent
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


class PgDatabase:
    """One throwaway database: raw SQL, Alembic, and async sessions."""

    def __init__(self, url):
        self.url = url

    @property
    def dsn(self) -> str:
        return self.url.render_as_string(hide_password=False)

    def sql(self, query, params=None):
        """Run SQL in its own transaction; return the rows, if it has any."""
        conn = psycopg2.connect(self.dsn)
        try:
            with conn, conn.cursor() as cur:
                cur.execute(query, params)
                return cur.fetchall() if cur.description else None
        finally:
            conn.close()

    def scalar(self, query, params=None):
        return self.sql(query, params)[0][0]

    def alembic(self, *args) -> subprocess.CompletedProcess:
        """Run Alembic as a deploy does: its own process, DATABASE_URL from env."""
        return subprocess.run(
            [sys.executable, "-m", "alembic", *args],
            cwd=BACKEND_DIR,
            env={**os.environ, "DATABASE_URL": self.dsn},
            capture_output=True,
            text=True,
            timeout=120,
        )

    def sessionmaker(self):
        engine = create_async_engine(
            self.url.set(drivername="postgresql+asyncpg"), poolclass=NullPool
        )
        return async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


class PgServer:
    def __init__(self, admin_url):
        self._admin_url = admin_url
        self._names = []

    def _admin(self, statement):
        conn = psycopg2.connect(
            self._admin_url.render_as_string(hide_password=False), connect_timeout=5
        )
        try:
            conn.autocommit = True
            with conn.cursor() as cur:
                cur.execute(statement)
        finally:
            conn.close()

    def create(self, template="template0") -> PgDatabase:
        # template0, not the default: a Timescale image adds its extension to the
        # default, and production has no such extension.
        name = f"rs_test_{uuid.uuid4().hex[:12]}"
        self._admin(f"CREATE DATABASE {name} TEMPLATE {template}")
        self._names.append(name)
        return PgDatabase(self._admin_url.set(database=name))

    def drop(self, database: PgDatabase):
        name = database.url.database
        self._admin(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")
        self._names.remove(name)

    def drop_all(self):
        for name in list(self._names):
            self._admin(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")


@pytest.fixture(scope="session")
def pg_server():
    raw = os.environ.get("TEST_DATABASE_URL")
    if not raw and os.environ.get("APP_ENV") == "test":
        raw = os.environ.get("DATABASE_URL")
    if not raw:
        pytest.skip("needs a local Postgres: set TEST_DATABASE_URL")
    url = make_url(raw).set(drivername="postgresql")
    if url.host not in _LOCAL_HOSTS:
        pytest.skip("refusing to run database tests against a host that is not local")
    server = PgServer(url)
    try:
        server._admin("SELECT 1")
    except psycopg2.OperationalError:
        pytest.skip("needs a local Postgres: nothing is answering at the configured URL")
    yield server
    server.drop_all()


@pytest.fixture(scope="session")
def _migrated_template(pg_server):
    database = pg_server.create()
    result = database.alembic("upgrade", "head")
    assert result.returncode == 0, result.stderr
    # A database cannot be copied while anything is connected to it, and on a
    # Timescale server a background worker connects to every database it finds.
    name = database.url.database
    pg_server._admin(f"ALTER DATABASE {name} ALLOW_CONNECTIONS false")
    pg_server._admin(
        f"SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '{name}'"
    )
    return database


@pytest.fixture
def pg_unmigrated(pg_server):
    database = pg_server.create()
    yield database
    pg_server.drop(database)


@pytest.fixture
def pg(pg_server, _migrated_template):
    database = pg_server.create(template=_migrated_template.url.database)
    yield database
    pg_server.drop(database)
