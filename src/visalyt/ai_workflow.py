import json
import sqlite3
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtWidgets import QFileDialog, QInputDialog, QLineEdit, QMessageBox

from .ai_contract import AIError, MAX_FRAMES, Mode, encode_frame, prepare_request
from .ai_providers import WindowsCredentialVault, run_provider
from .ai_ui import AIPage, ReviewDialog
from .media import local_source

if TYPE_CHECKING:
    from .app import Window


class AIWorkflow:
    def __init__(self, window: "Window"):
        self.window = window
        self.store = window.store
        self.vault = WindowsCredentialVault()
        self.provider_factory = None
        self.frames = []
        self.next_frame_id = 1
        self.project_id = None
        self.page = AIPage(window.settings)
        self.page.capture_requested.connect(self.capture)
        self.page.remove_frame_requested.connect(self.remove_frame)
        self.page.clear_frames_requested.connect(self.clear_frames)
        self.page.review_requested.connect(self.review)
        self.page.workspace_requested.connect(lambda: window.show_page("workspace"))
        self.page.test_requested.connect(self.test)
        self.page.choose_executable_requested.connect(self.choose_executable)
        self.page.credential_requested.connect(self.save_credential)
        self.page.remove_credential_requested.connect(self.remove_credential)
        self.page.export_requested.connect(self.export_record)
        self.page.delete_run_requested.connect(self.delete_record)
        self.page.configuration_changed.connect(window.update_controls)

    def sync(self, ready: bool, available: bool) -> bool:
        if self.page.ready != ready or self.page.capture_available != available:
            self.page.ready = ready
            self.page.capture_available = available
            self.page.update_controls()
        return self.page.capture.isEnabled()

    def enter_page(self):
        try:
            self.page.set_credential(bool(self.vault.read()))
        except AIError as error:
            self.page.credential_status.setText(str(error))
        self.set_project(self.window.project_id)

    def set_project(self, project_id):
        if project_id != self.project_id:
            self.project_id = project_id
            self.page.set_records(self.store.ai_runs(project_id))

    def refresh_source(self):
        asset = self.window.asset
        self.page.set_frames(self.frames, asset.path.name if asset else "")

    def clear_frames(self):
        self.frames = []
        self.next_frame_id = 1
        self.refresh_source()
        if hasattr(self.window, "ai_capture_button"):
            self.window.update_controls()

    def remove_frame(self, identifier):
        self.frames = [frame for frame in self.frames if frame.id != identifier]
        self.refresh_source()
        self.window.update_controls()

    def capture(self):
        if not self.page.capture.isEnabled() or self.window.asset is None or self.window.preview is None:
            return
        preview = self.window.preview
        if len(self.frames) >= MAX_FRAMES or any(frame.timestamp_us == preview.timestamp_us for frame in self.frames):
            self.window.message(self.page.tr("This frame is already selected or the frame limit has been reached."))
            return
        self.window.pause()
        identifier = f"F{self.next_frame_id}"

        def added(frame):
            self.frames.append(frame)
            self.next_frame_id += 1
            self.refresh_source()
            self.window.update_controls()
            self.window.message(self.page.tr("Frame {} added for AI review").format(frame.id))

        self.window.run_task(lambda *_: encode_frame(preview.image, identifier, preview.timestamp_us), added)

    def choose_executable(self):
        filename, _ = QFileDialog.getOpenFileName(self.window, self.page.tr("Select an Ollama installation"),
                                                 filter="Ollama (ollama.exe ollama)")
        if filename:
            try:
                path = local_source(Path(filename))
                if path.name.casefold() not in {"ollama.exe", "ollama"} or not path.is_file():
                    raise AIError("ollama_path", "Select the executable from your Ollama installation.")
                self.page.set_executable(path)
            except (OSError, ValueError, AIError) as error:
                self.window.error(error)

    def save_credential(self):
        key, accepted = QInputDialog.getText(self.window, self.page.tr("OpenAI API key"),
                                             self.page.tr("Save to Windows Credential Manager"),
                                             QLineEdit.EchoMode.Password)
        if accepted:
            try:
                self.vault.save(key)
                self.page.set_credential(True)
                self.page.connection_status.clear()
            except AIError as error:
                self.window.error(error)

    def remove_credential(self):
        try:
            self.vault.remove()
            self.page.set_credential(False)
            self.window.message(self.page.tr("OpenAI API key removed"))
        except AIError as error:
            self.window.error(error)

    def test(self):
        if not self.page.test.isEnabled():
            return
        config = self.page.active_config()
        try:
            config.model()
        except AIError as error:
            self.window.error(error)
            return
        self.window.set_external_status(config.provider_id == "openai")
        self.page.connection_status.setText(self.page.tr("Checking the active provider…"))

        def settled(_, error, cancelled):
            self.window.set_external_status(False)
            if error is not None or cancelled:
                self.page.connection_status.setText(
                    self.page.tr("Connection test cancelled") if cancelled else self.page.tr("Connection test failed"))

        def success(info):
            self.page.connection_status.setText(self.page.tr("Model available · {}").format(info["model"]))
            self.window.message(self.page.tr("Provider connection verified"))

        self.window.run_task(
            lambda cancel, _: run_provider(config, self.vault, cancel, provider_factory=self.provider_factory),
            success, self.page.tr("Testing provider connection…"), settled, indeterminate=True,
        )

    def review(self):
        if not self.page.review.isEnabled() or self.window.asset is None:
            return
        asset = self.window.asset
        try:
            config = self.page.active_config()
            hybrid = config.mode == Mode.HYBRID
            request = prepare_request(config, asset, tuple(self.frames),
                                      self.store.measurements(asset) if hybrid else [],
                                      self.store.runs(asset) if hybrid else [])
            dialog = ReviewDialog(request, self.window)
            if dialog.exec() and dialog.consent.isChecked():
                self.execute_approved(request)
        except (AIError, sqlite3.Error, ValueError) as error:
            self.window.error(error)

    def execute_approved(self, request):
        if self.window.task is not None or self.window.asset != request.asset or request.config != self.page.active_config():
            raise AIError("context_changed", "The source or provider changed. Review the evidence again.")
        run_id = self.store.begin_ai_run(request)
        self.page.set_records(self.store.ai_runs(self.project_id), run_id)
        self.page.tabs.setCurrentIndex(2)
        self.window.set_external_status(request.config.provider_id == "openai")

        def finished(result, error, cancelled):
            self.window.set_external_status(False)
            if cancelled:
                self.store.finish_ai_run(run_id, "cancelled")
            elif error:
                code = error.code if isinstance(error, AIError) else "unexpected_error"
                self.store.finish_ai_run(run_id, "failed", error_code=code)
            else:
                self.store.finish_ai_run(run_id, "completed", result)
            if not self.window.closing:
                self.page.set_records(self.store.ai_runs(self.project_id), run_id)

        self.window.run_task(
            lambda cancel, _: run_provider(request.config, self.vault, cancel, request, self.provider_factory),
            lambda _: self.window.message(self.page.tr("AI interpretation saved")),
            self.page.tr("Waiting for AI interpretation…"), finished, indeterminate=True,
        )

    def export_record(self):
        record = self.page.current_record()
        if not record:
            return
        filename, _ = QFileDialog.getSaveFileName(self.window, self.page.tr("Export AI record"),
                                                  "ai-interpretation.json", "JSON (*.json)")
        if not filename:
            return
        try:
            target = self.window.check_destination(Path(filename))
            if target.suffix.casefold() != ".json":
                raise ValueError(self.page.tr("Use the .json extension for an AI record."))
            data = {"schema_version": 1, "record_type": "ai_interpretation_audit", "run": record}
            asset = self.window.reports.assets.get(record["asset_id"])
            if asset is None:
                raise ValueError(self.page.tr("The source for this AI record is unavailable."))
            provenance = {"ai_run_id": record["id"], "provider": record["provider"], "model": record["requested_model"]}
            self.window.reports.publish(asset, target, "ai.json", provenance,
                                        lambda _: json.dumps(data, ensure_ascii=False, allow_nan=False,
                                                             indent=2).encode("utf-8"))
        except (OSError, sqlite3.Error, ValueError) as error:
            self.window.error(error)

    def delete_record(self):
        record = self.page.current_record()
        if not record or not self.project_id:
            return
        confirm = QMessageBox.question(
            self.window, self.page.tr("Delete AI record"), self.page.tr("Permanently delete this local AI record?"),
            defaultButton=QMessageBox.StandardButton.No,
        )
        if confirm == QMessageBox.StandardButton.Yes:
            try:
                self.store.remove_ai_run(self.project_id, record["id"])
                self.page.set_records(self.store.ai_runs(self.project_id))
                self.window.message(self.page.tr("AI record deleted"))
            except sqlite3.Error as error:
                self.window.error(error)
