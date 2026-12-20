import json
from pathlib import Path

from PySide6.QtCore import QRectF, QSettings, QSignalBlocker, QT_TRANSLATE_NOOP, QUrl, Qt, Signal
from PySide6.QtGui import QDesktopServices, QPainter, QPalette, QPixmap, QTextOption
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QFrame,
                               QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QPlainTextEdit, QPushButton, QScrollArea, QSizePolicy, QSpinBox,
                               QTabWidget, QVBoxLayout, QWidget)

from .ai_contract import (AIConfig, AIRequest, CLAUDE_MODEL, CLOUD_MODEL, CLOUD_OUTPUT_USD_PER_M, CLOUD_PROVIDERS,
                          DEFAULT_OUTPUT_TOKENS, LOCAL_MODEL, LOCAL_PROVIDERS, MAX_EDGE, MAX_FRAMES, MAX_OUTPUT_TOKENS,
                          MIN_OUTPUT_TOKENS, PROVIDER_HOSTS, PROVIDER_NAMES, PROVIDER_URLS, Mode)
from .localization import translate
from .motion_ui import timecode
from .theme import action_icon

MODE_LABELS = {
    Mode.CLASSIC: QT_TRANSLATE_NOOP("AIPage", "Classic"),
    Mode.LOCAL: QT_TRANSLATE_NOOP("AIPage", "Local AI"),
    Mode.CLOUD: QT_TRANSLATE_NOOP("AIPage", "Cloud AI"),
    Mode.HYBRID: QT_TRANSLATE_NOOP("AIPage", "Hybrid"),
}
STATUS_LABELS = {
    "running": QT_TRANSLATE_NOOP("AIPage", "Running"),
    "completed": QT_TRANSLATE_NOOP("AIPage", "Completed"),
    "cancelled": QT_TRANSLATE_NOOP("AIPage", "Cancelled locally"),
    "failed": QT_TRANSLATE_NOOP("AIPage", "Failed"),
    "interrupted": QT_TRANSLATE_NOOP("AIPage", "Interrupted"),
}


def text(value="", role="", wrap=False):
    widget = QLabel(value)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setWordWrap(wrap)
    if role:
        widget.setProperty("role", role)
    return widget


def button(title, primary=False, *, icon):
    widget = QPushButton(title)
    if primary:
        widget.setProperty("role", "primary")
    return action_icon(widget, icon)


def scroll_page(tabs, widget, title):
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    scroll.setWidget(widget)
    tabs.addTab(scroll, title)


class FramePreview(QWidget):
    def __init__(self):
        super().__init__()
        self.setObjectName("aiFramePreview")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setAccessibleName(self.tr("Selected image preview"))
        self.setMinimumHeight(132)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self.frame = None
        self.image = QPixmap()

    def show_frame(self, frame):
        if frame is not self.frame:
            self.frame = frame
            self.image = QPixmap()
            if frame:
                self.image.loadFromData(frame.data, "JPEG")
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        if self.image.isNull():
            painter.setPen(self.palette().color(QPalette.ColorRole.PlaceholderText))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.tr("No frame selected"))
            return
        available = self.contentsRect().adjusted(5, 5, -5, -5)
        size = self.image.size().scaled(available.size(), Qt.AspectRatioMode.KeepAspectRatio)
        target = QRectF(0, 0, size.width(), size.height())
        target.moveCenter(QRectF(available).center())
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawPixmap(target, self.image, QRectF(self.image.rect()))


def frame_title(frame):
    timing = timecode(frame.timestamp_us) if frame.timestamp_us is not None else translate("AIPage", "Still image")
    return f"{frame.id}  ·  {timing}  ·  {frame.width} × {frame.height}"


