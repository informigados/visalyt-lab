import json

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QPlainTextEdit, QPushButton, QScrollArea,
                               QSplitter, QTabWidget, QVBoxLayout, QWidget)

from .theme import action_icon

from .report_model import Draft, MAX_EVIDENCE, MOTION_NAMES, timestamp


def caption(value="", role="", wrap=False):
    widget = QLabel(value)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setWordWrap(wrap)
    if role:
        widget.setProperty("role", role)
    return widget


class ReportsPage(QWidget):
    source_changed = Signal(str)
    edited = Signal()
    save_requested = Signal()
    capture_requested = Signal()
    remove_requested = Signal(str)
    export_requested = Signal(str)

    def __init__(self):
        super().__init__()
        self.available = False
        self.ready = True
        self.loading = False
        self.events = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        header = QHBoxLayout()
        header.addWidget(caption(self.tr("Reports"), "title"), 1)
        self.save = action_icon(QPushButton(self.tr("Save draft")), "save")
        self.pdf = action_icon(QPushButton(self.tr("Export PDF")), "download")
        self.pdf.setProperty("role", "primary")
        self.word = action_icon(QPushButton(self.tr("Export Word")), "download")
        for item in (self.save, self.word, self.pdf):
            header.addWidget(item)
        self.save.clicked.connect(self.save_requested)
        self.pdf.clicked.connect(lambda: self.export_requested.emit("pdf"))
        self.word.clicked.connect(lambda: self.export_requested.emit("docx"))
        layout.addLayout(header)
        source_line = QHBoxLayout()
        self.source = QComboBox()
        self.source.setAccessibleName(self.tr("Report source"))
        self.source.setMinimumContentsLength(15)
        self.source.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        source_line.addWidget(caption(self.tr("Source"), "caption"))
        source_line.addWidget(self.source, 1)
        self.version = caption(self.tr("No source selected"), "muted")
        source_line.addWidget(self.version)
        layout.addLayout(source_line)
        self.source.currentIndexChanged.connect(lambda _: self.source_changed.emit(self.source.currentData() or ""))
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        layout.addWidget(self.tabs, 1)
        self.build_draft()
        self.build_audit()
        self.set_busy(False, False, False)

    def build_draft(self):
        splitter = QSplitter()
        splitter.setChildrenCollapsible(False)
        edit = QWidget()
        edit.setMinimumWidth(285)
        editor = QFormLayout(edit)
        editor.setContentsMargins(9, 10, 9, 10)
        editor.setSpacing(8)
        self.title = QLineEdit()
        self.title.setMaxLength(120)
        self.reviewer = QLineEdit()
        self.reviewer.setMaxLength(100)
        self.objective = QPlainTextEdit()
        self.objective.setFixedHeight(68)
        self.conclusions = QPlainTextEdit()
        self.conclusions.setFixedHeight(83)
        for field, label in ((self.title, self.tr("Title")), (self.reviewer, self.tr("Reviewer")),
                             (self.objective, self.tr("Objective")), (self.conclusions, self.tr("Review conclusions"))):
            editor.addRow(label, field)
            field.setAccessibleName(label)
            field.textChanged.connect(self.on_edit)
        self.section_checks = {}
        for key, label in (("measurements", self.tr("Classical observations and measurements")),
                           ("evidence", self.tr("Annotated evidence")), ("motion", self.tr("Classical motion")),
                           ("ai", self.tr("AI interpretation"))):
            toggle = QCheckBox(label)
            toggle.toggled.connect(self.on_edit)
            self.section_checks[key] = toggle
            editor.addRow(toggle)
        self.motion = QComboBox()
        self.ai = QComboBox()
        for field, label in ((self.motion, self.tr("Motion run")), (self.ai, self.tr("AI run"))):
            field.setAccessibleName(label)
            field.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            field.setMinimumContentsLength(11)
            field.currentIndexChanged.connect(self.on_edit)
            editor.addRow(label, field)
        self.evidence = QListWidget()
        self.evidence.setAccessibleName(self.tr("Report evidence frames"))
        self.evidence.setFixedHeight(80)
        self.evidence.itemChanged.connect(self.on_edit)
        self.evidence.currentItemChanged.connect(lambda *_: self.update_remove())
        editor.addRow(self.evidence)
        evidence_actions = QWidget()
        actions = QHBoxLayout(evidence_actions)
        actions.setContentsMargins(0, 0, 0, 0)
        self.capture = action_icon(QPushButton(self.tr("Capture workspace frame")), "workspace")
        self.capture.clicked.connect(self.capture_requested)
        self.remove = action_icon(QPushButton(self.tr("Remove selected")), "trash")
        self.remove.clicked.connect(self.remove_evidence)
        actions.addWidget(self.capture)
        actions.addWidget(self.remove)
        editor.addRow(evidence_actions)
        scroll = QScrollArea()
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidgetResizable(True)
        scroll.setWidget(edit)
        splitter.addWidget(scroll)
        right = QWidget()
        side = QVBoxLayout(right)
        side.setContentsMargins(8, 10, 8, 8)
        side.addWidget(caption(self.tr("Content preview"), "section"))
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setAccessibleName(self.tr("Report content preview"))
        self.preview.setPlainText(self.tr("Select a source to compose a report."))
        side.addWidget(self.preview, 1)
        splitter.addWidget(right)
        splitter.setSizes([405, 740])
        self.editor = edit
        self.tabs.addTab(splitter, self.tr("Compose"))

    def build_audit(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(9, 10, 9, 10)
        layout.addWidget(caption(self.tr("Project exports"), "section"))
        self.audit = QComboBox()
        self.audit.setAccessibleName(self.tr("Project export history"))
        self.audit.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.audit.setMinimumContentsLength(20)
        self.audit.currentIndexChanged.connect(self.show_event)
        layout.addWidget(self.audit)
        self.audit_detail = QPlainTextEdit()
        self.audit_detail.setReadOnly(True)
        self.audit_detail.setAccessibleName(self.tr("Export provenance and destination"))
        layout.addWidget(self.audit_detail, 1)
        self.tabs.addTab(page, self.tr("Audit history"))

    def set_sources(self, assets, selected=None):
        selected = selected or self.source.currentData()
        with QSignalBlocker(self.source):
            self.source.clear()
            for asset in assets:
                self.source.addItem(asset.display_name, asset.id)
            target = self.source.findData(selected)
            self.source.setCurrentIndex(max(target, 0) if assets else -1)
        return self.source.currentData()

    def on_edit(self, *_):
        if not self.loading:
            self.motion.setEnabled(self.section_checks["motion"].isChecked())
            self.ai.setEnabled(self.section_checks["ai"].isChecked())
            self.edited.emit()

    def set_editor(self, draft: Draft, runs, ai_runs, evidence):
        self.loading = True
        try:
            self.title.setText(draft.title)
            self.reviewer.setText(draft.reviewer)
            self.objective.setPlainText(draft.objective)
            self.conclusions.setPlainText(draft.conclusions)
            for key, toggle in self.section_checks.items():
                toggle.setChecked(key in draft.sections)
            for selector, entries, chosen, is_ai in ((self.motion, runs, draft.motion_id, False),
                                                       (self.ai, ai_runs, draft.ai_id, True)):
                selector.clear()
                selector.addItem(self.tr("Latest completed run"), None)
                for row in entries:
                    if row["outcome"] == "completed":
                        if is_ai:
                            label = f"{row['provider'].capitalize()} / {row['approved_at'][:19]}"
                        else:
                            label = f"{MOTION_NAMES[row['method']]} / {row['started_at'][:19]}"
                        selector.addItem(label, row["id"])
                index = selector.findData(chosen)
                selector.setCurrentIndex(max(0, index))
            self.evidence.clear()
            for record in evidence:
                item = QListWidgetItem(f"{timestamp(record['timestamp_us'])}  /  {record['width']} × {record['height']} px")
                item.setData(Qt.ItemDataRole.UserRole, record["id"])
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(Qt.CheckState.Checked if record["id"] in draft.evidence_ids else Qt.CheckState.Unchecked)
                self.evidence.addItem(item)
            self.update_remove()
            self.motion.setEnabled(self.section_checks["motion"].isChecked())
            self.ai.setEnabled(self.section_checks["ai"].isChecked())
        finally:
            self.loading = False

    def draft(self) -> Draft:
        items = [self.evidence.item(index) for index in range(self.evidence.count())]
        return Draft(
            self.title.text(), self.objective.toPlainText(), self.conclusions.toPlainText(), self.reviewer.text(),
            tuple(key for key, toggle in self.section_checks.items() if toggle.isChecked()),
            tuple(item.data(Qt.ItemDataRole.UserRole) for item in items if item.checkState() == Qt.CheckState.Checked),
            self.motion.currentData(), self.ai.currentData(),
        )

    def set_busy(self, ready, has_asset, can_capture):
        self.ready, self.available = ready, has_asset
        self.source.setEnabled(ready and self.source.count() > 0)
        self.editor.setEnabled(ready and has_asset)
        for item in (self.save, self.pdf, self.word):
            item.setEnabled(ready and has_asset)
        self.capture.setEnabled(ready and can_capture and self.evidence.count() < MAX_EVIDENCE)
        self.update_remove()

    def update_remove(self):
        self.remove.setEnabled(self.ready and self.available and self.evidence.currentItem() is not None)

    def remove_evidence(self):
        item = self.evidence.currentItem()
        if item is not None:
            self.remove_requested.emit(item.data(Qt.ItemDataRole.UserRole))

    def set_events(self, rows, selected=None):
        selected = selected or self.audit.currentData()
        self.events = {row["id"]: row for row in rows}
        with QSignalBlocker(self.audit):
            self.audit.clear()
            for row in rows:
                label = f"{row['format'].upper()} / {row['outcome'].capitalize()} / {row['source']} / {row['started_at'][:19]}"
                self.audit.addItem(label, row["id"])
            index = self.audit.findData(selected)
            self.audit.setCurrentIndex(max(index, 0) if rows else -1)
        self.show_event()

    def show_event(self, *_):
        record = self.events.get(self.audit.currentData())
        if not record:
            self.audit_detail.setPlainText(self.tr("No exports have been recorded for this project."))
            return
        labels = ((self.tr("Source"), "source"), (self.tr("Format"), "format"), (self.tr("Status"), "outcome"),
                  (self.tr("Document revision"), "revision"), (self.tr("Destination"), "destination"),
                  (self.tr("Export SHA-256"), "sha256"), (self.tr("Started (UTC)"), "started_at"),
                  (self.tr("Finished (UTC)"), "finished_at"), (self.tr("Issue"), "error_code"))
        lines = [f"{label}\n{record[key]}" for label, key in labels if record[key] is not None]
        lines.append(self.tr("Provenance") + "\n" + json.dumps(record["manifest"], ensure_ascii=False, indent=2))
        self.audit_detail.setPlainText("\n\n".join(lines))
