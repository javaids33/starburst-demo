"""Migration runner and the Trino-facing role.

Ledger: core_schema_migrations(feature_id, filename, checksum, applied_at, PK(feature_id, filename)).
Core files `core/migrations/NNN_*.sql` run first (feature_id 'core'), then each feature's migrations_dir
in loader topo order. One transaction per file under pg_advisory_xact_lock(hashtext('console_migrations')).

Rules for migration files: plain DDL/DML, no explicit BEGIN/COMMIT, no CREATE INDEX CONCURRENTLY,
unqualified names land in schema `console`; Trino-facing views are qualified `console_public.<view>`.
An applied file must never be edited (checksum mismatch -> feature failed; for core, startup aborts).

When the Db uses a schema other than 'console' (tests, scratch runs), `console.` / `console_public` references
in migration text are rewritten to the Db's schemas; checksums are always computed on the original text.
"""

from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from psycopg import sql as psql

if TYPE_CHECKING:
    from .db import Db
    from .settings import Settings

log = logging.getLogger("console.migrations")

CORE_DIR = Path(__file__).resolve().parent / "migrations"
CORE_FEATURE_ID = "core"
LOCK_SQL = "SELECT pg_advisory_xact_lock(hashtext('console_migrations'))"
_FILE_RE = re.compile(r"^\d{3}_[A-Za-z0-9_\-]+\.sql$")


class MigrationError(Exception):
    """A migration could not be applied."""


class ChecksumMismatch(MigrationError):
    """An already-applied migration file was edited."""


@dataclass
class MigrationResult:
    feature_id: str
    applied: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)


def checksum(text: str) -> str:
    """sha256 of the file text with line endings normalised to LF (Windows checkouts stay stable)."""
    norm = text.replace("\r\n", "\n").replace("\r", "\n")
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()


def list_files(directory: str | Path | None) -> list[Path]:
    if directory is None:
        return []
    d = Path(directory)
    if not d.is_dir():
        return []
    files = []
    for p in sorted(d.iterdir(), key=lambda p: p.name):
        if p.suffix != ".sql":
            continue
        if not _FILE_RE.match(p.name):
            log.warning("ignoring migration %s: name must look like NNN_name.sql", p)
            continue
        files.append(p)
    return files


_PUBLIC_RE = re.compile(r"(?<![\w$\-])console_public(?![\w$\-])")
_QUAL_RE = re.compile(r"(?<![\w$\-\.])console(?=\s*\.)")
_SCHEMA_KW_RE = re.compile(r"(?i)(\bSCHEMA\s+(?:IF\s+(?:NOT\s+)?EXISTS\s+)?)console(?![\w$\-])")


def rewrite_schemas(text: str, schema: str, public_schema: str) -> str:
    """Point `console.` / `console_public` references at other schemas (tests, scratch runs)."""
    if schema == "console" and public_schema == "console_public":
        return text
    text = _PUBLIC_RE.sub(public_schema, text)
    text = _QUAL_RE.sub(schema, text)
    text = _SCHEMA_KW_RE.sub(lambda m: m.group(1) + schema, text)
    return text


async def ensure_ledger(db: Db) -> None:
    await db.execute(psql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(psql.Identifier(db.schema)).as_string())
    await db.execute(psql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(psql.Identifier(db.public_schema)).as_string())
    await db.execute(
        psql.SQL(
            "CREATE TABLE IF NOT EXISTS {}.core_schema_migrations ("
            " feature_id text NOT NULL, filename text NOT NULL, checksum text NOT NULL,"
            " applied_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (feature_id, filename))"
        )
        .format(psql.Identifier(db.schema))
        .as_string()
    )