class ReviewDialog(QDialog):
    def __init__(self, request: AIRequest, parent):
        super().__init__(parent)
        self.setWindowTitle(self.tr("Review AI input"))
        self.setMinimumSize(520, 460)
        self.resize(650, 650)
        layout = QVBoxLayout(self)
        provider = request.config.provider_id
        name = PROVIDER_NAMES[provider]
        cloud = request.config.external
        destination = PROVIDER_HOSTS[provider] if cloud else self.tr("{} · This device").format(name)
        layout.addWidget(text(self.tr("Review the frames and data for this run"), "section", True))
        layout.addWidget(text(f"{destination}  ·  {request.config.model()}", "accent", True))
        details = self.tr("{} selected frame(s) · {} KiB of JPEG data · {} output tokens maximum").format(
            len(request.frames), round(sum(len(frame.data) for frame in request.frames) / 1024),
            request.config.output_tokens)
        layout.addWidget(text(details, "muted", True))
        if provider == "openai":
            output_cost = request.config.output_tokens * CLOUD_OUTPUT_USD_PER_M / 1_000_000
            layout.addWidget(text(self.tr("Estimated output maximum: {:.4f} USD. Images and input text are charged separately. "
                                          "Your API account data settings apply. Cancelling locally may still incur charges."
                                          ).format(output_cost), "warn", True))
        elif cloud:
            layout.addWidget(text(self.tr("Your API account billing and data settings apply."), "warn", True))
        preview = FramePreview()
        picker = QComboBox()
        picker.setAccessibleName(self.tr("Frame being reviewed"))
        for frame in request.frames:
            picker.addItem(frame_title(frame), frame)
        picker.currentIndexChanged.connect(lambda _: preview.show_frame(picker.currentData()))
        preview.show_frame(picker.currentData())
        layout.addWidget(picker)
        layout.addWidget(preview, 1)
        if request.config.mode == Mode.HYBRID:
            context = QPlainTextEdit()
            context.setReadOnly(True)
            context.setAccessibleName(self.tr("Classical values included in this request"))
            context.setMaximumHeight(112)
            context_records = json.loads(request.context_json)
            summary = self.context_summary(context_records)
            context.setPlainText(summary)
            control = QHBoxLayout()
            control.addWidget(text(self.tr("Classical context included"), "caption"), 1)
            exact = QCheckBox(self.tr("Show full JSON"))
            exact.toggled.connect(lambda enabled: context.setPlainText(
                json.dumps(context_records, indent=2, ensure_ascii=False) if enabled else summary))
            control.addWidget(exact)
            layout.addLayout(control)
            layout.addWidget(context)
            if request.context_truncated:
                layout.addWidget(text(self.tr("The context limit was reached. This request contains the displayed subset."),
                                      "warn", True))
        self.consent = QCheckBox(
            (self.tr("I authorize sending this selection to {} for this run.") if cloud else
             self.tr("I authorize processing this selection locally with {}.")).format(name))
        layout.addWidget(self.consent)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        approve = buttons.button(QDialogButtonBox.StandardButton.Ok)
        approve.setText(self.tr("Send to {}").format(name) if cloud else self.tr("Analyze locally"))
        approve.setProperty("role", "primary")
        approve.setEnabled(False)
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setDefault(True)
        self.consent.toggled.connect(approve.setEnabled)
        buttons.accepted.connect(lambda: self.accept() if self.consent.isChecked() else None)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def context_summary(self, records):
        lines = []
        for record in records:
            if "kind" in record:
                value = f"{record['value']:.4g} {record['unit']}"
                physical = record.get("calibrated_result")
                if physical:
                    value += f" · {physical['value']:.4g} {physical['unit']}"
                lines.append(f"{record['frame_id']} · {record['kind'].replace('_', ' ').title()} · {value}")
            else:
                value = record["px_per_frame"]
                reading = f"{value:.4g} px/frame" if value is not None else record["status"].replace("_", " ")
                lines.append(f"{record['frame_id']} · {record['method'].replace('_', ' ')} · {reading}")
        return "\n".join(lines) if lines else self.tr("There are no classical results on these frames.")


