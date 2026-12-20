from PySide6.QtCore import QCoreApplication, QEvent, QUrl, Qt, Signal
from PySide6.QtGui import QDesktopServices, QKeySequence, QPalette
from PySide6.QtWidgets import (QBoxLayout, QComboBox, QFrame, QLabel, QListWidget, QPushButton,
                               QScrollArea, QSizePolicy, QVBoxLayout, QWidget)

from .ai_contract import PROVIDER_NAMES, PROVIDER_URLS
from .theme import action_icon, glyph

translate = QCoreApplication.translate


def _label(text="", role=""):
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    label.setProperty("role", role)
    return label


class HelpPage(QWidget):
    open_requested = Signal(str)

    def __init__(self):
        super().__init__()
        self.sections = self._topics()
        self.layout_root = QVBoxLayout(self)
        self.layout_root.setContentsMargins(16, 16, 16, 16)
        self.layout_root.setSpacing(12)
        self.layout_root.addWidget(_label(translate("HelpPage", "Help"), "title"))
        self.layout_root.addWidget(_label(translate("HelpPage", "Choose a workflow to see its controls and limits."),
                                          "muted"))

        self.body = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.body.setSpacing(14)
        self.layout_root.addLayout(self.body, 1)
        self.topic_list = QListWidget()
        self.topic_list.setAccessibleName(translate("HelpPage", "Help topics"))
        self.topic_list.setFixedWidth(224)
        self.topic_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.topic_list.setWordWrap(True)
        self.body.addWidget(self.topic_list)
        self.topic_picker = QComboBox()
        self.topic_picker.setAccessibleName(translate("HelpPage", "Help topic"))
        self.topic_picker.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.topic_picker.hide()
        self.body.addWidget(self.topic_picker)

        frame = QFrame()
        frame.setProperty("role", "card")
        frame_layout = QVBoxLayout(frame)
        frame_layout.setContentsMargins(12, 12, 12, 12)
        self.body.addWidget(frame, 1)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setAccessibleName(translate("HelpPage", "Selected help topic"))
        self.scroll.viewport().setBackgroundRole(QPalette.ColorRole.Base)
        frame_layout.addWidget(self.scroll)
        content = QWidget()
        content.setBackgroundRole(QPalette.ColorRole.Base)
        self.scroll.setWidget(content)
        detail = QVBoxLayout(content)
        detail.setContentsMargins(8, 6, 12, 10)
        detail.setSpacing(12)
        self.heading = _label(role="emptyTitle")
        detail.addWidget(self.heading)
        self.steps = _label()
        self.steps.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.steps.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        detail.addWidget(self.steps)
        self.ai_sites = QWidget()
        sites = QVBoxLayout(self.ai_sites)
        sites.setContentsMargins(0, 0, 0, 0)
        for provider, url in PROVIDER_URLS.items():
            label = (translate("HelpPage", "{} official website") if provider in {"ollama", "lmstudio"}
                     else translate("HelpPage", "{} API keys")).format(PROVIDER_NAMES[provider])
            button = action_icon(QPushButton(label), "link")
            button.setToolTip(url)
            button.clicked.connect(lambda checked=False, address=url: QDesktopServices.openUrl(QUrl(address)))
            sites.addWidget(button, alignment=Qt.AlignmentFlag.AlignLeft)
        detail.addWidget(self.ai_sites)
        self.open_button = QPushButton()
        self.open_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.open_button.clicked.connect(self._open_section)
        detail.addStretch(1)
        frame_layout.addWidget(self.open_button, alignment=Qt.AlignmentFlag.AlignLeft)

        for title, _, _, _ in self.sections:
            self.topic_list.addItem(title)
            self.topic_picker.addItem(title)
        self.topic_list.currentRowChanged.connect(self._show_section)
        self.topic_picker.currentIndexChanged.connect(self._show_section)
        self.topic_list.setCurrentRow(0)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        compact = event.size().width() < 670
        if compact == self.topic_list.isHidden():
            return
        self.body.setDirection(QBoxLayout.Direction.TopToBottom if compact else QBoxLayout.Direction.LeftToRight)
        focused = self.topic_list.hasFocus() or self.topic_picker.hasFocus()
        self.topic_list.setVisible(not compact)
        self.topic_picker.setVisible(compact)
        if focused:
            (self.topic_picker if compact else self.topic_list).setFocus()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.PaletteChange and hasattr(self, "open_button"):
            self._update_icon()

    def _show_section(self, index):
        if index < 0:
            return
        for control, setter in ((self.topic_picker, self.topic_picker.setCurrentIndex),
                                (self.topic_list, self.topic_list.setCurrentRow)):
            blocked = control.blockSignals(True)
            setter(index)
            control.blockSignals(blocked)
        title, steps, action, route = self.sections[index]
        self.heading.setText(title)
        self.steps.setText("\n\n".join(steps))
        self.open_button.setText(action)
        self.open_button.setVisible(bool(action))
        self.ai_sites.setVisible(route == "ai")
        self._update_icon()
        self.scroll.verticalScrollBar().setValue(0)

    def _update_icon(self):
        route = self.sections[self.topic_list.currentRow()][3]
        icon_key = {"workspace": "workspace", "media": "media", "compare": "compare", "reports": "report",
                    "ai": "ai", "settings": "settings"}.get(route)
        if icon_key:
            color = self.open_button.palette().color(QPalette.ColorRole.ButtonText).name()
            self.open_button.setIcon(glyph(icon_key, color))

    def _open_section(self):
        route = self.sections[self.topic_list.currentRow()][3]
        if route:
            self.open_requested.emit(route)

    def _topics(self):
        shortcuts = [QKeySequence(keys).toString(QKeySequence.SequenceFormat.NativeText)
                     for keys in ("Ctrl+N", "Ctrl+O", "Ctrl+Enter")]
        return (
            (translate("HelpPage", "Projects and media"), (
                translate("HelpPage", "Use Dashboard or Projects to create a project. Select Import media in the Analysis Workspace to add an image or video. Open sample image is available for a first study."),
                translate("HelpPage", "The Media Library shows source metadata, previews, and hashes. If a source moves, choose Relink source and select the original file. A modified file can be imported separately so its results remain distinct."),
                translate("HelpPage", "Use Source actions to rename or duplicate a link. Moving a source to Project trash preserves its analysis until permanent deletion. The original media stays on disk."),
            ), translate("HelpPage", "Open Media Library"), "media"),
            (translate("HelpPage", "Measurements and calibration"), (
                translate("HelpPage", "Choose a point, distance, angle, or region tool in the workspace. Mark the required points in the viewer and review the result in the inspector."),
                translate("HelpPage", "To measure a physical distance, mark both ends of a known length and calibrate that frame. Use a reference in the same image plane as the object. Review the source units before reporting."),
                translate("HelpPage", "Enable distance tolerances during calibration to enter the maximum error of the known length and the allowed radius around each marked point, in source pixels. Select a distance in Results to see its range. Reports and CSV or JSON exports include the range or its unavailable status."),
                translate("HelpPage", "The distance range uses your tolerance inputs. It assumes a shared image plane and excludes perspective error. It has no statistical confidence level."),
            ), translate("HelpPage", "Open Analysis Workspace"), "workspace"),
            (translate("HelpPage", "Motion, profiles, and thresholds"), (
                translate("HelpPage", "Select a point or a region in a video and open Run motion analysis. Choose point tracking or optical flow, then set the time interval. Use the timeline or chart to inspect the source frames."),
                translate("HelpPage", "Point tracking can estimate apparent speed and acceleration in source pixels. Jump to peak opens its associated frame. A gap in tracking can make a result unavailable."),
                translate("HelpPage", "Save a profile to reuse its setup. Add a formula and choose Set threshold to record whether a result meets a specified limit. If input data is missing, the threshold result can be inconclusive."),
            ), translate("HelpPage", "Open Analysis Workspace"), "workspace"),
            (translate("HelpPage", "Compare sources"), (
                translate("HelpPage", "Use Compare to review two sources or frames side by side. Select each frame and choose the display mode."),
                translate("HelpPage", "Use overlay or pixel differences with aligned frames. A pixel difference can also reflect changes in framing, lighting, or compression."),
            ), translate("HelpPage", "Open Compare"), "compare"),
            (translate("HelpPage", "Reports and recorded results"), (
                translate("HelpPage", "Use Reports to select source evidence and results, then export a PDF or editable DOCX. Export results in the workspace saves measurement data as CSV or JSON."),
                translate("HelpPage", "Open History to review recorded operations and exports. Check the source, calibration, units, and limitations before sharing a result."),
            ), translate("HelpPage", "Open Reports"), "reports"),
            (translate("HelpPage", "Offline use and optional AI"), (
                translate("HelpPage", "Classic analysis runs offline. To connect an AI provider, open AI & Models, enable AI assistance, choose Local AI, Cloud AI, or Hybrid, and pick a provider."),
                translate("HelpPage", "Ollama: open the official website, install Ollama and download a vision model. Enter its local tag in Providers. If Ollama is installed outside its usual paths, select its executable. Test active provider checks the local model."),
                translate("HelpPage", "LM Studio: install it from its official website, load a vision model, and start the server in Developer. Keep the server on this device and enter its port in Providers (1234 by default). Test active provider lists loaded vision models. If server authentication is enabled, save your LM Studio API token."),
                translate("HelpPage", "OpenAI and Claude: open the API keys page for your provider, create a developer key, save it in Providers, then test the connection. For Claude, choose a model with vision and structured output. The app stores credentials separately in your system credential store."),
                translate("HelpPage", "API calls use your developer account and its billing settings. This version connects to OpenAI and Claude with API keys. Account sign-in for inference requires a provider-supported integration."),
                translate("HelpPage", "Review the content before approving an external request. With Hybrid, the request can include selected classical results. Review AI interpretations alongside the recorded observations."),
                translate("HelpPage", "The connection test checks the model without sending media. Remove API key clears the saved credential on this device. Use your provider's console to revoke a key."),
            ), translate("HelpPage", "Open AI & Models"), "ai"),
            (translate("HelpPage", "Backups and local data"), (
                translate("HelpPage", "Open Settings and choose Back up library. Store a separate copy of the original media and exported documents. The library backup saves project records and links to sources."),
                translate("HelpPage", "Use Restore from backup to recover a library. Review any project or file warnings after restoring."),
            ), translate("HelpPage", "Open Settings"), "settings"),
            (translate("HelpPage", "Appearance and task feedback"), (
                translate("HelpPage", "Choose a light, dark, or system theme in Settings. A window with less space shows a compact navigation bar. Use the button tooltips to identify the icons."),
                translate("HelpPage", "Use the language menu in the top bar or save your selection in Settings. Built-in translations work offline."),
                translate("HelpPage", "The task bar shows progress when the operation can measure it. In Settings, preview the four cues for start, progress, completion and failure. Toggle task sounds or animation at any time."),
            ), translate("HelpPage", "Open Settings"), "settings"),
            (translate("HelpPage", "Keyboard shortcuts"), (
                translate("HelpPage", "{} creates a project. {} imports media. Use Tab to move focus between controls.").format(*shortcuts[:2]),
                translate("HelpPage", "With the viewer focused, use Space to play or pause. With Pan selected, the Left and Right arrows step through video frames."),
                translate("HelpPage", "Press Escape to cancel pending points. Press {} to close a polygon.").format(shortcuts[2]),
                translate("HelpPage", "Press F1 to open Help."),
            ), "", None),
        )