async def apply_dir(db: Db, feature_id: str, directory: str | Path | None) -> MigrationResult:
    """Apply every pending NNN_*.sql in `directory` for `feature_id`, in filename order.

    Raises ChecksumMismatch if an applied file changed (nothing further is applied), MigrationError on SQL errors.
    """
    result = MigrationResult(feature_id)
    files = list_files(directory)
    if not files:
        return result
    await ensure_ledger(db)
    applied = {
        r["filename"]: r["checksum"]
        for r in await db.fetch(
            "SELECT filename, checksum FROM core_schema_migrations WHERE feature_id = %s", feature_id
        )
    }
    texts: list[tuple[Path, str, str]] = []
    for path in files:
        text = path.read_text(encoding="utf-8")
        texts.append((path, text, checksum(text)))
    for path, _text, digest in texts:
        if path.name in applied and applied[path.name] != digest:
            raise ChecksumMismatch(
                f"{feature_id}/{path.name} was edited after it was applied "
                f"(checksum {applied[path.name][:12]} != {digest[:12]}); add a new migration instead"
            )
    for path, text, digest in texts:
        if path.name in applied:
            result.skipped.append(path.name)
            continue
        try:
            async with db.transaction() as tx:
                await tx.execute(LOCK_SQL)
                row = await tx.fetchrow(
                    "SELECT checksum FROM core_schema_migrations WHERE feature_id = %s AND filename = %s",
                    feature_id,
                    path.name,
                )
                if row is not None:  # applied concurrently while we waited for the lock
                    if row["checksum"] != digest:
                        raise ChecksumMismatch(f"{feature_id}/{path.name} checksum mismatch")
                    result.skipped.append(path.name)
                    continue
                body = rewrite_schemas(text, db.schema, db.public_schema)
                await tx.execute(body)
                # Migrations may change search_path; restore it for the ledger insert and the pooled connection.
                await tx.execute(f'SET LOCAL search_path = "{db.schema}", public')
                await tx.execute(
                    "INSERT INTO core_schema_migrations (feature_id, filename, checksum) VALUES (%s, %s, %s)",
                    feature_id,
                    path.name,
                    digest,
                )
        except ChecksumMismatch:
            raise
        except Exception as e:
            raise MigrationError(f"{feature_id}/{path.name}: {e}") from e
        log.info("applied migration %s/%s", feature_id, path.name)
        result.applied.append(path.name)
    return result


async def run_core(db: Db, directory: str | Path = CORE_DIR) -> MigrationResult:
    """Core migrations (000 api_core, 010+ api_events). Any failure must abort startup."""
    await ensure_ledger(db)
    return await apply_dir(db, CORE_FEATURE_ID, directory)


async def ensure_trino_reader(
    db: Db,
    settings: Settings,
    *,
    role: str | None = None,
    password: str | None = None,
) -> None:
    """Create/update the LOGIN role Trino's `postgres` catalog uses; it may read only the public schema.

    Grants USAGE on <public schema> and default SELECT on its future tables/views. Nothing in the
    feature schema is granted.
    """
    role = role or settings.trino_reader_role
    password = settings.trino_reader_password if password is None else password
    ident = psql.Identifier(role)
    pub = psql.Identifier(db.public_schema)
    async with db.transaction() as tx:
        await tx.execute(LOCK_SQL)
        exists = await tx.fetchval("SELECT 1 FROM pg_roles WHERE rolname = %s", role)
        verb = "ALTER" if exists else "CREATE"
        await tx.execute(
            psql.SQL(verb + " ROLE {} LOGIN PASSWORD {}").format(ident, psql.Literal(password)).as_string(tx.conn)
        )
        await tx.execute(psql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(pub).as_string(tx.conn))
        await tx.execute(
            psql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(psql.Identifier(db.schema)).as_string(tx.conn)
        )
        await tx.execute(psql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(pub, ident).as_string(tx.conn))
        await tx.execute(
            psql.SQL("GRANT SELECT ON ALL TABLES IN SCHEMA {} TO {}").format(pub, ident).as_string(tx.conn)
        )
        await tx.execute(
            psql.SQL("ALTER DEFAULT PRIVILEGES IN SCHEMA {} GRANT SELECT ON TABLES TO {}")
            .format(pub, ident)
            .as_string(tx.conn)
        )
        # Belt and braces: the feature schema is never readable by the reader role.
        await tx.execute(
            psql.SQL("REVOKE ALL ON SCHEMA {} FROM {}").format(psql.Identifier(db.schema), ident).as_string(tx.conn)
        )
    log.info("trino reader role %s ready (USAGE on %s only)", role, db.public_schema)