class AIPage(QWidget):
    configuration_changed = Signal()
    capture_requested = Signal()
    remove_frame_requested = Signal(str)
    clear_frames_requested = Signal()
    review_requested = Signal()
    workspace_requested = Signal()
    test_requested = Signal()
    choose_executable_requested = Signal()
    credential_requested = Signal()
    remove_credential_requested = Signal()
    export_requested = Signal()
    delete_run_requested = Signal()

    def __init__(self, settings: QSettings):
        super().__init__()
        self.settings = settings
        self.ready = True
        self.capture_available = False
        self.credential_available = False
        self.frames = []
        self.records = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)
        layout.addWidget(text(self.tr("AI & Models"), "title"))
        options = QHBoxLayout()
        self.enabled = QCheckBox(self.tr("Enable AI assistance"))
        self.enabled.setChecked(settings.value("ai/enabled", False, type=bool))
        self.mode = QComboBox()
        self.mode.setAccessibleName(self.tr("AI analysis mode"))
        for value, name in MODE_LABELS.items():
            self.mode.addItem(self.tr(name), value.value)
        index = self.mode.findData(settings.value("ai/mode", Mode.CLASSIC.value))
        self.mode.setCurrentIndex(max(0, index))
        self.state = text("", "accent", True)
        options.addWidget(self.enabled)
        options.addWidget(self.mode)
        self.local = self.provider_combo(LOCAL_PROVIDERS, "local_provider", "ollama",
                                         self.tr("Local provider"))
        self.cloud = self.provider_combo(CLOUD_PROVIDERS, "cloud_provider", "openai",
                                         self.tr("Cloud provider"))
        self.hybrid = self.provider_combo(PROVIDER_NAMES, "hybrid_provider", "ollama",
                                          self.tr("Hybrid provider"))
        for selector in (self.local, self.cloud, self.hybrid):
            options.addWidget(selector)
        options.addStretch(1)
        options.addWidget(self.state)
        layout.addLayout(options)
        self.provider_website = button("", icon="link")
        self.provider_website.clicked.connect(self.open_provider_site)
        layout.addWidget(self.provider_website, alignment=Qt.AlignmentFlag.AlignLeft)
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        layout.addWidget(self.tabs, 1)
        self.build_analysis()
        self.build_providers()
        self.build_history()
        self.enabled.toggled.connect(self.save_config)
        self.mode.currentIndexChanged.connect(self.save_config)
        self.local_model.editingFinished.connect(self.save_config)
        self.lmstudio_model.currentTextChanged.connect(self.save_config)
        self.lmstudio_port.valueChanged.connect(self.save_config)
        self.claude_model.editingFinished.connect(self.save_config)
        for selector in (self.local, self.cloud, self.hybrid):
            selector.currentIndexChanged.connect(self.save_config)
        self.tokens.valueChanged.connect(self.save_config)
        self.set_frames([], "")
        self.set_records([])

    def active_config(self):
        path = self.settings.value("ai/ollama_executable", "", type=str)
        return AIConfig(self.enabled.isChecked(), Mode(self.mode.currentData()), self.local_model.text(),
                        Path(path) if path else None, self.hybrid.currentData(), self.tokens.value(),
                        local_provider=self.local.currentData(), cloud_provider=self.cloud.currentData(),
                        lmstudio_port=self.lmstudio_port.value(), lmstudio_model=self.lmstudio_model.currentText(),
                        claude_model=self.claude_model.text())

    def provider_combo(self, providers, preference, default, label):
        combo = QComboBox()
        combo.setAccessibleName(label)
        for key, name in providers.items():
            combo.addItem(name, key)
        combo.setCurrentIndex(max(0, combo.findData(self.settings.value(f"ai/{preference}", default))))
        return combo

    def open_provider_site(self):
        url = PROVIDER_URLS.get(self.active_config().selected_provider)
        if url:
            QDesktopServices.openUrl(QUrl(url))

    def save_config(self, *_):
        config = self.active_config()
        self.settings.setValue("ai/enabled", config.enabled)
        self.settings.setValue("ai/mode", config.mode.value)
        self.settings.setValue("ai/local_model", config.local_model.strip())
        self.settings.setValue("ai/hybrid_provider", config.hybrid_provider)
        self.settings.setValue("ai/local_provider", config.local_provider)
        self.settings.setValue("ai/cloud_provider", config.cloud_provider)
        self.settings.setValue("ai/lmstudio_port", config.lmstudio_port)
        self.settings.setValue("ai/lmstudio_model", config.lmstudio_model.strip())
        self.settings.setValue("ai/claude_model", config.claude_model.strip())
        self.settings.setValue("ai/output_tokens", config.output_tokens)
        self.connection_status.setText("")
        self.update_controls()
        self.configuration_changed.emit()

    def set_executable(self, path: Path):
        self.settings.setValue("ai/ollama_executable", str(path))
        self.executable_status.setText(str(path))
        self.save_config()

    def set_credential(self, available: bool):
        if available != self.credential_available:
            self.connection_status.clear()
        self.credential_available = available
        self.credential_status.setText(self.tr("API key saved in the system credential store") if available
                                       else self.tr("No API key saved"))
        self.update_controls()

    def set_lmstudio_models(self, names, selected):
        with QSignalBlocker(self.lmstudio_model):
            self.lmstudio_model.clear()
            self.lmstudio_model.addItems(names)
            self.lmstudio_model.setCurrentText(selected)
        self.save_config()

    def build_analysis(self):
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(9)
        self.source = text("", "section", True)
        layout.addWidget(self.source)
        self.mode_note = text("", "muted", True)
        layout.addWidget(self.mode_note)
        self.connection_note = text("", "muted", True)
        layout.addWidget(self.connection_note)
        self.configure = button(self.tr("Configure providers"), icon="settings")
        self.configure.clicked.connect(lambda: self.tabs.setCurrentIndex(1))
        layout.addWidget(self.configure, alignment=Qt.AlignmentFlag.AlignLeft)
        self.review = button(self.tr("Review and analyze"), primary=True, icon="ai")
        self.review.clicked.connect(self.review_requested)
        self.selection = text("", "caption", True)
        review_row = QHBoxLayout()
        review_row.addWidget(self.review)
        review_row.addWidget(self.selection, 1)
        layout.addLayout(review_row)
        upper = QHBoxLayout()
        self.frames_list = QListWidget()
        self.frames_list.setAccessibleName(self.tr("Frames selected for AI"))
        self.frames_list.setMinimumWidth(240)
        self.frames_list.setMinimumHeight(142)
        self.frames_list.currentItemChanged.connect(self.frame_selected)
        self.preview = FramePreview()
        upper.addWidget(self.frames_list, 2)
        upper.addWidget(self.preview, 3)
        self.frame_area = QWidget()
        self.frame_area.setLayout(upper)
        upper.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.frame_area, 1)
        actions = QHBoxLayout()
        self.capture = button(self.tr("Add current frame"), icon="plus")
        self.capture.clicked.connect(self.capture_requested)
        self.remove_frame = button(self.tr("Remove selected"), icon="trash")
        self.remove_frame.clicked.connect(self.delete_frame)
        self.clear_frames = button(self.tr("Clear frames"), icon="trash")
        self.clear_frames.clicked.connect(self.clear_frames_requested)
        self.workspace = button(self.tr("Open workspace"), icon="workspace")
        self.workspace.clicked.connect(self.workspace_requested)
        for item in (self.capture, self.remove_frame, self.clear_frames, self.workspace):
            actions.addWidget(item)
        actions.addStretch()
        self.frame_actions = QWidget()
        self.frame_actions.setLayout(actions)
        actions.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.frame_actions)
        layout.addStretch(0)
        scroll_page(self.tabs, widget, self.tr("Analysis"))

    def build_providers(self):
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(10)
        panel = QFrame()
        panel.setProperty("role", "card")
        form = QFormLayout(panel)
        form.setContentsMargins(13, 12, 13, 12)
        self.tokens = QSpinBox()
        self.tokens.setRange(MIN_OUTPUT_TOKENS, MAX_OUTPUT_TOKENS)
        self.tokens.setValue(self.settings.value("ai/output_tokens", DEFAULT_OUTPUT_TOKENS, type=int))
        form.addRow(self.tr("&Maximum output tokens"), self.tokens)
        layout.addWidget(panel)
        connection = QHBoxLayout()
        self.test = button(self.tr("Test active provider"), icon="check")
        self.test.clicked.connect(self.test_requested)
        connection.addWidget(self.test)
        self.connection_status = text("", "accent", True)
        connection.addWidget(self.connection_status, 1)
        self.setup_title = text("", "section")
        layout.addWidget(self.setup_title)
        self.setup_note = text("", "muted", True)
        layout.addWidget(self.setup_note)
        self.ollama_setup = QWidget()
        local = QFormLayout(self.ollama_setup)
        self.local_model = QLineEdit(self.settings.value("ai/local_model", LOCAL_MODEL, type=str))
        self.local_model.setMaxLength(128)
        local.addRow(self.tr("&Installed vision model"), self.local_model)
        self.executable = button(self.tr("Select Ollama executable"), icon="folder")
        self.executable.clicked.connect(self.choose_executable_requested)
        self.executable_status = text(self.settings.value("ai/ollama_executable", "", type=str)
                                      or self.tr("Find Ollama in its standard installation paths"), "muted", True)
        local.addRow(self.executable, self.executable_status)
        layout.addWidget(self.ollama_setup)
        self.lmstudio_setup = QWidget()
        studio = QFormLayout(self.lmstudio_setup)
        self.lmstudio_port = QSpinBox()
        self.lmstudio_port.setRange(1, 65535)
        self.lmstudio_port.setValue(self.settings.value("ai/lmstudio_port", 1234, type=int))
        studio.addRow(self.tr("Local server port"), self.lmstudio_port)
        self.lmstudio_model = QComboBox()
        self.lmstudio_model.setEditable(True)
        self.lmstudio_model.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.lmstudio_model.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.lmstudio_model.setMinimumContentsLength(16)
        self.lmstudio_model.lineEdit().setMaxLength(192)
        self.lmstudio_model.setEditText(self.settings.value("ai/lmstudio_model", "", type=str))
        studio.addRow(self.tr("Loaded vision model"), self.lmstudio_model)
        layout.addWidget(self.lmstudio_setup)
        self.openai_setup = text(CLOUD_MODEL, "mono")
        layout.addWidget(self.openai_setup)
        self.claude_setup = QWidget()
        claude = QFormLayout(self.claude_setup)
        self.claude_model = QLineEdit(self.settings.value("ai/claude_model", CLAUDE_MODEL, type=str))
        self.claude_model.setMaxLength(123)
        claude.addRow(self.tr("Claude model ID"), self.claude_model)
        layout.addWidget(self.claude_setup)
        self.key_setup = QWidget()
        keys = QHBoxLayout(self.key_setup)
        self.credential = button(self.tr("Save API key"), icon="save")
        self.credential.clicked.connect(self.credential_requested)
        self.remove_credential = button(self.tr("Remove API key"), icon="trash")
        self.remove_credential.clicked.connect(self.remove_credential_requested)
        self.credential_status = text(self.tr("No API key saved"), "muted", True)
        for item in (self.credential, self.remove_credential):
            keys.addWidget(item)
        keys.addWidget(self.credential_status, 1)
        layout.addWidget(self.key_setup)
        layout.addLayout(connection)
        layout.addStretch(1)
        scroll_page(self.tabs, widget, self.tr("Providers"))

    def build_history(self):
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(10, 10, 10, 10)
        self.history = QComboBox()
        self.history.setAccessibleName(self.tr("AI run history for this project"))
        self.history.setMinimumContentsLength(20)
        self.history.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.history.currentIndexChanged.connect(self.display_record)
        self.interpretation = QPlainTextEdit()
        self.interpretation.setReadOnly(True)
        self.interpretation.setAccessibleName(self.tr("AI interpretation and provenance"))
        self.interpretation.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.interpretation.setMinimumHeight(180)
        layout.addWidget(self.history)
        layout.addWidget(self.interpretation, 1)
        actions = QHBoxLayout()
        self.export = button(self.tr("Export AI record"), icon="download")
        self.export.clicked.connect(self.export_requested)
        self.delete = button(self.tr("Delete AI record"), icon="trash")
        self.delete.clicked.connect(self.delete_run_requested)
        actions.addWidget(self.export)
        actions.addWidget(self.delete)
        actions.addStretch()
        layout.addLayout(actions)
        scroll_page(self.tabs, widget, self.tr("History"))

    def set_frames(self, frames, source_name):
        item = self.frames_list.currentItem()
        previous = item.data(Qt.ItemDataRole.UserRole) if item else None
        self.frames = frames
        self.frames_list.blockSignals(True)
        self.frames_list.clear()
        for frame in frames:
            item = QListWidgetItem(frame_title(frame))
            item.setData(Qt.ItemDataRole.UserRole, frame.id)
            self.frames_list.addItem(item)
            if frame.id == previous:
                self.frames_list.setCurrentItem(item)
        if self.frames_list.currentItem() is None and frames:
            self.frames_list.setCurrentRow(self.frames_list.count() - 1)
        self.frames_list.blockSignals(False)
        self.source.setText(source_name or self.tr("Open an image or video in the workspace"))
        self.selection.setText(self.tr("{}/{} frames selected · JPEG, up to {} px on the longest edge.").format(
            len(frames), MAX_FRAMES, MAX_EDGE))
        self.frame_selected(self.frames_list.currentItem())

    def frame_selected(self, item, *_):
        key = item.data(Qt.ItemDataRole.UserRole) if item else None
        frame = next((frame for frame in self.frames if frame.id == key), None)
        self.preview.show_frame(frame)
        self.update_controls()

    def delete_frame(self):
        item = self.frames_list.currentItem()
        if item is not None:
            self.remove_frame_requested.emit(item.data(Qt.ItemDataRole.UserRole))

    def set_records(self, records, focus=None):
        key = focus or self.history.currentData()
        self.records = {record["id"]: record for record in records}
        self.history.blockSignals(True)
        self.history.clear()
        for record in records:
            provider = PROVIDER_NAMES[record["provider"]]
            title = f"{provider} · {self.tr(STATUS_LABELS[record['outcome']])} · {record['approved_at'][:19]}"
            self.history.addItem(title, record["id"])
            self.history.setItemData(self.history.count() - 1, record["source_name"], Qt.ItemDataRole.ToolTipRole)
        index = self.history.findData(key)
        self.history.setCurrentIndex(index if index >= 0 else (0 if records else -1))
        self.history.blockSignals(False)
        self.display_record()

    def current_record(self):
        return self.records.get(self.history.currentData())

    def display_record(self, *_):
        record = self.current_record()
        if not record:
            self.interpretation.setPlainText(self.tr("This project has no AI runs."))
            self.update_controls()
            return
        source = record["source_name"]
        model = record["requested_model"]
        result = record["result"]
        manifest = record["manifest"]
        lines = [self.tr("AI interpretation · Human review required"), "",
                 f"{source} · {PROVIDER_NAMES[record['provider']]} · {model}",
                 self.tr("Status: {}").format(self.tr(STATUS_LABELS[record["outcome"]])),
                 self.tr("Approved (UTC): {}").format(record["approved_at"]),
                 self.tr("Frames: {}").format(len(manifest["frames"]))]
        for evidence in manifest["frames"]:
            timestamp = evidence["timestamp_us"]
            lines.append(f"  {evidence['id']} · {timecode(timestamp) if timestamp is not None else self.tr('Still image')}"
                         f" · {evidence['width']} × {evidence['height']}")
        if record["error_code"]:
            lines.append(self.tr("Failure code: {}").format(record["error_code"]))
        if result:
            output = result["interpretation"]
            lines.extend(("", output["summary"], "", self.tr("Observations")))
            for observation in output["observations"]:
                lines.append(f"[{', '.join(observation['frame_ids'])}] {observation['description']}")
            lines.extend(("", self.tr("Limitations"), *[f"• {item}" for item in output["limitations"]]))
            usage = result.get("usage", {})
            if usage:
                counts = [usage.get(key) for key in ("input_tokens", "output_tokens")]
                lines.extend(("", self.tr("Reported input/output tokens: {} / {}").format(
                    *[count if count is not None else "—" for count in counts])))
            if "estimated_usd" in usage:
                lines.append(self.tr("Estimated OpenAI charge: {:.5f} USD").format(usage["estimated_usd"]))
        self.interpretation.setPlainText("\n".join(lines))
        self.update_controls()

    def update_controls(self):
        config = self.active_config()
        provider = config.provider_id
        selected = config.selected_provider
        usable = provider is not None and (not config.external or self.credential_available)
        name = PROVIDER_NAMES.get(selected, "")
        self.state.setText(self.tr("Classic · Offline") if provider is None else
                           (self.tr("{} · External API") if config.external else
                            self.tr("{} · Local processing")).format(name))
        for selector, mode in ((self.local, Mode.LOCAL), (self.cloud, Mode.CLOUD), (self.hybrid, Mode.HYBRID)):
            selector.setVisible(config.mode == mode)
            selector.setEnabled(self.ready)
        self.provider_website.setVisible(selected is not None)
        website_label = (self.tr("Open {} official website") if selected in LOCAL_PROVIDERS else
                         self.tr("Open {} API keys")).format(name)
        self.provider_website.setText(website_label)
        self.provider_website.setAccessibleName(website_label)
        self.provider_website.setToolTip(PROVIDER_URLS.get(selected, ""))
        self.setup_title.setText(name)
        self.setup_note.setText({
            "ollama": self.tr("Install Ollama and download a vision model. Visalyt Lab starts the local process when needed."),
            "lmstudio": self.tr("Load a vision model in LM Studio, start the Developer server on this device, then test the connection to list loaded vision models. Save its API token here if authentication is enabled."),
            "openai": self.tr("Create a key in the OpenAI API platform, save it here, then test the connection."),
            "claude": self.tr("Create a developer API key in the Claude Console, save it here, then test the connection."),
        }.get(selected, self.tr("Choose a local or cloud mode to configure a provider.")))
        self.connection_note.setText(self.setup_note.text() if selected in LOCAL_PROVIDERS else "")
        self.connection_note.setVisible(selected in LOCAL_PROVIDERS)
        for item, provider_id in ((self.ollama_setup, "ollama"), (self.lmstudio_setup, "lmstudio"),
                                  (self.openai_setup, "openai"), (self.claude_setup, "claude")):
            item.setVisible(selected == provider_id)
        self.key_setup.setVisible(selected in {"openai", "claude", "lmstudio"})
        self.credential.setText(self.tr("Save local API token") if selected == "lmstudio" else self.tr("Save API key"))
        self.mode_note.setText(
            self.tr("Enable AI and select a mode to review frames for analysis.") if provider is None else
            self.tr("Save an API key in Providers to run an external interpretation.") if not usable else
            self.tr("Hybrid includes classical results linked to the selected frames.") if config.mode == Mode.HYBRID else
            self.tr("Select still frames for a visual interpretation."))
        show_frames = provider is not None or bool(self.frames)
        self.configure.setVisible(True)
        for item in (self.review, self.selection, self.frame_area, self.frame_actions):
            item.setVisible(show_frames)
        for item in (self.enabled, self.mode, self.tokens, self.local_model, self.executable, self.credential,
                     self.lmstudio_model, self.lmstudio_port, self.claude_model):
            item.setEnabled(self.ready)
        self.remove_credential.setEnabled(self.ready and self.credential_available)
        self.test.setEnabled(self.ready and usable)
        self.capture.setEnabled(self.ready and provider is not None and self.capture_available and len(self.frames) < MAX_FRAMES)
        self.review.setEnabled(self.ready and usable and bool(self.frames)
                               and (provider != "lmstudio" or bool(config.lmstudio_model.strip())))
        self.remove_frame.setEnabled(self.ready and self.frames_list.currentItem() is not None)
        self.clear_frames.setEnabled(self.ready and bool(self.frames))
        record = self.current_record()
        self.export.setEnabled(self.ready and bool(record and record["outcome"] != "running"))
        self.delete.setEnabled(self.export.isEnabled())
