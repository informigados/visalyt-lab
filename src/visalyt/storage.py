import csv
import hashlib
import json
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QIODevice, QSaveFile

from .localization import translate
from . import __version__
from .domain import Asset, Measurement, distance_uncertainty, frame_calibrations, physical_measurement
from .motion_formula import FORMULA_REASONS, MotionCondition, MotionReference, condition_outcome, condition_threshold
from .motion_profiles import MotionProfile

SCHEMA_VERSION = 11


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class Store:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        # Rebuilding the source table must preserve its dependent evidence rows.
        with self.connection(foreign_keys=False) as db:
            db.execute("BEGIN IMMEDIATE")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version > SCHEMA_VERSION:
                raise ValueError(translate("storage", "This library requires a newer version of Visalyt Lab."))
            if version == 0:
                db.execute("""
                    CREATE TABLE project (
                        id TEXT PRIMARY KEY, name TEXT NOT NULL, updated_at TEXT NOT NULL,
                        archived INTEGER NOT NULL DEFAULT 0
                    )
                """)
                db.execute("""
                    CREATE TABLE asset (
                        id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES project(id) ON DELETE CASCADE,
                        path TEXT NOT NULL, sha256 TEXT NOT NULL, kind TEXT NOT NULL, width INTEGER NOT NULL,
                        height INTEGER NOT NULL, duration_us INTEGER, codec TEXT NOT NULL,
                        UNIQUE(project_id, path, sha256)
                    )
                """)
                db.execute("""
                    CREATE TABLE measurement (
                        id TEXT PRIMARY KEY, asset_id TEXT NOT NULL REFERENCES asset(id) ON DELETE CASCADE,
                        timestamp_us INTEGER, kind TEXT NOT NULL, points TEXT NOT NULL,
                        value REAL NOT NULL, unit TEXT NOT NULL, created_at TEXT NOT NULL, version TEXT NOT NULL
                    )
                """)
                db.execute("CREATE INDEX measurement_asset ON measurement(asset_id)")
            if version < 2:
                db.execute("ALTER TABLE measurement ADD COLUMN details TEXT NOT NULL DEFAULT '{}'")
                db.execute("""
                    CREATE TABLE analysis_run (
                        id TEXT PRIMARY KEY, asset_id TEXT NOT NULL REFERENCES asset(id) ON DELETE CASCADE,
                        method TEXT NOT NULL, params TEXT NOT NULL, result TEXT, outcome TEXT NOT NULL,
                        message TEXT, started_at TEXT NOT NULL, finished_at TEXT, version TEXT NOT NULL,
                        corrections TEXT NOT NULL DEFAULT '[]'
                    )
                """)
                db.execute("CREATE INDEX analysis_run_asset ON analysis_run(asset_id)")
            if version < 3:
                db.execute("ALTER TABLE asset ADD COLUMN average_fps REAL")
            if version < 4:
                db.execute("""
                    CREATE TABLE ai_run (
                        id TEXT PRIMARY KEY, asset_id TEXT NOT NULL REFERENCES asset(id) ON DELETE CASCADE,
                        mode TEXT NOT NULL, provider TEXT NOT NULL, requested_model TEXT NOT NULL,
                        manifest TEXT NOT NULL, result TEXT, outcome TEXT NOT NULL, error_code TEXT,
                        approved_at TEXT NOT NULL, finished_at TEXT, version TEXT NOT NULL
                    )
                """)
                db.execute("CREATE INDEX ai_run_asset ON ai_run(asset_id)")
            if version < 5:
                db.execute("""
                    CREATE TABLE IF NOT EXISTS report_draft (
                        asset_id TEXT PRIMARY KEY REFERENCES asset(id) ON DELETE CASCADE,
                        revision INTEGER NOT NULL, content TEXT NOT NULL, updated_at TEXT NOT NULL
                    )
                """)
                db.execute("""
                    CREATE TABLE IF NOT EXISTS report_evidence (
                        id TEXT PRIMARY KEY, asset_id TEXT NOT NULL REFERENCES asset(id) ON DELETE CASCADE,
                        timestamp_us INTEGER, created_at TEXT NOT NULL, width INTEGER NOT NULL,
                        height INTEGER NOT NULL, sha256 TEXT NOT NULL, image BLOB NOT NULL,
                        motion_run_id TEXT, annotations TEXT NOT NULL
                    )
                """)
                db.execute("""
                    CREATE TABLE IF NOT EXISTS export_event (
                        id TEXT PRIMARY KEY, asset_id TEXT NOT NULL REFERENCES asset(id) ON DELETE CASCADE,
                        format TEXT NOT NULL, destination TEXT NOT NULL, revision INTEGER, manifest TEXT NOT NULL,
                        outcome TEXT NOT NULL, started_at TEXT NOT NULL, finished_at TEXT,
                        sha256 TEXT, error_code TEXT, version TEXT NOT NULL
                    )
                """)
                db.execute("CREATE INDEX IF NOT EXISTS report_evidence_asset ON report_evidence(asset_id)")
                db.execute("CREATE INDEX IF NOT EXISTS export_event_asset ON export_event(asset_id)")
            if version < 6:
                db.execute("""
                    CREATE TABLE IF NOT EXISTS project_visit (
                        project_id TEXT PRIMARY KEY REFERENCES project(id) ON DELETE CASCADE,
                        opened_at TEXT NOT NULL
                    )
                """)
                db.execute("""
                    CREATE TABLE IF NOT EXISTS asset_probe (
                        asset_id TEXT PRIMARY KEY REFERENCES asset(id) ON DELETE CASCADE,
                        details TEXT NOT NULL,
                        verified_at TEXT NOT NULL
                    )
                """)
            if version < 7:
                db.execute("""
                    CREATE TABLE IF NOT EXISTS motion_profile (
                        id TEXT NOT NULL, revision INTEGER NOT NULL, name TEXT NOT NULL,
                        target TEXT NOT NULL, seed_kind TEXT NOT NULL, method TEXT NOT NULL,
                        interval_us INTEGER NOT NULL, PRIMARY KEY(id, revision)
                    )
                """)
            if version < 9:
                columns = {column["name"] for column in db.execute("PRAGMA table_info(motion_profile)")}
                if "formula" not in columns:
                    db.execute("ALTER TABLE motion_profile ADD COLUMN formula TEXT NOT NULL DEFAULT ''")
                if "reference" not in columns:
                    db.execute("ALTER TABLE motion_profile ADD COLUMN reference TEXT")
            if version < 10:
                columns = {column["name"] for column in db.execute("PRAGMA table_info(motion_profile)")}
                if "condition" not in columns:
                    db.execute("ALTER TABLE motion_profile ADD COLUMN condition TEXT")
            if version < 11:
                db.execute("""
                    CREATE TABLE asset_new (
                        id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES project(id) ON DELETE CASCADE,
                        path TEXT NOT NULL, sha256 TEXT NOT NULL, kind TEXT NOT NULL, width INTEGER NOT NULL,
                        height INTEGER NOT NULL, duration_us INTEGER, codec TEXT NOT NULL, average_fps REAL,
                        title TEXT, trashed_at TEXT, is_copy INTEGER NOT NULL DEFAULT 0 CHECK (is_copy IN (0, 1))
                    )
                """)
                db.execute("""
                    INSERT INTO asset_new (id, project_id, path, sha256, kind, width, height, duration_us, codec, average_fps)
                    SELECT id, project_id, path, sha256, kind, width, height, duration_us, codec, average_fps FROM asset
                """)
                db.execute("DROP TABLE asset")
                db.execute("ALTER TABLE asset_new RENAME TO asset")
                db.execute("CREATE UNIQUE INDEX asset_original ON asset(project_id, path, sha256) WHERE is_copy=0")
                db.execute("CREATE INDEX asset_library ON asset(project_id, trashed_at)")
                if db.execute("PRAGMA foreign_key_check").fetchone():
                    raise ValueError(translate("storage", "The project library contains invalid source references."))
            if version < SCHEMA_VERSION:
                db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    @contextmanager
    def connection(self, *, foreign_keys=True):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        try:
            if foreign_keys:
                db.execute("PRAGMA foreign_keys = ON")
            with db:
                yield db
        finally:
            db.close()

    def projects(self):
        with self.connection() as db:
            return db.execute("SELECT * FROM project ORDER BY archived, updated_at DESC, rowid DESC").fetchall()

    def recent_projects(self, limit=12):
        with self.connection() as db:
            return db.execute(
                """SELECT project.id, project.name, COALESCE(project_visit.opened_at, project.updated_at) AS recent_at,
                          (SELECT COUNT(*) FROM asset WHERE asset.project_id = project.id AND trashed_at IS NULL) AS sources
                   FROM project LEFT JOIN project_visit ON project.id = project_visit.project_id
                   WHERE project.archived = 0 ORDER BY recent_at DESC, project.rowid DESC LIMIT ?""",
                (limit,),
            ).fetchall()

    def note_project_opened(self, project_id: str):
        with self.connection() as db:
            db.execute("""INSERT INTO project_visit VALUES (?, ?)
                          ON CONFLICT(project_id) DO UPDATE SET opened_at=excluded.opened_at""",
                       (project_id, utc_now()))

    def create_project(self, name: str) -> str:
        project_id = str(uuid4())
        with self.connection() as db:
            db.execute("INSERT INTO project VALUES (?, ?, ?, 0)", (project_id, name, utc_now()))
        return project_id

    def update_project(self, project_id: str, name: str, archived: bool):
        with self.connection() as db:
            db.execute("UPDATE project SET name=?, archived=?, updated_at=? WHERE id=?",
                       (name, archived, utc_now(), project_id))

    def delete_project(self, project_id: str):
        with self.connection() as db:
            db.execute("DELETE FROM project WHERE id=?", (project_id,))

    def assets(self, project_id: str, *, trashed=False) -> list[Asset]:
        with self.connection() as db:
            return [self._asset(row) for row in db.execute(
                "SELECT * FROM asset WHERE project_id=? AND (trashed_at IS NOT NULL)=? ORDER BY rowid",
                (project_id, trashed))]

    def source_paths(self) -> list[Path]:
        with self.connection() as db:
            return [Path(row[0]) for row in db.execute("SELECT DISTINCT path FROM asset")]

    @staticmethod
    def _asset(row: sqlite3.Row) -> Asset:
        values = dict(row)
        values["path"] = Path(values["path"])
        values["is_copy"] = bool(values["is_copy"])
        return Asset(**values)

    def add_asset(self, asset: Asset, probe: dict | None = None) -> Asset:
        with self.connection() as db:
            db.execute(
                """INSERT INTO asset (id, project_id, path, sha256, kind, width, height, duration_us, codec, average_fps)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(project_id, path, sha256) WHERE is_copy=0
                   DO UPDATE SET average_fps=excluded.average_fps""",
                (asset.id, asset.project_id, str(asset.path), asset.sha256, asset.kind, asset.width,
                 asset.height, asset.duration_us, asset.codec, asset.average_fps),
            )
            db.execute("UPDATE project SET updated_at=? WHERE id=?", (utc_now(), asset.project_id))
            row = db.execute("SELECT * FROM asset WHERE project_id=? AND path=? AND sha256=? AND is_copy=0",
                             (asset.project_id, str(asset.path), asset.sha256)).fetchone()
            saved = self._asset(row)
            if saved.trashed_at:
                raise ValueError(translate("storage", "This source is in the project trash. Restore it from the Media Library."))
            self._record_probe(db, saved.id, probe)
            return saved

    def duplicate_asset(self, asset_id: str, title: str) -> Asset:
        duplicate_id = str(uuid4())
        with self.connection() as db:
            result = db.execute("""
                INSERT INTO asset (id, project_id, path, sha256, kind, width, height, duration_us, codec, average_fps,
                                   title, is_copy)
                SELECT ?, project_id, path, sha256, kind, width, height, duration_us, codec, average_fps, ?, 1
                FROM asset WHERE id=? AND trashed_at IS NULL
            """, (duplicate_id, title, asset_id))
            if result.rowcount != 1:
                raise ValueError(translate("storage", "The source is no longer available."))
            db.execute("INSERT INTO asset_probe SELECT ?, details, verified_at FROM asset_probe WHERE asset_id=?",
                       (duplicate_id, asset_id))
            return self._asset(db.execute("SELECT * FROM asset WHERE id=?", (duplicate_id,)).fetchone())

    def rename_asset(self, asset_id: str, title: str):
        with self.connection() as db:
            db.execute("UPDATE asset SET title=? WHERE id=? AND trashed_at IS NULL", (title or None, asset_id))

    def set_asset_trashed(self, asset_id: str, trashed: bool):
        with self.connection() as db:
            db.execute("UPDATE asset SET trashed_at=? WHERE id=? AND (trashed_at IS NULL)=?",
                       (utc_now() if trashed else None, asset_id, trashed))

    def delete_trashed_asset(self, asset_id: str):
        with self.connection() as db:
            db.execute("DELETE FROM asset WHERE id=? AND trashed_at IS NOT NULL", (asset_id,))

    def relink(self, asset: Asset, path: Path):
        with self.connection() as db:
            db.execute("UPDATE asset SET path=? WHERE id=?", (str(path), asset.id))

    def update_source_fps(self, asset_id: str, average_fps: float | None):
        with self.connection() as db:
            db.execute("UPDATE asset SET average_fps=? WHERE id=?", (average_fps, asset_id))

    def update_verified_source(self, existing: Asset, verified: Asset, probe: dict | None, relink: bool) -> Asset:
        if verified.sha256 != existing.sha256 or verified.project_id != existing.project_id:
            raise ValueError(translate("storage", "The verified file does not match the recorded source."))
        with self.connection() as db:
            path = verified.path if relink else existing.path
            result = db.execute("UPDATE asset SET path=?, average_fps=? WHERE id=? AND project_id=? AND sha256=?",
                                (str(path), verified.average_fps, existing.id, existing.project_id, existing.sha256))
            if result.rowcount != 1:
                raise ValueError(translate("storage", "The recorded source is no longer in this project."))
            self._record_probe(db, existing.id, probe)
            return self._asset(db.execute("SELECT * FROM asset WHERE id=?", (existing.id,)).fetchone())

    @staticmethod
    def _record_probe(db, asset_id: str, probe: dict | None):
        if probe is not None:
            db.execute(
                """INSERT INTO asset_probe VALUES (?, ?, ?)
                   ON CONFLICT(asset_id) DO UPDATE SET details=excluded.details, verified_at=excluded.verified_at""",
                (asset_id, json.dumps(probe, allow_nan=False), utc_now()),
            )

    def asset_probe(self, asset_id: str) -> dict | None:
        with self.connection() as db:
            row = db.execute("SELECT details, verified_at FROM asset_probe WHERE asset_id=?", (asset_id,)).fetchone()
            return json.loads(row["details"]) | {"verified_at": row["verified_at"]} if row else None

    def project_activity(self, project_id: str | None, category: str | None = None, offset=0, limit=60) -> list[dict]:
        if project_id is None:
            return []
        with self.connection() as db:
            rows = db.execute("""
                WITH activity AS (
                    SELECT id, asset_id, 'classic' AS category, method AS operation, outcome, started_at,
                           finished_at, message, version, params AS details, NULL AS destination,
                           NULL AS revision, NULL AS output_sha256, result
                    FROM analysis_run
                    UNION ALL
                    SELECT id, asset_id, 'ai', provider || ' / ' || requested_model, outcome, approved_at,
                           finished_at, error_code, version, manifest, NULL, NULL, NULL, NULL
                    FROM ai_run
                    UNION ALL
                    SELECT id, asset_id, 'export', upper(format), outcome, started_at,
                           finished_at, error_code, version, manifest, destination, revision, sha256, NULL
                    FROM export_event
                )
                SELECT activity.id, asset_id, category, operation, outcome, started_at, finished_at, message,
                       version, details, destination, revision, output_sha256, asset.path AS source,
                       asset.sha256 AS source_sha256, json_extract(result, '$.derived_metric') AS derived_metric,
                       json_extract(result, '$.trajectory') AS trajectory
                FROM activity JOIN asset ON activity.asset_id=asset.id
                WHERE asset.project_id=? AND (? IS NULL OR category=?)
                ORDER BY COALESCE(finished_at, started_at) DESC, activity.id DESC LIMIT ? OFFSET ?
            """, (project_id, category, category, limit, offset))
            return [dict(row) | {"details": json.loads(row["details"]), "source": Path(row["source"]).name,
                                 "derived_metric": json.loads(row["derived_metric"] or "null"),
                                 "trajectory": json.loads(row["trajectory"] or "null")}
                    for row in rows]

    def add_measurement(self, asset: Asset, timestamp_us: int | None, result: Measurement):
        with self.connection() as db:
            db.execute("INSERT INTO measurement VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                       (str(uuid4()), asset.id, timestamp_us, result.kind, json.dumps(result.points),
                        result.value, result.unit, utc_now(), __version__, json.dumps(result.details)))
            db.execute("UPDATE project SET updated_at=? WHERE id=?", (utc_now(), asset.project_id))

    def remove_measurement(self, asset: Asset, measurement_id: str):
        with self.connection() as db:
            db.execute("DELETE FROM measurement WHERE asset_id=? AND id=?", (asset.id, measurement_id))

    def measurements(self, asset: Asset) -> list[dict]:
        with self.connection() as db:
            rows = db.execute("SELECT * FROM measurement WHERE asset_id=? ORDER BY rowid", (asset.id,))
            return [dict(row) | {"points": json.loads(row["points"]), "details": json.loads(row["details"])}
                    for row in rows]

    def begin_run(self, asset: Asset, method: str, params: dict) -> str:
        run_id = str(uuid4())
        with self.connection() as db:
            db.execute(
                """INSERT INTO analysis_run (id, asset_id, method, params, outcome, started_at, version)
                   VALUES (?, ?, ?, ?, 'running', ?, ?)""",
                (run_id, asset.id, method, json.dumps(params, allow_nan=False), utc_now(), __version__),
            )
        return run_id

    def motion_profiles(self, seed_kind: str) -> list[MotionProfile]:
        with self.connection() as db:
            rows = db.execute("""
                SELECT profile.* FROM motion_profile AS profile
                JOIN (SELECT id, MAX(revision) AS revision FROM motion_profile GROUP BY id) AS latest
                  ON latest.id=profile.id AND latest.revision=profile.revision
                WHERE profile.seed_kind=? ORDER BY profile.name COLLATE NOCASE, profile.id
            """, (seed_kind,))
            profiles = []
            for row in rows:
                reference = MotionReference(**json.loads(row["reference"])) if row["reference"] else None
                condition = MotionCondition(**json.loads(row["condition"])) if row["condition"] else None
                profiles.append(MotionProfile(**(dict(row) | {"reference": reference, "condition": condition})))
            return profiles

    def save_motion_profile(self, name: str, target: str, seed_kind: str, method: str, interval_us: int,
                            previous: MotionProfile | None = None, *, formula: str = "",
                            reference: MotionReference | None = None,
                            condition: MotionCondition | None = None) -> MotionProfile:
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            if previous:
                row = db.execute("SELECT MAX(revision) FROM motion_profile WHERE id=?", (previous.id,)).fetchone()
                if row[0] != previous.revision:
                    raise ValueError(translate("storage", "This profile changed. Reopen the analysis dialog and try again."))
            profile = MotionProfile(previous.id if previous else str(uuid4()),
                                    previous.revision + 1 if previous else 1,
                                    name.strip(), target.strip(), seed_kind, method, interval_us, formula.strip(),
                                    reference, condition)
            values = profile.snapshot()
            for key in ("reference", "condition"):
                values[key] = json.dumps(values[key]) if values[key] is not None else None
            db.execute("""
                INSERT INTO motion_profile
                    (id, revision, name, target, seed_kind, method, interval_us, formula, reference, condition)
                VALUES (:id, :revision, :name, :target, :seed_kind, :method, :interval_us, :formula, :reference, :condition)
            """, values)
            return profile

    def finish_run(self, run_id: str, outcome: str, result: dict | None = None, message: str | None = None):
        payload = json.dumps(result, allow_nan=False) if result is not None else None
        with self.connection() as db:
            db.execute(
                """UPDATE analysis_run SET outcome=?, result=?, message=?, finished_at=?
                   WHERE id=? AND outcome='running'""",
                (outcome, payload, message, utc_now(), run_id),
            )

    def interrupt_runs(self):
        with self.connection() as db:
            db.execute("UPDATE analysis_run SET outcome='interrupted', finished_at=? WHERE outcome='running'",
                       (utc_now(),))
            db.execute("UPDATE ai_run SET outcome='interrupted', finished_at=? WHERE outcome='running'",
                       (utc_now(),))
            db.execute("UPDATE export_event SET outcome='interrupted', finished_at=? WHERE outcome='running'",
                       (utc_now(),))

    def report_draft(self, asset_id: str):
        with self.connection() as db:
            entry = db.execute("SELECT * FROM report_draft WHERE asset_id=?", (asset_id,)).fetchone()
            return (dict(entry) | {"content": json.loads(entry["content"])}) if entry else None

    def save_report_draft(self, asset_id: str, content: dict) -> int:
        payload = json.dumps(content, ensure_ascii=False, sort_keys=True, allow_nan=False)
        with self.connection() as db:
            row = db.execute(
                """INSERT INTO report_draft VALUES (?, 1, ?, ?) ON CONFLICT(asset_id) DO UPDATE SET
                   revision=revision + (content <> excluded.content), content=excluded.content,
                   updated_at=CASE WHEN content <> excluded.content THEN excluded.updated_at ELSE updated_at END
                   RETURNING revision""",
                (asset_id, payload, utc_now()),
            ).fetchone()
            return row["revision"]

    def save_report_evidence(self, asset_id: str, timestamp_us: int | None, image: bytes, width: int, height: int,
                             motion_run_id: str | None, annotations: list[str]) -> str:
        from .report_model import MAX_EVIDENCE, MAX_EVIDENCE_BYTES, MAX_EVIDENCE_EDGE

        if (not 0 < len(image) <= MAX_EVIDENCE_BYTES or not image.startswith(b"\xff\xd8\xff")
                or not 0 < min(width, height) <= max(width, height) <= MAX_EVIDENCE_EDGE):
            raise ValueError(translate("storage", "The annotated frame exceeds the evidence limits."))
        sha256 = hashlib.sha256(image).hexdigest()
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            duplicate = db.execute(
                """SELECT id FROM report_evidence WHERE asset_id=? AND timestamp_us IS ? AND sha256=?
                   AND motion_run_id IS ? AND annotations=?""",
                (asset_id, timestamp_us, sha256, motion_run_id, json.dumps(annotations)),
            ).fetchone()
            if duplicate:
                return duplicate["id"]
            count = db.execute("SELECT COUNT(*) FROM report_evidence WHERE asset_id=?", (asset_id,)).fetchone()[0]
            if count >= MAX_EVIDENCE:
                raise ValueError(translate("storage", "This source has reached the report evidence limit. Remove a frame first."))
            evidence_id = str(uuid4())
            db.execute("INSERT INTO report_evidence VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                       (evidence_id, asset_id, timestamp_us, utc_now(), width, height, sha256, image,
                        motion_run_id, json.dumps(annotations)))
            return evidence_id

    def report_evidence(self, asset_id: str, *, with_images=False) -> list[dict]:
        columns = "id, timestamp_us, created_at, width, height, sha256, motion_run_id, annotations"
        if with_images:
            columns += ", image"
        with self.connection() as db:
            rows = db.execute(f"SELECT {columns} FROM report_evidence WHERE asset_id=? ORDER BY rowid", (asset_id,))
            return [dict(row) | {"annotations": json.loads(row["annotations"])} for row in rows]

    def remove_report_evidence(self, asset_id: str, evidence_id: str):
        with self.connection() as db:
            db.execute("DELETE FROM report_evidence WHERE asset_id=? AND id=?", (asset_id, evidence_id))

    def begin_export(self, asset: Asset, kind: str, target: Path, manifest: dict, revision: int | None = None):
        identifier = str(uuid4())
        context = {"source_sha256": asset.sha256} | manifest
        with self.connection() as db:
            db.execute(
                """INSERT INTO export_event (id, asset_id, format, destination, revision, manifest,
                                             outcome, started_at, version)
                   VALUES (?, ?, ?, ?, ?, ?, 'running', ?, ?)""",
                (identifier, asset.id, kind, str(target), revision, json.dumps(context, allow_nan=False),
                 utc_now(), __version__),
            )
        return identifier

    def finish_export(self, identifier, outcome, sha256=None, error_code=None):
        with self.connection() as db:
            db.execute(
                """UPDATE export_event SET outcome=?, sha256=?, error_code=?, finished_at=?
                   WHERE id=? AND outcome='running'""",
                (outcome, sha256, error_code, utc_now(), identifier),
            )

    def project_exports(self, project_id: str | None) -> list[dict]:
        if project_id is None:
            return []
        with self.connection() as db:
            rows = db.execute(
                """SELECT export_event.*, asset.path AS source
                   FROM export_event JOIN asset ON asset.id=export_event.asset_id
                   WHERE asset.project_id=? ORDER BY export_event.rowid DESC""", (project_id,),
            )
            return [dict(row) | {"source": Path(row["source"]).name, "manifest": json.loads(row["manifest"])}
                    for row in rows]

    def begin_ai_run(self, request) -> str:
        run_id = str(uuid4())
        provider = request.config.provider_id
        model = request.config.model()
        manifest = json.dumps(request.manifest(), allow_nan=False)
        with self.connection() as db:
            db.execute(
                """INSERT INTO ai_run (id, asset_id, mode, provider, requested_model, manifest, outcome,
                                       approved_at, version)
                   VALUES (?, ?, ?, ?, ?, ?, 'running', ?, ?)""",
                (run_id, request.asset.id, request.config.mode.value, provider, model, manifest, utc_now(), __version__),
            )
        return run_id

    def finish_ai_run(self, run_id: str, outcome: str, result: dict | None = None, error_code: str | None = None):
        payload = json.dumps(result, allow_nan=False) if result is not None else None
        with self.connection() as db:
            db.execute(
                """UPDATE ai_run SET outcome=?, result=?, error_code=?, finished_at=?
                   WHERE id=? AND outcome='running'""",
                (outcome, payload, error_code, utc_now(), run_id),
            )

    def ai_runs(self, project_id: str | None) -> list[dict]:
        if project_id is None:
            return []
        with self.connection() as db:
            rows = db.execute(
                """SELECT ai_run.*, asset.path AS source_path FROM ai_run JOIN asset ON ai_run.asset_id=asset.id
                   WHERE asset.project_id=? ORDER BY ai_run.rowid DESC""", (project_id,),
            )
            records = []
            for row in rows:
                record = dict(row)
                record["source_name"] = Path(record.pop("source_path")).name
                record["manifest"] = json.loads(record["manifest"])
                record["result"] = json.loads(record["result"]) if record["result"] else None
                records.append(record)
            return records

    def remove_ai_run(self, project_id: str, run_id: str):
        with self.connection() as db:
            db.execute(
                """DELETE FROM ai_run WHERE id=? AND outcome<>'running'
                   AND asset_id IN (SELECT id FROM asset WHERE project_id=?)""", (run_id, project_id),
            )

    def runs(self, asset: Asset) -> list[dict]:
        with self.connection() as db:
            rows = db.execute("SELECT * FROM analysis_run WHERE asset_id=? ORDER BY rowid DESC", (asset.id,))
            return [dict(row) | {key: json.loads(row[key]) if row[key] is not None else None
                                for key in ("params", "result", "corrections")} for row in rows]

    def add_correction(self, asset: Asset, run_id: str, timestamp_us: int, point: tuple[float, float]):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            run = db.execute(
                """SELECT result, corrections FROM analysis_run
                   WHERE id=? AND asset_id=? AND outcome='completed' AND method='lucas_kanade'""",
                (run_id, asset.id),
            ).fetchone()
            if run is None or not any(sample["timestamp_us"] == timestamp_us
                                      for sample in json.loads(run["result"])["samples"]):
                raise ValueError(translate("storage", "Select a sampled frame from a completed point tracking run."))
            corrections = json.loads(run["corrections"])
            corrections.append({"id": str(uuid4()), "timestamp_us": timestamp_us,
                                "point": point, "created_at": utc_now()})
            db.execute("UPDATE analysis_run SET corrections=? WHERE id=?", (json.dumps(corrections), run_id))

    def backup(self, destination: Path, cancel=None):
        from .library_transfer import backup_library

        backup_library(self, destination, cancel)

    def restore(self, source: Path, cancel):
        from .library_transfer import restore_library

        return restore_library(self, source, cancel)


