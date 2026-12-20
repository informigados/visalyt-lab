import hashlib
import sqlite3
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QBuffer, QIODevice, QTimer
from PySide6.QtWidgets import QFileDialog, QMessageBox

from .localization import translate
from .media import Cancelled
from .report_model import (Draft, MAX_EVIDENCE, MAX_EVIDENCE_BYTES, MAX_EVIDENCE_EDGE,
                           build_report, select_completed)
from .report_render import render_report
from .report_ui import ReportsPage
from .storage import save_png, utc_now, write_atomic
from .viewport import annotated_frame

if TYPE_CHECKING:
    from .app import Window


def encode_evidence(snapshot):
    for edge in (MAX_EVIDENCE_EDGE, 1200):
        frame = annotated_frame(*snapshot, max_edge=edge)
        for quality in (88, 73, 55):
            buffer = QBuffer()
            buffer.open(QIODevice.OpenModeFlag.WriteOnly)
            if not frame.save(buffer, "JPEG", quality):
                raise ValueError("The annotated frame could not be encoded.")
            image = bytes(buffer.data())
            if len(image) <= MAX_EVIDENCE_BYTES:
                return image, frame.width(), frame.height()
    raise ValueError("The annotated frame is too large to attach to the draft.")


class ReportWorkflow:
    def __init__(self, window: "Window"):
        self.window = window
        self.store = window.store
        self.page = ReportsPage()
        self.assets = {}
        self.asset = None
        self.project_id = None
        self.measurements = []
        self.evidence = []
        self.runs = []
        self.ai_runs = []
        self.revision = 0
        self.dirty = False
        self.autosave = QTimer(window)
        self.autosave.setSingleShot(True)
        self.autosave.timeout.connect(lambda: self.save(quiet=True))
        self.page.source_changed.connect(self.select)
        self.page.edited.connect(self.edited)
        self.page.save_requested.connect(self.save)
        self.page.capture_requested.connect(self.capture)
        self.page.remove_requested.connect(self.remove_evidence)
        self.page.export_requested.connect(self.export_report)

    def sync(self, ready):
        workspace = self.window.asset
        same_source = workspace is not None and self.asset is not None and workspace.id == self.asset.id
        self.page.set_busy(ready, self.asset is not None, same_source and self.window.preview is not None
                           and not self.window.playing)

    def set_sources(self, project_id, assets):
        sources = {asset.id: asset for asset in assets}
        if project_id == self.project_id and sources == self.assets:
            return
        self.project_id = project_id
        self.assets = sources
        workspace = self.window.asset
        preferred = self.asset.id if self.asset and self.asset.id in self.assets else (workspace.id if workspace else None)
        selected = self.page.set_sources(assets, preferred)
        self.select(selected, force=True)
        self.refresh_audit()

    def enter(self):
        if self.flush():
            self.load()
        self.refresh_audit()

    def flush(self):
        if self.dirty:
            return self.save(quiet=True)
        return True

    def select(self, asset_id, force=False):
        asset = self.assets.get(asset_id)
        if asset != self.asset or force:
            if self.asset and self.asset.id in self.assets and self.dirty and not self.flush():
                self.page.set_sources(list(self.assets.values()), self.asset.id)
                return
            self.autosave.stop()
            self.dirty = False
            self.asset = asset
            self.load()

    def load(self):
        if self.asset is None:
            self.page.version.setText(translate("ReportsPage", "No source selected"))
            self.page.preview.setPlainText(translate("ReportsPage", "Select a source to compose a report."))
            self.page.set_editor(Draft(""), [], [], [])
            self.sync(self.window.task is None)
            return
        key = self.asset.id
        record = self.store.report_draft(key)
        self.revision = record["revision"] if record else 0
        self.measurements = self.store.measurements(self.asset)
        self.evidence = self.store.report_evidence(key)
        self.runs = self.store.runs(self.asset)
        self.ai_runs = [row for row in self.store.ai_runs(self.asset.project_id) if row["asset_id"] == key]
        draft = Draft.from_content(record["content"] if record else None, self.asset.path.stem + " analysis")
        self.page.set_editor(draft, self.runs, self.ai_runs, self.evidence)
        self.update_revision()
        self.refresh_preview()
        self.sync(self.window.task is None)

    def edited(self):
        if self.asset:
            self.dirty = True
            self.page.version.setText(translate("ReportsPage", "Saving draft…"))
            self.autosave.start(400)

    def update_revision(self):
        self.page.version.setText(translate("ReportsPage", "Draft revision {}").format(self.revision)
                                  if self.revision else translate("ReportsPage", "New draft"))

    def save(self, quiet=False):
        if not self.asset:
            return True
        self.autosave.stop()
        try:
            self.revision = self.store.save_report_draft(self.asset.id, self.page.draft().content())
        except (OSError, ValueError, sqlite3.Error) as error:
            self.page.version.setText(translate("ReportsPage", "Draft could not be saved"))
            if not quiet:
                self.window.error(error)
            return False
        self.dirty = False
        self.update_revision()
        self.refresh_preview()
        if not quiet:
            self.window.message(translate("ReportsPage", "Report draft saved"))
        return True

    def document(self, draft=None, generated_at=None, with_images=False, preview=False):
        asset = self.asset
        project = self.window.projects[asset.project_id]["name"]
        measurements = self.measurements
        evidence = self.evidence
        if with_images:
            measurements = self.store.measurements(asset)
            evidence = self.store.report_evidence(asset.id, with_images=True)
        return build_report(asset, project, draft or self.page.draft(), self.revision, generated_at or utc_now(),
                            measurements[:50] if preview else measurements, evidence, self.runs, self.ai_runs)

    def refresh_preview(self):
        try:
            preview = self.document(preview=True).preview()
            if len(self.measurements) > 50 and "measurements" in self.page.draft().sections:
                preview += "\n\n" + translate("ReportsPage", "The export uses the full measurement table.")
            self.page.preview.setPlainText(preview)
        except ValueError as error:
            self.page.preview.setPlainText(str(error))

    def capture_workspace(self):
        workspace = self.window.asset
        if not workspace or self.window.task is not None or self.window.preview is None:
            return
        if workspace.id not in self.assets:
            return
        if workspace != self.asset:
            selected = self.page.set_sources(list(self.assets.values()), workspace.id)
            self.select(selected)
        self.capture()

    def capture(self):
        asset, preview = self.window.asset, self.window.preview
        if not self.asset or asset is None or self.asset.id != asset.id or not preview or self.window.task is not None:
            return
        if len(self.evidence) >= MAX_EVIDENCE:
            self.window.message(translate("ReportsPage", "Remove an evidence frame before adding another."))
            return
        self.window.pause()
        canvas = self.window.canvas
        snapshot = (preview.image, canvas.overlays, canvas.motion_sample, canvas.trajectory,
                    canvas.correction, canvas.motion_region)
        annotation_ids = [item["id"] for item in canvas.overlays]
        motion = self.window.motion.current_run()
        motion_id = motion["id"] if motion and (canvas.motion_sample or canvas.correction) else None

        def saved(result):
            image, width, height = result
            new_id = self.store.save_report_evidence(asset.id, preview.timestamp_us, image, width, height,
                                                     motion_id, annotation_ids)
            draft = self.page.draft()
            draft = replace(draft, evidence_ids=tuple(dict.fromkeys((*draft.evidence_ids, new_id))),
                            sections=tuple(dict.fromkeys((*draft.sections, "evidence"))))
            self.evidence = self.store.report_evidence(asset.id)
            self.page.set_editor(draft, self.runs, self.ai_runs, self.evidence)
            self.save(quiet=True)
            self.window.message(translate("ReportsPage", "Annotated frame saved to report evidence"))

        self.window.run_task(lambda *_: encode_evidence(snapshot), saved)

    def remove_evidence(self, evidence_id):
        if not self.asset or self.window.task is not None:
            return
        replied = QMessageBox.question(self.window, translate("ReportsPage", "Remove report evidence"),
                                      translate("ReportsPage", "Permanently remove this captured evidence frame?"),
                                      defaultButton=QMessageBox.StandardButton.No)
        if replied != QMessageBox.StandardButton.Yes:
            return
        try:
            self.store.remove_report_evidence(self.asset.id, evidence_id)
            draft = self.page.draft()
            draft = replace(draft, evidence_ids=tuple(key for key in draft.evidence_ids if key != evidence_id))
            self.evidence = self.store.report_evidence(self.asset.id)
            self.page.set_editor(draft, self.runs, self.ai_runs, self.evidence)
            self.save(quiet=True)
        except (OSError, sqlite3.Error, ValueError) as error:
            self.window.error(error)

    def export_report(self, kind):
        if not self.asset or self.window.task is not None:
            return
        draft = self.page.draft()
        try:
            draft = draft.finalized()
            included = draft.sections
            if not (("measurements" in included and self.measurements)
                    or ("evidence" in included and set(draft.evidence_ids).intersection(row["id"] for row in self.evidence))
                    or ("motion" in included and select_completed(self.runs, draft.motion_id))
                    or ("ai" in included and select_completed(self.ai_runs, draft.ai_id))):
                raise ValueError(translate("ReportsPage", "Select at least one section with recorded results or evidence."))
            name = ("visual-analysis-report." + kind)
            filter_text = "PDF (*.pdf)" if kind == "pdf" else "Word (*.docx)"
            filename, _ = QFileDialog.getSaveFileName(self.window, translate("ReportsPage", "Export report"), name, filter_text)
            if not filename:
                return
            target = self.window.check_destination(Path(filename))
            if target.suffix.casefold() != f".{kind}":
                raise ValueError(translate("ReportsPage", "The filename extension must match the selected format."))
            if not self.save():
                return
            report = self.document(draft=draft, with_images=True)
            self.publish(self.asset, target, kind, report.manifest, lambda cancel: render_report(report, kind, cancel),
                         revision=report.revision)
        except (OSError, ValueError, sqlite3.Error) as error:
            self.window.error(error)

    def refresh_audit(self, selected=None):
        self.page.set_events(self.store.project_exports(self.project_id), selected)

    def publish(self, asset, target, kind, manifest, produce, revision=None):
        if self.window.task is not None:
            return
        identifier = self.store.begin_export(asset, kind, target, manifest, revision)
        self.refresh_audit(identifier)

        def write(cancel, _):
            payload = produce(cancel)
            if cancel.is_set():
                raise Cancelled
            if kind == "png":
                save_png(target, payload)
                with target.open("rb") as output:
                    digest = hashlib.file_digest(output, "sha256").hexdigest()
            else:
                digest = hashlib.sha256(payload).hexdigest()
                write_atomic(target, payload)
            return digest

        def finish(result, error, cancelled):
            if result is not None:
                self.store.finish_export(identifier, "completed", sha256=result)
            elif cancelled:
                self.store.finish_export(identifier, "cancelled")
            else:
                self.store.finish_export(identifier, "failed", error_code=type(error).__name__)
            if not self.window.closing:
                self.refresh_audit(identifier)

        self.window.run_task(write, lambda _: self.window.message(translate("ReportsPage", "Exported ") + target.name),
                             translate("ReportsPage", "Preparing export…"), finish, indeterminate=True, commit_on_result=True,
                             task_icon="report")
