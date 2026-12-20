import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path
from threading import Event
from uuid import uuid4

from .localization import translate
from .media import Cancelled, local_source

SQLITE_HEADER = b"SQLite format 3\x00"
CORE_TABLES = {"project", "asset", "measurement"}
KNOWN_TABLES = CORE_TABLES | {"analysis_run", "ai_run", "report_draft", "report_evidence", "export_event",
                             "project_visit", "asset_probe", "motion_profile"}
KNOWN_INDEXES = {"measurement_asset", "analysis_run_asset", "ai_run_asset",
                 "report_evidence_asset", "export_event_asset", "asset_original", "asset_library"}


def check_cancel(cancel: Event | None):
    if cancel is not None and cancel.is_set():
        raise Cancelled


def copy_database(source: sqlite3.Connection, destination: Path, cancel: Event | None = None):
    def advance(_status, _remaining, _total):
        check_cancel(cancel)

    check_cancel(cancel)
    with closing(sqlite3.connect(destination)) as target:
        source.backup(target, pages=128, progress=advance)
        target.execute("PRAGMA journal_mode = DELETE")
    check_cancel(cancel)


def validate_catalog(connection: sqlite3.Connection):
    connection.execute("PRAGMA trusted_schema = OFF")
    connection.execute("PRAGMA query_only = ON")
    tables = set()
    for kind, name, sql in connection.execute("SELECT type, name, sql FROM sqlite_schema"):
        if kind == "table" and name in KNOWN_TABLES and sql and sql.upper().startswith("CREATE TABLE "):
            tables.add(name)
        elif kind == "index" and (name in KNOWN_INDEXES or (sql is None and name.startswith("sqlite_autoindex_"))):
            continue
        else:
            raise ValueError(translate("library_transfer", "This file contains unsupported database objects."))
    if not CORE_TABLES.issubset(tables):
        raise ValueError(translate("library_transfer", "Choose a backup from a Visalyt Lab library."))


def validate_integrity(connection: sqlite3.Connection, cancel: Event):
    connection.set_progress_handler(cancel.is_set, 1000)
    try:
        outcome = connection.execute("PRAGMA quick_check(1)").fetchone()
        if not outcome or outcome[0] != "ok" or connection.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError(translate("library_transfer", "The backup failed its database integrity check."))
    except sqlite3.OperationalError:
        check_cancel(cancel)
        raise
    finally:
        connection.set_progress_handler(None, 0)


def schema_signature(connection):
    return {table: (
        tuple(tuple(record) for record in connection.execute(f"PRAGMA table_xinfo({table})")),
        tuple(tuple(record) for record in connection.execute(f"PRAGMA foreign_key_list({table})")),
    ) for table in KNOWN_TABLES}


def backup_library(store, destination: Path, cancel: Event | None = None):
    destination = destination.resolve()
    current = store.path.resolve()
    if destination == current or (destination.exists() and current.samefile(destination)):
        raise ValueError(translate("library_transfer", "Choose a different file for the backup."))
    with tempfile.TemporaryDirectory(prefix=".visalyt-backup-", dir=destination.parent) as folder:
        staging = Path(folder) / "backup.sqlite3"
        with store.connection() as source:
            copy_database(source, staging, cancel)
        check_cancel(cancel)
        staging.replace(destination)


def restore_library(store, source: Path, cancel: Event) -> Path:
    from .storage import SCHEMA_VERSION, Store

    current = store.path.resolve()
    source = local_source(source)
    if source == current or source.samefile(current):
        raise ValueError(translate("library_transfer", "Select a backup file instead of the open library."))
    if not source.is_file():
        raise ValueError(translate("library_transfer", "Select a SQLite backup file."))
    with source.open("rb") as content:
        if content.read(len(SQLITE_HEADER)) != SQLITE_HEADER:
            raise ValueError(translate("library_transfer", "The selected file is not a SQLite backup."))
    with tempfile.TemporaryDirectory(prefix=".visalyt-restore-", dir=current.parent) as folder:
        staging = Path(folder) / "restored.sqlite3"
        with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as input_db:
            version = input_db.execute("PRAGMA user_version").fetchone()[0]
            if not 1 <= version <= SCHEMA_VERSION:
                raise ValueError(translate("library_transfer", "This backup version is incompatible with Visalyt Lab."))
            validate_catalog(input_db)
            validate_integrity(input_db, cancel)
            copy_database(input_db, staging, cancel)
        migrated = Store(staging)
        reference = Store(Path(folder) / "reference.sqlite3")
        with migrated.connection() as restored, reference.connection() as fresh:
            validate_catalog(restored)
            if schema_signature(restored) != schema_signature(fresh):
                raise ValueError(translate("library_transfer", "This backup has an incompatible Visalyt Lab schema."))
            validate_integrity(restored, cancel)
        if any(current.with_name(current.name + suffix).exists() for suffix in ("-wal", "-shm", "-journal")):
            raise ValueError(translate("library_transfer", "Close any external database tools before restoring this library."))
        safety_dir = current.parent / "recovery"
        safety_dir.mkdir(exist_ok=True)
        safety = safety_dir / f"before-restore-{uuid4().hex[:12]}.sqlite3"
        backup_library(store, safety, cancel)
        check_cancel(cancel)
        staging.replace(current)
    return safety