def export_results(path: Path, asset: Asset, rows: list[dict], kind: str, runs: list[dict] | None = None):
    if path.resolve() == asset.path.resolve() or (path.exists() and path.samefile(asset.path)):
        raise ValueError(translate("storage", "Select a destination other than the original media file."))
    write_atomic(path, results_bytes(asset, rows, kind, runs))


def results_bytes(asset: Asset, rows: list[dict], kind: str, runs: list[dict] | None = None) -> bytes:
    from io import StringIO

    method = "Manual 2D geometry in source image coordinates"
    calibrations = frame_calibrations(rows)
    physical = {row["id"]: physical_measurement(row, calibrations.get(row["timestamp_us"])) for row in rows}
    uncertainty = {
        row["id"]: distance_uncertainty(row, calibrations.get(row["timestamp_us"]))
        for row in rows if row["kind"] == "distance"
    }
    runs = runs or []
    if kind == "csv":
        stream = StringIO(newline="")
        fields = ["record_type", "id", "run_id", "sha256", "timestamp_us", "method", "kind", "status",
                  "value", "unit", "physical_value", "physical_unit", "calibration_id", "points",
                  "notes", "px_per_second", "created_at", "version", "uncertainty_status", "uncertainty_method",
                  "physical_lower_bound", "physical_upper_bound", "reference_length_tolerance", "point_radius_px"]
        writer = csv.DictWriter(stream, fields, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            calibrated = physical[row["id"]]
            bounds = uncertainty.get(row["id"], {})
            calibration_tolerances = row["details"].get("distance_tolerances", {}) if row["kind"] == "calibration" else {}
            if not isinstance(calibration_tolerances, dict):
                calibration_tolerances = {}
            note = row["details"].get("text", "")
            if note.lstrip().startswith(("=", "+", "-", "@")) or note.startswith(("\t", "\r", "\n")):
                note = "'" + note
            writer.writerow(row | {"record_type": "annotation", "sha256": asset.sha256,
                                   "method": row["details"].get("method", method),
                                   "points": json.dumps(row["points"]), "notes": note,
                                   "physical_value": calibrated["value"] if calibrated else None,
                                   "physical_unit": calibrated["unit"] if calibrated else None,
                                   "calibration_id": calibrated["calibration_id"] if calibrated else None,
                                   "uncertainty_status": bounds.get("status"),
                                   "uncertainty_method": bounds.get("method"),
                                   "physical_lower_bound": bounds.get("lower"),
                                   "physical_upper_bound": bounds.get("upper"),
                                   "reference_length_tolerance": bounds.get("reference_length_tolerance",
                                                                             calibration_tolerances.get("reference_length")),
                                   "point_radius_px": bounds.get("point_radius_px",
                                                                 calibration_tolerances.get("point_radius_px"))})
        for run in runs:
            common = {"run_id": run["id"], "sha256": asset.sha256, "method": run["method"],
                      "created_at": run["started_at"], "version": run["version"]}
            writer.writerow(common | {"record_type": "analysis_run", "status": run["outcome"]})
            result = run["result"] or {}
            if metric := result.get("derived_metric"):
                note = f"Formula v{metric['version']}: {metric['expression']}"
                if reference := run["params"].get("motion_reference"):
                    note += f" · Reference: {reference['label']} ({reference['value']} {reference['unit']})"
                if metric["status"] == "unavailable":
                    note += f" · {FORMULA_REASONS[metric['reason']]}"
                writer.writerow(common | {"record_type": "derived_motion_metric", "status": metric["status"],
                                          "value": metric["value"], "unit": metric["unit"], "notes": note})
                if condition := metric.get("condition"):
                    writer.writerow(common | {"record_type": "motion_threshold", "status": condition["status"],
                                              "value": metric["value"], "unit": condition["unit"],
                                              "notes": f"Threshold {condition_threshold(condition)} · {condition_outcome(condition)}"})
            if trajectory := result.get("trajectory"):
                for key, unit in (("tracked_path_px", "px"), ("net_displacement_px", "px"),
                                  ("mean_speed_px_s", "px/s"), ("peak_speed_px_s", "px/s"), ("coverage", "1")):
                    writer.writerow(common | {"record_type": "trajectory_summary", "kind": key,
                                              "status": "unavailable" if trajectory[key] is None else trajectory["status"],
                                              "value": trajectory[key], "unit": unit})
                if "peak_acceleration_px_s2" in trajectory:
                    peak = trajectory["peak_acceleration_px_s2"]
                    writer.writerow(common | {"record_type": "trajectory_summary", "kind": "peak_acceleration_px_s2",
                                              "status": "unavailable" if peak is None else trajectory["status"],
                                              "value": peak, "unit": "px/s^2"})
                for kind, event in trajectory.get("peak_events", {}).items():
                    value, unit = ((trajectory["peak_speed_px_s"], "px/s") if kind == "speed"
                                   else (trajectory["peak_acceleration_px_s2"], "px/s^2"))
                    notes = "Frame timestamps (us): " + ", ".join(map(str, event["window_us"]))
                    writer.writerow(common | {"record_type": "trajectory_peak", "kind": kind,
                                              "timestamp_us": event["timestamp_us"], "value": value,
                                              "unit": unit, "status": "estimated", "notes": notes})
            for sample in result.get("samples", []):
                writer.writerow(common | {"record_type": "motion_sample", "timestamp_us": sample["timestamp_us"],
                                          "status": sample["status"], "value": sample["value"], "unit": "px/frame",
                                          "px_per_second": sample["px_per_second"],
                                          "points": json.dumps(sample.get("point"))})
                if "tracked_path_px" in sample:
                    writer.writerow(common | {"record_type": "trajectory_sample", "timestamp_us": sample["timestamp_us"],
                                              "status": sample["status"], "value": sample["tracked_path_px"],
                                              "unit": "px", "points": json.dumps(sample.get("point"))})
                if sample.get("acceleration_px_s2") is not None:
                    ax, ay = sample["acceleration_xy_px_s2"]
                    notes = "Frame timestamps (us): " + ", ".join(map(str, sample["acceleration_window_us"]))
                    for kind, value in (("magnitude", sample["acceleration_px_s2"]), ("x", ax), ("y", ay)):
                        writer.writerow(common | {"record_type": "trajectory_acceleration",
                                                  "timestamp_us": sample["timestamp_us"], "kind": kind,
                                                  "status": "estimated", "value": value, "unit": "px/s^2",
                                                  "notes": notes})
            for correction in run["corrections"]:
                writer.writerow(common | correction | {"record_type": "track_correction", "method": "manual",
                                                        "points": json.dumps(correction["point"])})
        payload = stream.getvalue().encode("utf-8-sig")
    else:
        payload = json.dumps({
            "schema_version": 2, "source": {"file": asset.path.name, "sha256": asset.sha256,
                                            "width": asset.width, "height": asset.height, "codec": asset.codec,
                                            "duration_us": asset.duration_us, "average_fps": asset.average_fps},
            "method": method,
            "limitations": ("Physical scale assumes a shared plane on the calibrated frame. "
                            "Distance tolerance ranges propagate the recorded maximum errors and exclude perspective error. "
                            "Motion is apparent 2D displacement and can include camera movement."),
            "measurements": rows,
            "physical_measurements": {key: value for key, value in physical.items() if value is not None},
            "distance_uncertainty": uncertainty,
            "analysis_runs": runs,
        }, indent=2, ensure_ascii=False).encode("utf-8")
    return payload


def write_atomic(path: Path, payload: bytes):
    output = QSaveFile(str(path))
    if not output.open(QIODevice.OpenModeFlag.WriteOnly):
        raise OSError(output.errorString())
    if output.write(payload) != len(payload):
        output.cancelWriting()
        raise OSError(output.errorString())
    if not output.commit():
        raise OSError(output.errorString())


def save_png(path: Path, image):
    output = QSaveFile(str(path))
    if not output.open(QIODevice.OpenModeFlag.WriteOnly):
        raise OSError(output.errorString())
    if not image.save(output, "PNG"):
        output.cancelWriting()
        raise OSError(translate("storage", "The annotated frame could not be written as a PNG."))
    if not output.commit():
        raise OSError(output.errorString())
