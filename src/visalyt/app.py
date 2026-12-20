import shutil
import sqlite3
import sys
from pathlib import Path
from threading import Event
from time import monotonic

import av
from PySide6.QtCore import (QCoreApplication, QLocale, QLockFile, QObject, QRunnable, QSettings, QSize, QStandardPaths,
                            QPropertyAnimation, Qt, QThreadPool, QTimer, Signal, Slot)
from PySide6.QtGui import QFont, QFontDatabase, QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QDialogButtonBox,
    QFileDialog, QFormLayout, QFrame, QGraphicsOpacityEffect, QHBoxLayout, QInputDialog,
    QLabel, QListWidget, QListWidgetItem, QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QPushButton,
    QScrollArea, QSplitter, QStackedWidget, QTabWidget, QVBoxLayout, QWidget,
)

from . import __version__
from .ai_workflow import AIWorkflow
from .analysis import calculate_motion, measure_sharpness, supported_methods
from .compare_ui import ComparePage, blend, open_pair, pixel_difference
from .diagnostics import fault_log
from .domain import (Asset, LENGTH_UNITS, Measurement, calibrate, distance_uncertainty, frame_calibrations,
                     measure, physical_measurement)
from .help_page import HelpPage
from .library_pages import Dashboard, History, utc_label
from .localization import LANGUAGES, install_language, preference, system_language
from .media import Cancelled, MediaReader, Preview, SourceContentChanged, local_source, source_state
from .motion_ui import MotionDialog, MotionPanel
from .preview_cache import PreviewCache
from .report_workflow import ReportWorkflow
from .storage import Store, results_bytes
from .task_feedback import TaskProgress, TaskSounds
from .theme import ASSETS, COLORS, apply, glyph
from .viewport import Canvas, TOOLS, TimelineSlider, annotated_frame


translate = QCoreApplication.translate


def label(text="", role=""):
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    if role:
        widget.setProperty("role", role)
    return widget


def wrap(text, role="muted"):
    widget = label(text, role)
    widget.setWordWrap(True)
    return widget


def row(parent, spacing=8):
    layout = QHBoxLayout(parent)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(spacing)
    return layout


def column(parent, margin=0, spacing=10):
    layout = QVBoxLayout(parent)
    layout.setContentsMargins(margin, margin, margin, margin)
    layout.setSpacing(spacing)
    return layout


def divider():
    line = QFrame()
    line.setObjectName("separator")
    return line


def card():
    frame = QFrame()
    frame.setProperty("role", "card")
    return frame


class TaskSignals(QObject):
    result = Signal(object, object)
    progress = Signal(int)


class Task(QRunnable):
    def __init__(self, operation):
        super().__init__()
        self.operation = operation
        self.cancel = Event()
        self.signals = TaskSignals()

    def run(self):
        try:
            result = self.operation(self.cancel, self.signals.progress.emit)
        except Exception as error:
            self.signals.result.emit(None, error)
        else:
            self.signals.result.emit(result, None)


class Window(QMainWindow):
    def __init__(self, store: Store, settings: QSettings):
        super().__init__()
        self.store, self.settings = store, settings
        self.reader = MediaReader()
        self.preview_cache = PreviewCache(store.path.parent)
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(1)
        self.task = None
        self.closing = False
        self.reload_page = None
        self.project_id = None
        self.asset: Asset | None = None
        self.preview: Preview | None = None
        self.measurements: list[dict] = []
        self.annotations_by_frame: dict = {}
        self.calibrations: dict = {}
        self.playing = False
        self.pending_frame = None
        self.play_clock = 0.0
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.present_frame)
        self.icons = []
        self.animate_feedback = settings.value("feedback/animations", True, type=bool)
        self.task_sounds = settings.value("feedback/sounds", False, type=bool)
        self.task_outcome = None
        self.active_task_icon = None
        self.sound_player = TaskSounds(self)
        self.start_cue = QTimer(self)
        self.start_cue.setSingleShot(True)
        self.start_cue.timeout.connect(lambda: self.play_task_cue("started"))
        self.theme = settings.value("theme", "system")
        if self.theme not in {"system", *COLORS}:
            self.theme = "system"
        self.setWindowTitle("Visalyt Lab")
        self.setWindowIcon(QIcon(str(ASSETS / "visalyt-icon.ico")))
        self.resize(1440, 880)
        self.setMinimumSize(860, 610)
        self.ai = AIWorkflow(self)
        self.reports = ReportWorkflow(self)
        self.dashboard = Dashboard()
        self.history = History()
        self.help = HelpPage()
        self.help.open_requested.connect(self.show_page)
        self.history_offset = 0
        self.dashboard.new_project.connect(self.create_project)
        self.dashboard.open_project.connect(self.open_project_by_id)
        self.dashboard.show_projects.connect(lambda: self.show_page("projects"))
        self.history.refresh_requested.connect(self.refresh_history)
        self.history.more_requested.connect(lambda: self.refresh_history(append=True))
        self.history.open_source.connect(self.open_history_source)
        self.build()
        self.set_theme(self.theme)
        QApplication.styleHints().colorSchemeChanged.connect(self.system_theme_changed)
        for sequence, action in (
            ("Ctrl+O", self.import_media), ("Ctrl+N", self.create_project), ("Ctrl+1", lambda: self.show_page("workspace")),
            ("Ctrl+2", lambda: self.show_page("projects")), ("Ctrl+3", lambda: self.show_page("media")),
            ("Ctrl+4", lambda: self.show_page("ai")),
            ("Ctrl+5", lambda: self.show_page("reports")), ("Ctrl+0", lambda: self.show_page("dashboard")),
            ("Ctrl+6", lambda: self.show_page("history")),
            ("F1", lambda: self.show_page("help")),
        ):
            shortcut = QShortcut(QKeySequence(sequence), self)
            shortcut.activated.connect(action)
        self.refresh_projects()
        previous = settings.value("project")
        if previous in self.projects:
            saved_asset = settings.value("asset")
            self.select_project(previous)
            match = next((item for item in self.assets if item.id == saved_asset), None)
            if match:
                self.open_asset(match)
        self.show_page("workspace" if self.project_id else "dashboard")

    def button(self, text, callback, *, icon=None, role="", icon_only=False):
        button = QPushButton("" if icon_only else text.replace("&", "&&"))
        button.setAccessibleName(text)
        button.setToolTip(text)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        if role:
            button.setProperty("role", role)
        if icon:
            self.icons.append((button, icon))
            button.setIconSize(QSize(17, 17))
        button.clicked.connect(callback)
        return button

    def build(self):
        root = QWidget()
        self.setCentralWidget(root)
        shell = column(root, spacing=0)
        top = QWidget(objectName="top")
        top.setFixedHeight(61)
        bar = row(top, 15)
        bar.setContentsMargins(20, 0, 20, 0)
        self.logo = label()
        self.logo.setFixedWidth(160)
        self.logo.setAccessibleName("Visalyt Lab")
        bar.addWidget(self.logo)
        self.breadcrumb = label(translate("Workspace", "Workspace"), "muted")
        bar.addWidget(self.breadcrumb)
        bar.addStretch()
        self.network_status = label(translate("Workspace", "●  Offline"), "accent")
        bar.addWidget(self.network_status)
        self.language_button = self.button(translate("Workspace", "Interface language"), lambda: None,
                                           icon="language", role="tool", icon_only=True)
        menu = QMenu(self.language_button)
        current = preference(self.settings)
        for value, title in self.language_options():
            option = menu.addAction(title)
            option.setCheckable(True)
            option.setChecked(value == current)
            option.triggered.connect(lambda checked=False, code=value: self.change_language(code))
        self.language_button.setMenu(menu)
        current_code = system_language() if current == "system" else current
        self.language_button.setToolTip(f"{self.language_button.accessibleName()} · {LANGUAGES[current_code][0]}")
        bar.addWidget(self.language_button)
        self.theme_picker = self.button(translate("Workspace", "Appearance theme"), self.toggle_theme,
                                        role="tool", icon_only=True)
        bar.addWidget(self.theme_picker)
        self.corner_mark = QLabel()
        self.corner_mark.setPixmap(QIcon(str(ASSETS / "visalyt-icon.svg")).pixmap(QSize(27, 27)))
        bar.addWidget(self.corner_mark)
        shell.addWidget(top)

        body = QWidget()
        body_layout = row(body, 0)
        self.sidebar = QWidget(objectName="nav")
        sidebar = column(self.sidebar, 11, 6)
        self.nav_title = label(translate("Workspace", "WORKSPACE"), "caption")
        sidebar.addWidget(self.nav_title)
        self.nav_buttons = {}
        self.nav_group = QButtonGroup(self)
        for key, title, icon in (
            ("dashboard", translate("Workspace", "Dashboard"), "dashboard"),
            ("workspace", translate("Workspace", "Analysis Workspace"), "workspace"),
            ("projects", translate("Workspace", "Projects"), "folder"),
            ("media", translate("Workspace", "Media Library"), "media"),
            ("compare", translate("Workspace", "Compare"), "compare"),
            ("ai", translate("Workspace", "AI & Models"), "ai"),
            ("reports", translate("Workspace", "Reports"), "report"),
            ("history", translate("Workspace", "History"), "history"),
            ("settings", translate("Workspace", "Settings"), "settings"),
            ("help", translate("Workspace", "Help"), "help"),
        ):
            button = self.button(title, lambda checked=False, page=key: self.show_page(page), icon=icon, role="nav")
            button.setCheckable(True)
            self.nav_group.addButton(button)
            self.nav_buttons[key] = (button, title)
            sidebar.addWidget(button)
        sidebar.addStretch()
        self.local = card()
        locals_layout = column(self.local, 12, 4)
        locals_layout.addWidget(label(translate("Workspace", "Local storage"), "section"))
        locals_layout.addWidget(wrap(translate("Workspace", "Media stays on this device.")))
        sidebar.addWidget(self.local)
        self.version = label(f"Visalyt Lab  ·  {__version__}", "caption")
        sidebar.addWidget(self.version)
        body_layout.addWidget(self.sidebar)
        self.pages = QStackedWidget()
        body_layout.addWidget(self.pages, 1)
        self.page_map = {
            "dashboard": self.dashboard,
            "workspace": self.build_workspace(),
            "projects": self.build_projects(),
            "media": self.build_media(),
            "compare": self.build_compare(),
            "ai": self.ai.page,
            "reports": self.reports.page,
            "history": self.history,
            "settings": self.build_settings(),
            "help": self.help,
        }
        for item in self.page_map.values():
            self.pages.addWidget(item)
        shell.addWidget(body, 1)
        footer = QWidget(objectName="footer")
        footer.setFixedHeight(33)
        status = row(footer)
        status.setContentsMargins(16, 0, 16, 0)
        self.outcome_icon = QLabel()
        self.outcome_icon.setFixedSize(18, 18)
        self.outcome_icon.hide()
        status.addWidget(self.outcome_icon)
        self.outcome_opacity = QGraphicsOpacityEffect(self.outcome_icon)
        self.outcome_opacity.setOpacity(1.0)
        self.outcome_icon.setGraphicsEffect(self.outcome_opacity)
        self.outcome_transition = QPropertyAnimation(self.outcome_opacity, b"opacity", self)
        self.outcome_transition.setDuration(190)
        self.status = label(translate("Workspace", "Ready · Original media is preserved"), "caption")
        self.status.setSizePolicy(self.status.sizePolicy().Policy.Ignored, self.status.sizePolicy().Policy.Preferred)
        status.addWidget(self.status, 1)
        self.progress = TaskProgress()
        self.progress.set_animated(self.animate_feedback)
        self.progress.setAccessibleName(translate("Workspace", "Current task progress"))
        self.progress.setFixedSize(116, 15)
        self.progress.hide()
        status.addWidget(self.progress)
        self.cancel = self.button(translate("Workspace", "Cancel"), self.cancel_task, icon="minus", role="tool")
        self.cancel.hide()
        status.addWidget(self.cancel)
        shell.addWidget(footer)

    def theme_combo(self):
        selector = QComboBox()
        selector.setAccessibleName(translate("Workspace", "Appearance theme"))
        for value, name in (("system", translate("Workspace", "System theme")),
                            ("light", translate("Workspace", "Light theme")),
                            ("dark", translate("Workspace", "Dark theme"))):
            selector.addItem(name, value)
        selector.activated.connect(lambda index: self.set_theme(selector.itemData(index)))
        return selector

    @staticmethod
    def language_options():
        return [("system", translate("Workspace", "System language"))] + [
            (value, name) for value, (_, name) in LANGUAGES.items()]

    def change_language(self, value):
        current = preference(self.settings)
        if value != current and self.task is None and self.reports.flush():
            self.pause()
            self.settings.setValue("locale/language", value)
            self.settings.sync()
            if self.settings.status() == QSettings.Status.NoError:
                self.reload_page = (self.page_name, self.saveGeometry())
                self.close()
                return
            self.settings.setValue("locale/language", current)
            self.error(OSError(translate("Workspace", "The language preference could not be saved.")))
        self.settings_language.setCurrentIndex(self.settings_language.findData(current))
        for action, (code, _) in zip(self.language_button.menu().actions(), self.language_options(), strict=True):
            action.setChecked(code == current)

    def toggle_theme(self):
        self.set_theme("light" if self.colors is COLORS["dark"] else "dark")

    def system_theme_changed(self, _scheme):
        if self.theme == "system":
            self.set_theme("system")

    def build_workspace(self):
        page = QWidget()
        page_layout = column(page, 16, 12)
        header = QWidget()
        header_row = row(header)
        titles = QWidget()
        headings = column(titles, spacing=3)
        headings.addWidget(label(translate("Workspace", "ANALYSIS WORKSPACE"), "accent"))
        self.project_title = label(translate("Workspace", "Untitled workspace"), "title")
        self.project_title.setSizePolicy(self.project_title.sizePolicy().Policy.Ignored,
                                         self.project_title.sizePolicy().Policy.Preferred)
        headings.addWidget(self.project_title)
        self.project_detail = label(translate("Workspace", "Open a local image or video to begin."), "muted")
        headings.addWidget(self.project_detail)
        header_row.addWidget(titles, 1)
        self.import_button = self.button(translate("Workspace", "Import media"), self.import_media, icon="plus", role="primary")
        self.export_button = self.button(translate("Workspace", "Export results"), self.export, icon="download")
        header_row.addWidget(self.import_button)
        header_row.addWidget(self.export_button)
        header_row.addWidget(self.button(translate("Workspace", "Toggle inspector"), self.toggle_inspector, icon="panel", icon_only=True))
        page_layout.addWidget(header)

        self.split = QSplitter(Qt.Orientation.Horizontal)
        self.split.setChildrenCollapsible(False)
        center = QWidget()
        middle = column(center, spacing=10)
        viewer = card()
        layout = column(viewer, 1, 0)
        meta = QWidget()
        meta_row = row(meta)
        meta_row.setContentsMargins(12, 9, 12, 9)
        self.file_label = label(translate("Workspace", "Media viewer"), "section")
        self.file_label.setSizePolicy(self.file_label.sizePolicy().Policy.Ignored,
                                      self.file_label.sizePolicy().Policy.Preferred)
        self.file_info = label("", "mono")
        meta_row.addWidget(self.file_label, 1)
        meta_row.addWidget(self.file_info)
        layout.addWidget(meta)
        layout.addWidget(divider())
        surface = QWidget()
        surface_row = row(surface, 0)
        tools = QWidget()
        tools_layout = column(tools, 4, 3)
        self.tools = {}
        self.tool_group = QButtonGroup(self)
        for key, title in [
            ("pan", translate("Workspace", "Pan")), ("point", translate("Workspace", "Point")), ("distance", translate("Workspace", "Distance")),
            ("angle", translate("Workspace", "Angle")), ("area", translate("Workspace", "Polygon area")), ("region", translate("Workspace", "Rectangular region")),
            ("ratio", translate("Workspace", "Length ratio")), ("calibration", translate("Workspace", "Calibrate scale")), ("note", translate("Workspace", "Text note")),
        ]:
            button = self.button(title, lambda checked=False, tool=key: self.set_tool(tool), icon=key,
                                 role="tool", icon_only=True)
            button.setFixedSize(33, 32)
            button.setCheckable(True)
            self.tool_group.addButton(button)
            self.tools[key] = (button, title)
            tools_layout.addWidget(button)
        tools_layout.addStretch()
        tool_scroll = QScrollArea()
        tool_scroll.setWidgetResizable(True)
        tool_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        tool_scroll.setFixedWidth(50)
        tool_scroll.setWidget(tools)
        surface_row.addWidget(tool_scroll)
        self.canvas = Canvas()
        self.canvas.geometry_added.connect(self.add_measurement)
        self.canvas.zoom_changed.connect(self.show_zoom)
        self.canvas.playback_requested.connect(self.toggle_play)
        self.canvas.step_requested.connect(lambda direction: self.previous_frame() if direction < 0 else self.next_frame())
        empty = column(self.canvas, 16, 8)
        empty.addStretch()
        self.empty = QWidget()
        empty_box = column(self.empty, 4, 8)
        mark = QLabel()
        mark.setPixmap(QIcon(str(ASSETS / "visalyt-icon.svg")).pixmap(QSize(58, 58)))
        align = Qt.AlignmentFlag.AlignHCenter
        empty_box.addWidget(mark, alignment=align)
        empty_box.addWidget(label(translate("Workspace", "Open local media"), "emptyTitle"), alignment=align)
        empty_box.addWidget(label(translate("Workspace", "PNG, JPEG, MP4, MOV, AVI or MKV"), "muted"), alignment=align)
        self.empty_import = self.button(translate("Workspace", "Choose file"), self.import_media, icon="plus", role="primary")
        self.sample_button = self.button(translate("Workspace", "Open sample image"), self.open_sample, icon="media")
        empty_box.addSpacing(7)
        empty_box.addWidget(self.empty_import, alignment=align)
        empty_box.addWidget(self.sample_button, alignment=align)
        empty.addWidget(self.empty)
        empty.addStretch()
        surface_row.addWidget(self.canvas, 1)
        layout.addWidget(surface, 1)
        layout.addWidget(divider())
        transport = QWidget()
        controls = row(transport, 4)
        controls.setContentsMargins(8, 3, 8, 3)
        self.previous = self.button(translate("Workspace", "Previous frame"), self.previous_frame, icon="prev", role="tool", icon_only=True)
        self.play = self.button(translate("Workspace", "Play or pause"), self.toggle_play, icon="play", role="tool", icon_only=True)
        self.next = self.button(translate("Workspace", "Next frame"), self.next_frame, icon="next", role="tool", icon_only=True)
        for button in (self.previous, self.play, self.next):
            controls.addWidget(button)
        self.timestamp = label("—", "mono")
        controls.addWidget(self.timestamp)
        controls.addStretch()
        self.speed = QComboBox()
        self.speed.setAccessibleName(translate("Workspace", "Playback speed"))
        for rate in (0.25, 0.5, 1.0, 1.5, 2.0):
            self.speed.addItem(f"{rate:g}×", rate)
        self.speed.setCurrentIndex(2)
        self.speed.currentIndexChanged.connect(self.speed_changed)
        controls.addWidget(self.speed)
        self.zoom_out = self.button(translate("Workspace", "Zoom out"), lambda: self.canvas.zoom_by(1/1.25), icon="minus",
                                    role="tool", icon_only=True)
        self.zoom_in = self.button(translate("Workspace", "Zoom in"), lambda: self.canvas.zoom_by(1.25), icon="plus",
                                   role="tool", icon_only=True)
        self.fit_button = self.button(translate("Workspace", "Fit to view"), self.canvas.fit, icon="fit", role="tool", icon_only=True)
        self.zoom_label = label(translate("Workspace", "Fit"), "mono")
        for widget in (self.zoom_out, self.zoom_label, self.zoom_in, self.fit_button):
            controls.addWidget(widget)
        layout.addWidget(transport)
        middle.addWidget(viewer, 1)
        self.timeline = card()
        timeline_layout = column(self.timeline, 11, 6)
        timeline_layout.addWidget(label(translate("Workspace", "Timeline"), "section"))
        self.slider = TimelineSlider()
        self.slider.setRange(0, 0)
        self.slider.setTracking(False)
        self.slider.setAccessibleName(translate("Workspace", "Video timeline"))
        self.slider.sliderPressed.connect(self.pause)
        self.slider.valueChanged.connect(self.seek_to_slider)
        timeline_layout.addWidget(self.slider)
        middle.addWidget(self.timeline)
        self.split.addWidget(center)
        self.inspector = self.build_inspector()
        self.split.addWidget(self.inspector)
        self.split.setStretchFactor(0, 1)
        self.split.setStretchFactor(1, 0)
        self.split.setSizes([900, 306])
        page_layout.addWidget(self.split, 1)
        self.tools["pan"][0].setChecked(True)
        self.update_view()
        return page

    def set_theme(self, mode):
        self.theme = mode
        self.settings.setValue("theme", mode)
        dark_system = QApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark
        actual = ("dark" if dark_system else "light") if mode == "system" else mode
        self.colors = COLORS[actual]
        apply(QApplication.instance(), self.colors)
        pixmap = QIcon(str(ASSETS / f"visalyt-logo-{actual}.svg")).pixmap(QSize(155, 34))
        self.logo.setPixmap(pixmap)
        self.canvas.colors = self.colors
        self.canvas.update()
        self.media_preview.colors = self.colors
        self.media_preview.update()
        self.slider.colors = self.colors
        self.slider.update()
        self.motion.chart.colors = self.colors
        self.motion.chart.update()
        for pane in (self.compare.left, self.compare.right):
            pane.canvas.colors = self.colors
            pane.canvas.update()
        self.settings_theme.setCurrentIndex(self.settings_theme.findData(mode))
        self.theme_picker.setIcon(glyph("theme" if actual == "dark" else "moon", self.colors["muted"]))
        theme_action = (translate("Workspace", "Switch to light theme") if actual == "dark"
                        else translate("Workspace", "Switch to dark theme"))
        self.theme_picker.setAccessibleName(theme_action)
        self.theme_picker.setToolTip(theme_action)
        for button, icon in self.icons:
            color = self.colors["inverse" if button.property("role") == "primary" else "muted"]
            button.setIcon(glyph(icon, color))
        self.update_outcome_icon()
        self.update_play_icon()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not hasattr(self, "nav_buttons"):
            return
        compact = self.width() < 1100
        self.sidebar.setFixedWidth(60 if compact else 205)
        for button, title in self.nav_buttons.values():
            button.setText("" if compact else title.replace("&", "&&"))
        for widget in (self.nav_title, self.local, self.version, self.corner_mark):
            widget.setVisible(not compact)
        if hasattr(self, "import_button"):
            narrow_workspace = self.width() < 960
            self.import_button.setText("" if narrow_workspace else self.import_button.accessibleName())
            self.export_button.setText("" if narrow_workspace else self.export_button.accessibleName())

    def show_page(self, name):
        if name != "workspace":
            self.pause()
        if self.pages.currentWidget() is self.reports.page and name != "reports":
            self.reports.flush()
        self.pages.setCurrentWidget(self.page_map[name])
        self.page_name = name
        button, title = self.nav_buttons[name]
        button.setChecked(True)
        self.breadcrumb.setText(title)
        if name == "dashboard":
            self.refresh_dashboard()
        if name == "history":
            self.refresh_history()
        if name == "media":
            self.show_media_info(self.media_list.currentItem())
        if name == "ai":
            self.ai.enter_page()
        if name == "reports":
            self.reports.enter()

    def set_external_status(self, active):
        self.network_status.setText(translate("Workspace", "●  External API") if active else translate("Workspace", "●  Offline"))
        self.network_status.setProperty("role", "warn" if active else "accent")
        theme = self.network_status.style()
        theme.unpolish(self.network_status)
        theme.polish(self.network_status)

    def toggle_inspector(self):
        self.inspector.setVisible(self.inspector.isHidden())

    def message(self, text):
        self.status.setText(text)
        self.status.setToolTip(text)
        if self.task is None:
            self.dashboard.last_task.setText(text)

    def refresh_dashboard(self):
        self.dashboard.set_projects(self.store.recent_projects(), self.project_id)
        try:
            free = shutil.disk_usage(self.store.path.parent).free
            size = self.store.path.stat().st_size
            count, cached = self.preview_cache.usage()
        except OSError:
            self.dashboard.free.setText(translate("Workspace", "Storage information unavailable"))
            self.dashboard.library_size.clear()
            self.dashboard.cache_size.clear()
        else:
            self.dashboard.set_storage(free, size, count, cached)

    def refresh_history(self, *, append=False):
        if not append:
            self.history_offset = 0
        project = self.projects.get(self.project_id)
        rows = self.store.project_activity(self.project_id, self.history.filter.currentData(),
                                           self.history_offset, limit=61)
        self.history.set_rows(rows[:60], project["name"] if project else "", append, len(rows) > 60)
        self.history_offset += len(rows[:60])

    def open_history_source(self, asset_id):
        asset = next((asset for asset in self.assets if asset.id == asset_id), None)
        if asset and self.task is None:
            self.open_asset(asset)
        elif self.task is None:
            self.message(translate("Workspace", "This source is in the project trash. Restore it from the Media Library."))

    def error(self, error):
        if isinstance(error, FileNotFoundError):
            description = translate("Workspace", "The source is missing. Relink it in the Media Library.")
        elif isinstance(error, av.FFmpegError):
            description = translate("Workspace", "The media could not be decoded or the codec is unsupported.")
        elif isinstance(error, sqlite3.Error):
            description = translate("Workspace", "The library could not save or read the requested data.") + f" {error}"
        else:
            description = str(error)
        self.message(description)
        box = QMessageBox(QMessageBox.Icon.Warning, "Visalyt Lab", description, parent=self)
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.exec()

    def refresh_projects(self):
        self.projects = {project["id"]: project for project in self.store.projects()}
        selected = self.project_list.currentItem()
        key = selected.data(Qt.ItemDataRole.UserRole) if selected else self.project_id
        self.project_list.clear()
        for project in self.projects.values():
            name = project["name"]
            if project["archived"]:
                name += "  ·  " + translate("Workspace", "Archived")
            item = QListWidgetItem(name)
            item.setData(Qt.ItemDataRole.UserRole, project["id"])
            self.project_list.addItem(item)
            if project["id"] == key:
                self.project_list.setCurrentItem(item)
        if not self.projects:
            self.project_list.setToolTip(translate("Workspace", "Create a project to begin."))

    def selected_project(self):
        item = self.project_list.currentItem()
        return self.projects[item.data(Qt.ItemDataRole.UserRole)] if item else None

    def project_name(self, title, initial=""):
        name, confirmed = QInputDialog.getText(self, title, translate("Workspace", "Project name"), text=initial)
        name = name.strip()
        if not confirmed:
            return None
        if not 1 <= len(name) <= 100:
            self.error(ValueError(translate("Workspace", "Enter a project name between 1 and 100 characters.")))
            return None
        return name

    def create_project(self):
        if self.task is not None:
            return
        name = self.project_name(translate("Workspace", "New project"))
        if name is None:
            return
        try:
            project_id = self.store.create_project(name)
            self.refresh_projects()
            self.select_project(project_id)
            self.show_page("workspace")
        except sqlite3.Error as error:
            self.error(error)

    def open_project_item(self):
        project = self.selected_project()
        if project:
            self.open_project_by_id(project["id"])

    def open_project_by_id(self, project_id):
        if project_id not in self.projects or self.task is not None:
            return
        self.select_project(project_id)
        self.show_page("workspace")
        if self.assets and self.asset is None:
            self.open_asset(self.assets[-1])

    def select_project(self, project_id):
        if self.project_id != project_id:
            self.reports.flush()
            self.reader.close()
            self.clear_view()
        self.project_id = project_id
        self.store.note_project_opened(project_id)
        self.settings.setValue("project", project_id)
        self.refresh_media()

    def rename_project(self):
        project = self.selected_project()
        if not project or self.task is not None:
            return
        name = self.project_name(translate("Workspace", "Rename project"), project["name"])
        if name:
            self.edit_project(project, name, project["archived"])

    def archive_project(self):
        project = self.selected_project()
        if project and self.task is None:
            self.edit_project(project, project["name"], not project["archived"])

    def edit_project(self, project, name, archived):
        try:
            self.store.update_project(project["id"], name, archived)
            self.refresh_projects()
            self.refresh_media()
        except sqlite3.Error as error:
            self.error(error)

    def delete_project(self):
        project = self.selected_project()
        if not project or self.task is not None:
            return
        confirmation = QMessageBox(
            QMessageBox.Icon.Question, translate("Workspace", "Delete project"),
            translate("Workspace", "Permanently delete this project and its measurements? The original media will stay on disk."),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, self,
        )
        confirmation.setDefaultButton(QMessageBox.StandardButton.No)
        if confirmation.exec() != QMessageBox.StandardButton.Yes:
            return
        try:
            self.store.delete_project(project["id"])
            if self.project_id == project["id"]:
                self.project_id = None
                self.settings.remove("project")
                self.settings.remove("asset")
                self.clear_view()
            self.refresh_projects()
            self.refresh_media()
        except sqlite3.Error as error:
            self.error(error)

    def selected_media(self):
        item = self.media_list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def refresh_media(self, *, select_id=None):
        selection = self.selected_media() or self.asset
        select_id = select_id or (selection.id if selection else None)
        self.media_list.clear()
        self.assets = self.store.assets(self.project_id) if self.project_id else []
        if self.asset:
            self.asset = next((entry for entry in self.assets if entry.id == self.asset.id), self.asset)
            self.file_label.setText(self.asset.display_name)
            self.file_label.setToolTip(str(self.asset.path))
        trash_view = self.media_filter.currentData()
        entries = self.store.assets(self.project_id, trashed=True) if trash_view and self.project_id else self.assets
        project = self.projects.get(self.project_id)
        self.project_title.setText(project["name"] if project else translate("Workspace", "Untitled workspace"))
        self.project_title.setToolTip(self.project_title.text())
        self.media_project.setText(project["name"] if project else translate("Workspace", "No project selected"))
        self.project_detail.setText(translate("Workspace", "Media files: {} · Local project").format(len(self.assets))
                                    if project else translate("Workspace", "Open a local image or video to begin."))
        for asset in entries:
            item = QListWidgetItem(f"{asset.display_name}   ·   {asset.width} × {asset.height}   ·   {asset.codec.upper()}")
            item.setToolTip(str(asset.path))
            item.setData(Qt.ItemDataRole.UserRole, asset)
            self.media_list.addItem(item)
            if asset.id == select_id:
                self.media_list.setCurrentItem(item)
        self.show_media_info(self.media_list.currentItem())
        self.compare.set_assets(self.assets)
        self.ai.set_project(self.project_id)
        self.reports.set_sources(self.project_id, self.assets)
        if self.pages.currentWidget() is self.history:
            self.refresh_history()
        elif self.pages.currentWidget() is self.dashboard:
            self.refresh_dashboard()

    def show_media_info(self, item, *_):
        self.update_media_actions()
        self.media_preview.set_image(None, reset=True)
        self.media_preview.hide()
        if not item:
            self.media_status.setText(translate("Workspace", "No source selected in the project trash.")
                                      if self.media_filter.currentData() else
                                      translate("Workspace", "Import or select a source to view its details."))
            self.media_info.clear()
            return
        asset = item.data(Qt.ItemDataRole.UserRole)
        if asset.trashed_at:
            self.media_status.setText(translate("Workspace", "Moved to trash on {}").format(utc_label(asset.trashed_at)))
            self.media_info.setPlainText(f"{asset.display_name}\n\n{asset.path}\n\nSHA-256\n{asset.sha256}")
            return
        probe = self.store.asset_probe(asset.id)
        thumbnail = self.preview_cache.get(asset.sha256)
        if thumbnail is not None:
            self.media_preview.set_image(thumbnail, reset=True)
            self.media_preview.show()
        try:
            _, _, size, modified = source_state(local_source(asset.path))
        except FileNotFoundError:
            status = translate("Workspace", "Source missing. Use Relink source to locate it.")
        except (OSError, ValueError):
            status = translate("Workspace", "Source unavailable. Verify the file or relink it.")
        else:
            if probe is None:
                status = translate("Workspace", "Open the source to verify it and record its technical details.")
            elif (size, modified) != (probe["size_bytes"], probe["modified_ns"]):
                status = translate("Workspace", "File attributes changed. Open the source to verify its content.")
            else:
                status = translate("Workspace", "Last verified {}").format(utc_label(probe["verified_at"]))
        self.media_status.setText(status)
        values = [(translate("Workspace", "Source"), asset.path), ("SHA-256", asset.sha256),
                  (translate("Workspace", "Resolution"), f"{asset.width} × {asset.height}"),
                  (translate("Workspace", "Codec"), asset.codec)]
        if asset.kind == "video":
            values.append((translate("Workspace", "Duration"), self.format_time(asset.duration_us)))
            if asset.average_fps:
                values.append((translate("Workspace", "Average frame rate"), f"{asset.average_fps:.4g} fps"))
        if probe:
            values.append((translate("Workspace", "Verified file size"), QLocale().formattedDataSize(probe["size_bytes"])))
            for key, title in (
                ("container", translate("Workspace", "Container / image format")), ("engine", translate("Workspace", "Metadata reader")),
                ("video_stream", translate("Workspace", "Video stream index")), ("stream_time_base", translate("Workspace", "Stream time base")),
                ("stream_start_pts", translate("Workspace", "Stream start (PTS)")), ("stream_start_us", translate("Workspace", "Stream start (µs)")),
                ("first_decoded_us", translate("Workspace", "First decoded frame (µs from origin)")),
                ("pixel_format", translate("Workspace", "Pixel format")), ("audio_codec", translate("Workspace", "Audio codec")),
            ):
                if probe[key] is not None:
                    values.append((title, probe[key]))
        self.media_info.setPlainText("\n\n".join(f"{title}\n{value}" for title, value in values))

    def choose_media(self):
        path, _ = QFileDialog.getOpenFileName(self, translate("Workspace", "Select media"), filter=translate("Workspace",
            "Supported media (*.png *.jpeg *.jpg *.mp4 *.mov *.avi *.mkv);;All files (*)"))
        return Path(path) if path else None

    def import_media(self):
        if self.task is not None:
            return
        self.pause()
        path = self.choose_media()
        if path:
            self.import_path(path, translate("Workspace", "Untitled project"))

    def open_sample(self):
        if self.task is None:
            self.import_path(ASSETS / "sample-cyclist.jpg", translate("Workspace", "Sample image study"))

    def import_path(self, path: Path, default_name: str):
        try:
            if self.project_id is None:
                project_id = self.store.create_project(default_name)
                self.refresh_projects()
                self.select_project(project_id)
            self.open_path(path)
        except (sqlite3.Error, OSError, ValueError) as error:
            self.error(error)

    def open_media_item(self):
        asset = self.selected_media()
        if asset and not asset.trashed_at and self.task is None:
            self.open_asset(asset)

    def open_asset(self, asset: Asset):
        self.open_path(asset.path, asset)

    def relink_media(self):
        asset = self.selected_media()
        if not asset or asset.trashed_at or self.task is not None:
            return
        self.pause()
        path = self.choose_media()
        if path:
            self.open_path(path, asset, relink=True)

    def edit_media(self, duplicate=False):
        asset = self.selected_media()
        if not asset or asset.trashed_at or self.task is not None:
            return
        heading = (translate("Workspace", "Duplicate source link") if duplicate
                   else translate("Workspace", "Rename source"))
        default = translate("Workspace", "{} (copy)").format(asset.display_name) if duplicate else asset.display_name
        title, accepted = QInputDialog.getText(self, heading, translate("Workspace", "Name in the Media Library"),
                                               text=default)
        if not accepted or not title.strip():
            return
        try:
            if duplicate:
                copy = self.store.duplicate_asset(asset.id, title.strip())
                self.refresh_media(select_id=copy.id)
                self.message(translate("Workspace", "Source link duplicated. The copy starts with an empty analysis history."))
            else:
                self.store.rename_asset(asset.id, title.strip())
                self.refresh_media(select_id=asset.id)
        except (sqlite3.Error, ValueError) as error:
            self.error(error)

    def copy_source_path(self):
        asset = self.selected_media()
        if asset:
            QApplication.clipboard().setText(str(asset.path))
            self.message(translate("Workspace", "Source path copied"))

    def manage_media_trash(self, *, permanent=False):
        asset = self.selected_media()
        if not asset or self.task is not None or (permanent and not asset.trashed_at):
            return
        if permanent:
            prompt = QMessageBox.question(
                self, translate("Workspace", "Permanently delete source record"),
                translate("Workspace", "Delete “{}” and its measurements, analyses and saved report data from this project? "
                          "The original media file and exported files stay on disk.").format(asset.display_name),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No,
            )
            if prompt != QMessageBox.StandardButton.Yes:
                return
        if not self.reports.flush():
            return
        try:
            if permanent:
                self.store.delete_trashed_asset(asset.id)
            else:
                self.store.set_asset_trashed(asset.id, not asset.trashed_at)
            if self.asset and self.asset.id == asset.id:
                self.clear_view()
            self.refresh_media()
            self.message(translate("Workspace", "Source record deleted") if permanent else
                         translate("Workspace", "Source restored") if asset.trashed_at else
                         translate("Workspace", "Source moved to project trash"))
        except (sqlite3.Error, OSError, ValueError) as error:
            self.error(error)

    def open_path(self, path: Path, existing: Asset | None = None, relink=False):
        self.clear_view()
        self.show_page("workspace")
        project_id = self.project_id
        expected = existing.sha256 if existing else None

        def read_source(cancel, progress):
            candidate, preview = self.reader.open(path, project_id, cancel, progress, expected)
            if not cancel.is_set():
                try:
                    self.preview_cache.put(candidate.sha256, preview.image)
                except OSError:
                    pass
            return candidate, preview, self.reader.probe

        def loaded(result):
            candidate, preview, probe = result
            if existing:
                self.asset = self.store.update_verified_source(existing, candidate, probe, relink)
            else:
                self.asset = self.store.add_asset(candidate, probe)
            self.settings.setValue("asset", self.asset.id)
            self.refresh_media()
            self.load_annotations()
            self.motion.set_runs(self.store.runs(self.asset))
            self.show_preview(preview, reset=True)
            self.ai.refresh_source()
            self.message(translate("Workspace", "Source verified · ") + candidate.path.name)

        self.run_task(read_source, loaded, translate("Workspace", "Verifying local media…"), task_icon="media",
                      failed=(lambda error: self.recover_source(existing, path, error)) if existing else None)

    def recover_source(self, asset, attempted_path, error):
        changed = isinstance(error, SourceContentChanged)
        if not changed and not isinstance(error, FileNotFoundError):
            self.error(error)
            return
        self.show_page("media")
        for index in range(self.media_list.count()):
            item = self.media_list.item(index)
            if item.data(Qt.ItemDataRole.UserRole).id == asset.id:
                self.media_list.setCurrentItem(item)
                break
        description = (translate("Workspace", "The selected file differs from the recorded source. Find an identical copy "
                          "to keep using the existing measurements, or import the file as a separate source.")
                       if changed else translate("Workspace", "The source could not be found. Select an identical copy to reopen "
                                          "the existing source and its measurements."))
        self.message(description)
        prompt = QMessageBox(QMessageBox.Icon.Warning, translate("Workspace", "Source verification"), description, parent=self)
        prompt.setTextFormat(Qt.TextFormat.PlainText)
        relink = prompt.addButton(translate("Workspace", "Relink source…"), QMessageBox.ButtonRole.ActionRole)
        import_new = (prompt.addButton(translate("Workspace", "Import as a separate source"), QMessageBox.ButtonRole.ActionRole)
                      if changed else None)
        prompt.setDefaultButton(prompt.addButton(QMessageBox.StandardButton.Cancel))
        prompt.exec()
        chosen = prompt.clickedButton()
        if chosen is relink:
            self.relink_media()
        elif import_new is not None and chosen is import_new:
            self.open_path(attempted_path)

    def clear_view(self):
        self.pause()
        self.pending_frame = None
        self.asset = None
        self.preview = None
        self.measurements = []
        self.annotations_by_frame = {}
        self.calibrations = {}
        self.motion.set_runs([])
        self.ai.clear_frames()
        self.slider.markers = set()
        self.slider.update()
        self.tools["pan"][0].setChecked(True)
        self.set_tool("pan")
        self.settings.remove("asset")
        self.canvas.set_image(None, reset=True)
        self.update_view()

    def run_task(self, operation, completed, description=None, finalized=None, indeterminate=False,
                 commit_on_result=False, failed=None, task_icon="motion"):
        if self.task is not None:
            return
        task = Task(operation)
        self.task = task
        self.completed = completed
        self.finalized = finalized
        self.failed = failed
        self.commit_on_result = commit_on_result
        self.visible_task_feedback = bool(description)
        self.outcome_transition.stop()
        self.outcome_opacity.setOpacity(1.0)
        self.task_outcome = None
        self.active_task_icon = task_icon if description else None
        self.cue_started_at = monotonic()
        self.milestone_played = False
        if description:
            self.outcome_icon.setAccessibleName(description)
            self.outcome_icon.setToolTip(description)
            if self.task_sounds:
                self.start_cue.start(350)
        self.update_outcome_icon()
        task.signals.result.connect(self.finish_task)
        task.signals.progress.connect(self.report_task_progress)
        task.signals.progress.connect(self.dashboard.progress.setValue)
        self.dashboard.set_task(False, description or "", maximum=0 if indeterminate else 100)
        self.history.set_ready(False)
        if description:
            self.message(description)
            self.progress.start_task(undetermined=indeterminate)
            if indeterminate and not self.animate_feedback:
                self.dashboard.progress.hide()
            self.cancel.setEnabled(True)
            self.cancel.show()
        self.update_controls()
        self.pool.start(task)

    def play_task_cue(self, cue):
        if self.task_sounds:
            self.sound_player.play(cue)

    @Slot(int)
    def report_task_progress(self, value):
        self.progress.report(value)
        if (self.active_task_icon is not None and self.task_sounds and not self.progress.undetermined
                and not self.task.cancel.is_set()
                and not self.milestone_played and 50 <= value < 100
                and monotonic() - self.cue_started_at >= 2):
            self.milestone_played = True
            self.play_task_cue("progress")

    def cancel_task(self):
        if self.task is not None:
            self.start_cue.stop()
            self.task.cancel.set()
            self.cancel.setEnabled(False)
            self.message(translate("Workspace", "Cancelling…"))

    @Slot(object, object)
    def finish_task(self, result, error):
        cancelled = (isinstance(error, Cancelled)
                     or self.task.cancel.is_set() and (not self.commit_on_result or result is None))
        feedback = self.visible_task_feedback
        self.task = None
        self.start_cue.stop()
        self.active_task_icon = None
        self.update_outcome_icon()
        self.dashboard.set_task(True, "")
        self.history.set_ready(True)
        self.progress.end_task()
        self.cancel.hide()
        self.update_controls()
        if self.finalized is not None:
            try:
                self.finalized(result, error, cancelled)
            except (sqlite3.Error, OSError, ValueError) as failure:
                if not self.closing:
                    if feedback:
                        self.present_task_outcome("failed")
                    self.error(failure)
                else:
                    self.close()
                return
        if self.closing:
            self.close()
            return
        if cancelled:
            self.message(translate("Workspace", "Operation cancelled"))
            return
        if error is not None:
            self.pause()
            if feedback:
                self.present_task_outcome("failed")
            (self.failed or self.error)(error)
            return
        try:
            self.completed(result)
        except (sqlite3.Error, OSError, ValueError) as failure:
            if feedback:
                self.present_task_outcome("failed")
            self.error(failure)
        else:
            if feedback and self.task is None:
                self.present_task_outcome("completed")
        if self.pages.currentWidget() is self.dashboard:
            self.refresh_dashboard()
        elif self.pages.currentWidget() is self.history:
            self.refresh_history()

    def update_outcome_icon(self):
        if self.task_outcome is None and self.active_task_icon is None:
            self.outcome_icon.hide()
            return
        if self.task_outcome is None:
            icon = glyph(self.active_task_icon, self.colors["accent"])
        else:
            completed = self.task_outcome == "completed"
            icon = glyph("check" if completed else "warning", self.colors["accent" if completed else "warn"])
        self.outcome_icon.setPixmap(icon.pixmap(QSize(18, 18)))
        self.outcome_icon.show()

    def present_task_outcome(self, outcome):
        self.task_outcome = outcome
        message = (translate("Workspace", "Task completed") if outcome == "completed"
                   else translate("Workspace", "Task failed"))
        self.outcome_icon.setAccessibleName(message)
        self.outcome_icon.setToolTip(message)
        self.update_outcome_icon()
        self.outcome_transition.stop()
        self.outcome_opacity.setOpacity(1.0)
        if self.animate_feedback:
            self.outcome_transition.setStartValue(0.35)
            self.outcome_transition.setEndValue(1.0)
            self.outcome_transition.start()
        self.play_task_cue(outcome)

    def update_view(self):
        asset = self.asset
        self.empty.setVisible(self.preview is None)
        self.file_label.setText(asset.display_name if asset else translate("Workspace", "Media viewer"))
        self.file_label.setToolTip(str(asset.path) if asset else "")
        image = self.preview.image if self.preview else None
        self.file_info.setText(f"{image.width()} × {image.height()}  ·  {asset.codec.upper()}" if image and asset else "")
        self.timeline.setVisible(bool(asset and asset.kind == "video"))
        pos = self.preview.timestamp_us if self.preview else None
        duration = asset.duration_us if asset else None
        self.timestamp.setText(f"{self.format_time(pos)} / {self.format_time(duration)}" if pos is not None else "—")
        self.slider.blockSignals(True)
        self.slider.setRange(0, min(2_147_483_647, max((duration or 0) // 1000, 0)))
        self.slider.setValue((pos or 0) // 1000)
        self.slider.blockSignals(False)
        self.source_detail.setText(
            (translate("Workspace", "Generated sample image") if asset.path == ASSETS / "sample-cyclist.jpg" else translate("Workspace", "Linked local file"))
            if asset else translate("Workspace", "Import media to view its properties."))
        if asset:
            props = self.source_detail.text() + f"\n{asset.width} × {asset.height} · {asset.codec.upper()}"
            if asset.kind == "video":
                props += "\n" + translate("Workspace", "Duration: {}").format(self.format_time(asset.duration_us))
                if asset.average_fps:
                    props += "\n" + translate("Workspace", "Average rate reported by source: {:.3g} fps").format(asset.average_fps)
            self.source_detail.setText(props)
        self.source_hash.setText(f"SHA-256\n{asset.sha256[:32]}\n{asset.sha256[32:]}" if asset else "")
        self.source_hash.setVisible(asset is not None)
        self.update_controls()
        self.show_measurements()
        self.update_motion_view()

    def update_controls(self):
        ready = self.task is None
        self.language_button.setEnabled(ready)
        if hasattr(self, "language_save"):
            self.language_save.setEnabled(ready)
        self.update_media_actions()
        media = self.preview is not None
        self.canvas.editable = ready and not self.playing
        video = self.asset is not None and self.asset.kind == "video" and media
        for button in (self.import_button, self.empty_import, self.sample_button):
            button.setEnabled(ready)
        for button in (self.zoom_in, self.zoom_out, self.fit_button, self.overlay):
            button.setEnabled(media)
        for key, (button, _) in self.tools.items():
            button.setEnabled(media and (key == "pan" or (ready and not self.playing)))
        self.export_button.setEnabled(ready and bool(self.measurements))
        self.export_frame_button.setEnabled(ready and media)
        self.report_frame_button.setEnabled(ready and media and not self.playing)
        self.reports.sync(ready)
        self.ai_capture_button.setVisible(self.ai.page.active_config().provider_id is not None)
        self.ai_capture_button.setEnabled(self.ai.sync(ready, media and not self.playing))
        self.sharpness_button.setEnabled(ready and media and not self.playing)
        self.play.setEnabled(video and (ready or self.playing))
        self.next.setEnabled(ready and video and not self.playing)
        self.previous.setEnabled(ready and video and not self.playing and self.preview.timestamp_us > 0)
        self.speed.setVisible(video)
        for control in (self.previous, self.play, self.next, self.timestamp):
            control.setVisible(video)
        self.slider.setEnabled(video and ready and bool(self.asset.duration_us))
        self.remove_result.setEnabled(ready and not self.playing and self.results.currentItem() is not None)
        annotation = self.selected_annotation()
        self.run_motion_button.setEnabled(bool(video and ready and not self.playing and annotation
                                               and supported_methods(annotation)))
        run = self.motion.current_run()
        self.motion.repeat.setEnabled(bool(video and ready and not self.playing and run))
        self.motion.correct.setEnabled(bool(video and ready and not self.playing and run
                                            and self.sample_is_correctable(run)))
        if hasattr(self, "compare"):
            self.compare.set_busy(not ready)

    @staticmethod
    def format_time(timestamp):
        if timestamp is None:
            return "—"
        seconds, ms = divmod(max(0, timestamp // 1000), 1000)
        minutes, seconds = divmod(seconds, 60)
        return f"{minutes:02}:{seconds:02}.{ms:03}"

    def show_preview(self, preview, reset=False):
        if self.canvas.tool == "correction":
            self.tools["pan"][0].setChecked(True)
            self.set_tool("pan")
        self.preview = preview
        self.canvas.set_image(preview.image, reset=reset)
        self.update_view()

    def show_zoom(self, zoom):
        self.zoom_label.setText(translate("Workspace", "Fit") if zoom == 1 else f"{zoom:.2g}×")

    def set_tool(self, key):
        self.canvas.set_tool(key)
        title = translate("Workspace", "Correct tracked point") if key == "correction" else self.tools[key][1]
        hints = {
            "pan": translate("Workspace", "Drag the image to pan. Scroll to zoom."),
            "angle": translate("Workspace", "Choose 3 points. The second point is the vertex."),
            "area": translate("Workspace", "Mark at least 3 vertices. Right-click or press Ctrl+Enter to close the polygon."),
            "ratio": translate("Workspace", "Mark the two segments, first the numerator and then the denominator."),
            "calibration": translate("Workspace", "Mark both ends of a reference of known length in the measurement plane."),
            "note": translate("Workspace", "Place the note on the image."),
            "correction": translate("Workspace", "Mark the corrected point. The original result stays in the run history."),
        }
        self.tool_name.setText(title)
        self.tool_help.setText(hints.get(key, translate("Workspace", "Choose {} point(s) on the image.").format(TOOLS[key])))
        self.canvas.setFocus()

    def toggle_overlays(self, enabled):
        self.canvas.show_overlays = enabled
        self.canvas.update()

    def add_measurement(self, kind, points):
        if not self.asset or not self.preview or self.task is not None or self.playing:
            return
        try:
            if kind == "correction":
                self.save_track_correction(points[0])
                return
            if kind == "calibration":
                result = self.ask_calibration(points)
            elif kind == "note":
                text, ok = QInputDialog.getMultiLineText(self, translate("Workspace", "Text note"), translate("Workspace", "Note for this frame"))
                text = text.strip()
                if not ok or not text:
                    return
                if len(text) > 500:
                    raise ValueError(translate("Workspace", "Notes must contain at most 500 characters."))
                result = Measurement("note", points, 1, "note", {"text": text})
            else:
                result = measure(kind, points)
            if result is None:
                return
            self.store.add_measurement(self.asset, self.preview.timestamp_us, result)
            self.load_annotations()
            self.show_measurements()
            self.results.setCurrentRow(self.results.count() - 1)
            self.inspector_tabs.setCurrentWidget(self.measurement_tab)
            self.update_controls()
            self.message(translate("Workspace", "Annotation saved"))
        except (ValueError, sqlite3.Error) as error:
            self.message(str(error))

    def load_annotations(self):
        self.measurements = self.store.measurements(self.asset)
        self.annotations_by_frame = {}
        for annotation in self.measurements:
            self.annotations_by_frame.setdefault(annotation["timestamp_us"], []).append(annotation)
        self.slider.markers = {timestamp for timestamp in self.annotations_by_frame if timestamp is not None}
        self.slider.update()
        self.calibrations = frame_calibrations(self.measurements)

    def ask_calibration(self, points):
        reference_px = measure("distance", points).value
        dialog = QDialog(self)
        dialog.setWindowTitle(translate("Workspace", "Calibrate this frame"))
        dialog.setMinimumWidth(420)
        form = QFormLayout(dialog)
        form.addRow(wrap(translate("Workspace", "Use a known length in the same plane as the object you are measuring.")))
        length = QDoubleSpinBox()
        length.setDecimals(6)
        length.setRange(0.000001, 1e9)
        length.setValue(1)
        unit = QComboBox()
        unit.addItems(LENGTH_UNITS)
        form.addRow(translate("Workspace", "&Known length"), length)
        form.addRow(translate("Workspace", "&Unit"), unit)
        include_tolerances = QCheckBox(translate("Workspace", "Include distance tolerances"))
        form.addRow(include_tolerances)
        reference_tolerance = QDoubleSpinBox()
        reference_tolerance.setDecimals(6)
        reference_tolerance.setRange(0, 1e9)
        point_tolerance = QDoubleSpinBox()
        point_tolerance.setDecimals(3)
        point_tolerance.setRange(0, max(1, reference_px))
        point_tolerance.setSuffix(" px")
        for control in (reference_tolerance, point_tolerance):
            control.setEnabled(False)
            include_tolerances.toggled.connect(control.setEnabled)
        form.addRow(translate("Workspace", "Length tolerance in chosen unit"), reference_tolerance)
        form.addRow(translate("Workspace", "Tolerance per marked point"), point_tolerance)
        explanation = wrap(translate("Workspace", "Set the maximum length error and the radius around each marked point "
                                                    "on this frame. The range assumes a shared plane."))
        explanation.hide()
        include_tolerances.toggled.connect(explanation.setVisible)
        form.addRow(explanation)
        error_label = wrap("", "warn")
        error_label.hide()
        form.addRow(error_label)
        result = None

        def apply_calibration():
            nonlocal result
            try:
                enabled = include_tolerances.isChecked()
                result = calibrate(points, length.value(), unit.currentText(),
                                   reference_tolerance=reference_tolerance.value() if enabled else None,
                                   point_tolerance_px=point_tolerance.value() if enabled else None)
            except ValueError as error:
                error_label.setText(str(error))
                error_label.show()
                return
            dialog.accept()

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(apply_calibration)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        return result if dialog.exec() else None

    def selected_annotation(self):
        item = self.results.currentItem()
        if item is not None:
            return item.data(Qt.ItemDataRole.UserRole)
        return None

    def annotation_selected(self, *_):
        item = self.results.currentItem()
        record = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
        headline_item = item if item is not None else self.results.item(self.results.count() - 1)
        self.latest.setText(headline_item.data(Qt.ItemDataRole.UserRole + 1) if headline_item else "—")
        note = record["details"].get("text", "") if record else ""
        self.selected_note.setText(note)
        self.selected_note.setVisible(bool(note))
        uncertainty = distance_uncertainty(record, self.calibrations.get(record["timestamp_us"])) if record else None
        if uncertainty and uncertainty["status"] == "bounded":
            locale = QLocale()
            description = translate("Workspace", "Tolerance range · {} to {} {}").format(
                locale.toString(uncertainty["lower"], "g", 6), locale.toString(uncertainty["upper"], "g", 6),
                uncertainty["unit"])
        elif uncertainty:
            description = {
                "no_frame_calibration": translate("Workspace", "Distance range unavailable. Calibrate this frame first."),
                "tolerances_not_recorded": translate("Workspace", "Distance range unavailable. Add tolerances when calibrating this frame."),
                "invalid_tolerances": translate("Workspace", "Distance range unavailable. Review the recorded calibration tolerances."),
            }[uncertainty["status"]]
        else:
            description = ""
        self.selected_uncertainty.setText(description)
        self.selected_uncertainty.setVisible(bool(description))
        self.update_controls()

    def show_measurements(self):
        visible = self.annotations_by_frame.get(self.preview.timestamp_us, []) if self.preview else []
        self.canvas.overlays = visible
        self.canvas.update()
        selected = self.selected_annotation()
        self.results.blockSignals(True)
        self.results.clear()
        self.results.setVisible(bool(self.measurements))
        self.remove_result.setVisible(bool(self.measurements))
        for result in visible:
            details = physical_measurement(result, self.calibrations.get(result["timestamp_us"]))
            if result["kind"] == "point":
                x, y = result["points"][0]
                latest = f"{x:.1f}, {y:.1f} px"
            elif result["kind"] == "note":
                latest = translate("Workspace", "Text note")
            elif details:
                latest = f"{details['value']:.4g} {details['unit']}"
            else:
                latest = f"{result['value']:.4g} {result['unit']}"
            title = translate("Workspace", "Frame sharpness") if result["kind"] == "sharpness" else self.tools[result["kind"]][1]
            item = QListWidgetItem(f"{title}  ·  {latest}")
            item.setData(Qt.ItemDataRole.UserRole, result)
            item.setData(Qt.ItemDataRole.UserRole + 1, latest)
            self.results.addItem(item)
            if selected and result["id"] == selected["id"]:
                self.results.setCurrentItem(item)
        self.results.blockSignals(False)
        reference = self.calibrations.get(self.preview.timestamp_us) if self.preview else None
        self.scale_hint.setText(
            translate("Workspace", "Scale on this frame · {:.4g} px = {:.4g} {}").format(
                reference["details"]["reference_px"], reference["value"], reference["unit"])
            if reference else translate("Workspace", "Distances and areas use source pixels until this frame is calibrated."))
        self.count.setText(translate("Workspace", "{} on this frame · {} in source").format(len(visible), len(self.measurements)))
        quality = next((item for item in reversed(visible) if item["kind"] == "sharpness"), None)
        self.source_quality.setText(
            translate("Workspace", "Laplacian variance: {:.3g} at {} × {}. Compare values only at matching resolutions and settings.").format(
                quality["value"], quality["details"]["analysis_width"], quality["details"]["analysis_height"])
            if quality else translate("Workspace", "Measure indicative sharpness for the current frame."))
        self.annotation_selected()

    def remove_measurement(self):
        item = self.results.currentItem()
        if not item or not self.asset or self.playing or self.task is not None:
            return
        if QMessageBox.question(self, translate("Workspace", "Remove measurement"), translate("Workspace", "Permanently remove this measurement?"),
                                defaultButton=QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        try:
            self.store.remove_measurement(self.asset, item.data(Qt.ItemDataRole.UserRole)["id"])
            self.load_annotations()
            self.show_measurements()
            self.update_controls()
        except sqlite3.Error as error:
            self.error(error)

    def update_play_icon(self):
        self.play.setIcon(glyph("pause" if self.playing else "play", self.colors["accent"]))

    def pause(self):
        self.timer.stop()
        self.playing = False
        self.update_play_icon()
        self.update_controls()

    def toggle_play(self):
        if self.playing:
            self.pause()
        elif self.task is None and self.preview and self.preview.timestamp_us is not None:
            self.playing = True
            self.play_clock = monotonic()
            self.update_play_icon()
            self.update_controls()
            if self.pending_frame is not None:
                self.schedule_frame()
            else:
                self.run_task(lambda *_: self.reader.frame(), self.buffer_frame)

    def buffer_frame(self, preview):
        if preview is None:
            self.pause()
            self.message(translate("Workspace", "End of video"))
            return
        self.pending_frame = preview
        if self.playing:
            self.schedule_frame()

    def schedule_frame(self):
        delta = max(0, self.pending_frame.timestamp_us - self.preview.timestamp_us) / 1_000_000
        remaining = delta / float(self.speed.currentData()) - (monotonic() - self.play_clock)
        self.timer.start(min(2_147_483_647, max(0, round(remaining * 1000))))

    def speed_changed(self, *_):
        if self.playing and self.pending_frame is not None:
            self.schedule_frame()

    def present_frame(self):
        if not self.playing or self.pending_frame is None:
            return
        preview = self.pending_frame
        self.pending_frame = None
        self.show_preview(preview)
        self.play_clock = monotonic()
        self.run_task(lambda *_: self.reader.frame(), self.buffer_frame)

    def frame_ready(self, preview):
        if preview:
            self.show_preview(preview)
        else:
            self.message(translate("Workspace", "No further frame"))
            self.update_view()

    def next_frame(self):
        if not self.next.isEnabled():
            return
        if self.pending_frame is not None:
            preview = self.pending_frame
            self.pending_frame = None
            self.frame_ready(preview)
        else:
            self.run_task(lambda *_: self.reader.frame(), self.frame_ready)

    def previous_frame(self):
        if self.previous.isEnabled():
            self.pending_frame = None
            timestamp = self.preview.timestamp_us
            self.run_task(lambda *_: self.reader.frame(timestamp, previous=True), self.frame_ready)

    def seek_to_slider(self, value):
        self.seek_timestamp(value * 1000)

    def seek_timestamp(self, timestamp):
        if self.task is None and self.preview and self.preview.timestamp_us is not None:
            self.pause()
            self.pending_frame = None
            self.run_task(lambda *_: self.reader.frame(timestamp), self.frame_ready)

    def check_destination(self, target):
        target = target.resolve()
        originals = self.store.source_paths()
        for protected in (self.store.path, ASSETS / "sample-cyclist.jpg", *originals):
            if target == protected.resolve() or (target.exists() and protected.exists() and target.samefile(protected)):
                raise ValueError(translate("Workspace", "Choose a destination outside the library and its source files."))
        return target

    def export(self):
        if self.task is not None or not self.asset or not self.measurements:
            return
        self.pause()
        dialog = QFileDialog(self, translate("Workspace", "Export results"))
        dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
        dialog.setOption(QFileDialog.Option.DontUseNativeDialog)
        filters = {"JSON (*.json)": "json", "CSV (*.csv)": "csv"}
        dialog.setNameFilters(list(filters))
        dialog.setDefaultSuffix("json")
        dialog.filterSelected.connect(lambda selected: dialog.setDefaultSuffix(filters[selected]))
        dialog.selectFile("measurements")
        if not dialog.exec():
            return
        try:
            kind = filters[dialog.selectedNameFilter()]
            target = self.check_destination(Path(dialog.selectedFiles()[0]))
            if target.suffix.casefold() != f".{kind}":
                raise ValueError(translate("Workspace", "The filename extension must match the selected export format."))
            asset, rows = self.asset, list(self.measurements)
            runs = self.store.runs(asset)
            self.reports.publish(asset, target, kind, {"annotation_count": len(rows),
                                 "classical_run_ids": [run["id"] for run in runs]},
                                 lambda _: results_bytes(asset, rows, kind, runs))
        except (OSError, sqlite3.Error, ValueError) as error:
            self.error(error)

    def backup(self):
        if self.task is not None:
            return
        path, _ = QFileDialog.getSaveFileName(self, translate("Workspace", "Back up library"), "visalyt-backup.sqlite3",
                                              "SQLite (*.sqlite3)")
        if not path:
            return
        try:
            target = self.check_destination(Path(path))
            store = self.store

            def copy(cancel, _):
                store.backup(target, cancel)
                return target

            self.run_task(copy, lambda _: self.message(translate("Workspace", "Backup saved · ") + target.name),
                          translate("Workspace", "Backing up the project library…"), indeterminate=True, commit_on_result=True)
        except (OSError, sqlite3.Error, ValueError) as error:
            self.error(error)

    def restore_library(self):
        if self.task is not None:
            return
        filename, _ = QFileDialog.getOpenFileName(self, translate("Workspace", "Restore project library"),
                                                  filter=translate("Workspace", "SQLite backups (*.sqlite3 *.db);;All files (*)"))
        if not filename:
            return
        choice = QMessageBox.question(
            self, translate("Workspace", "Restore project library"),
            translate("Workspace", "Replace the current library with this backup? A recovery copy of the current library is saved first. "
               "Original media stays in its current location."),
            defaultButton=QMessageBox.StandardButton.No,
        )
        if choice != QMessageBox.StandardButton.Yes or not self.reports.flush():
            return
        self.pause()
        self.run_task(lambda cancel, _: self.store.restore(Path(filename), cancel), self.finish_restore,
                      translate("Workspace", "Validating and restoring the backup…"), indeterminate=True, commit_on_result=True)

    def finish_restore(self, recovery):
        self.reader.close()
        self.project_id = None
        self.settings.remove("project")
        self.settings.remove("asset")
        self.reports.set_sources(None, [])
        self.ai.set_project(None)
        self.clear_view()
        self.store.interrupt_runs()
        self.refresh_projects()
        self.refresh_media()
        self.show_page("projects")
        self.message(translate("Workspace", "Library restored. Recovery copy: ") + str(recovery))

    def check_sharpness(self):
        if not self.sharpness_button.isEnabled():
            return
        asset, preview = self.asset, self.preview

        def saved(quality):
            self.store.add_measurement(asset, preview.timestamp_us, quality)
            self.load_annotations()
            self.show_measurements()
            self.message(translate("Workspace", "Frame quality result saved"))

        self.run_task(lambda *_: measure_sharpness(preview.image), saved,
                      translate("Workspace", "Measuring frame sharpness…"), indeterminate=True)

    def export_frame(self):
        if not self.export_frame_button.isEnabled():
            return
        self.pause()
        path, _ = QFileDialog.getSaveFileName(self, translate("Workspace", "Export annotated frame"), "evidence.png", "PNG (*.png)")
        if not path:
            return
        try:
            target = self.check_destination(Path(path))
            if target.suffix.casefold() != ".png":
                raise ValueError(translate("Workspace", "Use the .png extension for a frame export."))
        except (OSError, sqlite3.Error, ValueError) as error:
            self.error(error)
            return
        canvas = self.canvas
        snapshot = (self.preview.image, canvas.overlays, canvas.motion_sample, canvas.trajectory,
                    canvas.correction, canvas.motion_region)
        try:
            run = self.motion.current_run()
            manifest = {"timestamp_us": self.preview.timestamp_us,
                        "annotation_ids": [row["id"] for row in canvas.overlays],
                        "motion_run_id": run["id"] if run and canvas.motion_sample else None}
            self.reports.publish(self.asset, target, "png", manifest,
                                 lambda _: annotated_frame(*snapshot))
        except (OSError, sqlite3.Error, ValueError) as error:
            self.error(error)

    def closeEvent(self, event):
        self.pause()
        if self.task is not None:
            self.closing = True
            self.cancel_task()
            event.ignore()
            return
        self.pool.waitForDone()
        self.sound_player.stop()
        self.reports.flush()
        self.reader.close()
        self.settings.sync()
        super().closeEvent(event)

    def start_motion(self):
        seed = self.selected_annotation()
        if not self.run_motion_button.isEnabled() or seed is None:
            return
        try:
            dialog = MotionDialog(seed, self.asset.duration_us, self.store, self)
            if dialog.exec():
                self.execute_motion(*dialog.settings_for_run())
        except (ValueError, sqlite3.Error) as error:
            self.error(error)

    def repeat_motion(self):
        run = self.motion.current_run()
        if self.motion.repeat.isEnabled() and run:
            try:
                self.execute_motion(run["method"], run["params"])
            except (ValueError, sqlite3.Error) as error:
                self.error(error)

    def execute_motion(self, method, params):
        if self.task is not None or self.asset is None:
            return
        self.pause()
        asset = self.asset
        run_id = self.store.begin_run(asset, method, params)
        self.motion.set_runs(self.store.runs(asset), run_id)
        self.inspector_tabs.setCurrentWidget(self.motion_tab)

        def finished(result, error, cancelled):
            if cancelled:
                self.store.finish_run(run_id, "cancelled")
            elif error is not None:
                message = str(error) if isinstance(error, ValueError) else translate("Workspace", "The analysis could not process the video.")
                self.store.finish_run(run_id, "failed", message=message)
            else:
                self.store.finish_run(run_id, "completed", result)
            if not self.closing:
                self.motion.set_runs(self.store.runs(asset), run_id)

        self.run_task(lambda cancel, progress: calculate_motion(asset, method, params, cancel, progress),
                      lambda _: self.message(translate("Workspace", "Motion analysis saved")), translate("Workspace", "Analyzing local video…"), finished)

    def sample_is_correctable(self, run):
        return (self.preview is not None and run["method"] == "lucas_kanade"
                and run["result"] is not None
                and any(sample["timestamp_us"] == self.preview.timestamp_us for sample in run["result"]["samples"]))

    def begin_track_correction(self):
        if not self.motion.correct.isEnabled():
            return
        self.correction_target = self.motion.current_run()["id"], self.preview.timestamp_us
        self.inspector_tabs.setCurrentWidget(self.setup_tab)
        self.set_tool("correction")
        self.message(translate("Workspace", "Click the corrected point on the current frame."))

    def save_track_correction(self, point):
        run_id, timestamp = self.correction_target
        if self.preview.timestamp_us != timestamp:
            raise ValueError(translate("Workspace", "Return to the original frame to correct the tracked point."))
        self.store.add_correction(self.asset, run_id, timestamp, point)
        self.tools["pan"][0].setChecked(True)
        self.set_tool("pan")
        self.motion.set_runs(self.store.runs(self.asset), run_id)
        self.inspector_tabs.setCurrentWidget(self.motion_tab)
        self.message(translate("Workspace", "Manual correction saved"))

    def update_motion_view(self):
        timestamp = self.preview.timestamp_us if self.preview else None
        sample, correction = self.motion.show_frame(timestamp)
        run = self.motion.current_run()
        self.canvas.motion_sample = sample
        self.canvas.correction = correction
        self.canvas.motion_region = run["params"]["seed_points"] if run else None
        self.canvas.trajectory = (
            [value.get("point") for value in self.motion.chart.samples if value["timestamp_us"] <= timestamp]
            if sample else [])
        self.slider.interval = (run["params"]["start_us"], run["params"]["end_us"]) if run else None
        self.slider.update()
        self.canvas.update()
        self.update_controls()

    def build_inspector(self):
        inner = card()
        inner.setMinimumWidth(255)
        inner.setMaximumWidth(420)
        layout = column(inner, 7, 8)
        heading = label(translate("Workspace", "Analysis inspector"), "section")
        heading.setContentsMargins(8, 4, 0, 0)
        layout.addWidget(heading)
        self.inspector_tabs = QTabWidget()
        self.inspector_tabs.setDocumentMode(True)
        setup = QWidget()
        ins = column(setup, 12, 9)
        ins.addWidget(divider())
        ins.addWidget(label(translate("Workspace", "ACTIVE TOOL"), "caption"))
        self.tool_name = label(translate("Workspace", "Pan"), "accent")
        ins.addWidget(self.tool_name)
        self.tool_help = wrap(translate("Workspace", "Drag the image to pan. Scroll to zoom."))
        ins.addWidget(self.tool_help)
        self.overlay = QCheckBox(translate("Workspace", "Show overlays"))
        self.overlay.setChecked(True)
        self.overlay.toggled.connect(self.toggle_overlays)
        ins.addWidget(self.overlay)
        ins.addWidget(divider())
        ins.addWidget(wrap(translate("Workspace", "To analyze motion, mark a point or region on a video frame, then select it in Results.")))
        ins.addStretch(1)
        self.setup_tab = self.add_inspector_tab(setup, translate("Workspace", "Setup"))

        measurements = QWidget()
        m = column(measurements, 12, 8)
        m.addWidget(label(translate("Workspace", "Measurements"), "section"))
        self.latest = label("—", "big")
        m.addWidget(self.latest)
        self.count = wrap(translate("Workspace", "Measurements on the current frame"))
        m.addWidget(self.count)
        m.addWidget(divider())
        self.scale_hint = wrap("", "warn")
        m.addWidget(self.scale_hint)
        self.results = QListWidget()
        self.results.setAccessibleName(translate("Workspace", "Measurements on the current frame"))
        self.results.setFixedHeight(95)
        m.addWidget(self.results)
        self.selected_note = wrap("")
        self.selected_note.hide()
        m.addWidget(self.selected_note)
        self.selected_uncertainty = wrap("", "muted")
        self.selected_uncertainty.hide()
        m.addWidget(self.selected_uncertainty)
        self.run_motion_button = self.button(translate("Workspace", "Run motion analysis"), self.start_motion, icon="motion", role="primary")
        m.addWidget(self.run_motion_button)
        self.remove_result = self.button(translate("Workspace", "Remove selected annotation"), self.remove_measurement, icon="trash")
        self.remove_result.setEnabled(False)
        m.addWidget(self.remove_result)
        m.addStretch(1)
        self.results.currentItemChanged.connect(self.annotation_selected)
        self.measurement_tab = self.add_inspector_tab(measurements, translate("Workspace", "Results"))

        self.motion = MotionPanel()
        self.motion.repeat_requested.connect(self.repeat_motion)
        self.motion.correct_requested.connect(self.begin_track_correction)
        self.motion.chart.seek_requested.connect(self.seek_timestamp)
        self.motion.run_changed.connect(self.update_motion_view)
        self.motion_tab = self.add_inspector_tab(self.motion, translate("Workspace", "Motion"))

        source = QWidget()
        evidence = column(source, 12, 8)
        evidence.addWidget(label(translate("Workspace", "Source"), "section"))
        self.source_detail = wrap(translate("Workspace", "Import media to view its properties."))
        evidence.addWidget(self.source_detail)
        self.source_hash = wrap("", "mono")
        self.source_hash.setSizePolicy(self.source_hash.sizePolicy().Policy.Ignored,
                                      self.source_hash.sizePolicy().Policy.Preferred)
        self.source_hash.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        evidence.addWidget(self.source_hash)
        self.source_quality = wrap("")
        evidence.addWidget(self.source_quality)
        self.sharpness_button = self.button(translate("Workspace", "Measure frame sharpness"), self.check_sharpness, icon="calibration")
        evidence.addWidget(self.sharpness_button)
        self.export_frame_button = self.button(translate("Workspace", "Export annotated PNG"), self.export_frame, icon="download")
        evidence.addWidget(self.export_frame_button)
        self.report_frame_button = self.button(translate("Workspace", "Capture evidence for report"), self.reports.capture_workspace,
                                               icon="report")
        evidence.addWidget(self.report_frame_button)
        self.ai_capture_button = self.button(translate("Workspace", "Add frame for AI review"), self.ai.capture, icon="ai")
        evidence.addWidget(self.ai_capture_button)
        evidence.addStretch(1)
        self.add_inspector_tab(source, translate("Workspace", "Source"))
        layout.addWidget(self.inspector_tabs, 1)
        return inner

    def add_inspector_tab(self, content, title):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(content)
        self.inspector_tabs.addTab(scroll, title)
        return scroll

    def page_header(self, title, description):
        widget = QWidget()
        layout = column(widget, 22, 13)
        layout.addWidget(label(title, "title"))
        layout.addWidget(wrap(description))
        return widget, layout

    def build_projects(self):
        page, layout = self.page_header(translate("Workspace", "Projects"), translate("Workspace", "Create or reopen a local analysis project."))
        actions = QWidget()
        buttons = row(actions)
        buttons.addWidget(self.button(translate("Workspace", "New project"), self.create_project, icon="plus", role="primary"))
        buttons.addWidget(self.button(translate("Workspace", "Open"), self.open_project_item, icon="folder"))
        buttons.addWidget(self.button(translate("Workspace", "Rename"), self.rename_project, icon="edit"))
        buttons.addWidget(self.button(translate("Workspace", "Archive / restore"), self.archive_project, icon="archive"))
        buttons.addWidget(self.button(translate("Workspace", "Delete"), self.delete_project, icon="trash"))
        buttons.addStretch()
        layout.addWidget(actions)
        self.project_list = QListWidget()
        self.project_list.setAccessibleName(translate("Workspace", "Projects"))
        self.project_list.itemActivated.connect(lambda _: self.open_project_item())
        layout.addWidget(self.project_list, 1)
        return page

    def build_media(self):
        page, layout = self.page_header(translate("Workspace", "Media Library"), translate("Workspace", "Review sources linked to the current project."))
        self.media_project = label("", "accent")
        layout.addWidget(self.media_project)
        actions = QWidget()
        buttons = row(actions)
        buttons.addWidget(self.button(translate("Workspace", "Import media"), self.import_media, icon="plus", role="primary"))
        self.media_open = self.button(translate("Workspace", "Open source"), self.open_media_item, icon="workspace")
        buttons.addWidget(self.media_open)
        self.media_actions = self.button(translate("Workspace", "Source actions"), lambda: None, icon="more")
        actions_menu = QMenu(self.media_actions)
        self.media_actions.setMenu(actions_menu)
        active = (
            (translate("Workspace", "Rename source"), "edit", self.edit_media),
            (translate("Workspace", "Duplicate source link"), "copy", lambda: self.edit_media(duplicate=True)),
            (translate("Workspace", "Relink source"), "link", self.relink_media),
            (translate("Workspace", "Move to project trash"), "trash", self.manage_media_trash),
        )
        trash = (
            (translate("Workspace", "Restore source"), "restore", self.manage_media_trash),
            (translate("Workspace", "Delete permanently"), "trash", lambda: self.manage_media_trash(permanent=True)),
        )
        self.media_active_actions = []
        self.media_trash_actions = []
        for definitions, group in ((active, self.media_active_actions), (trash, self.media_trash_actions)):
            for title, icon, handler in definitions:
                action = actions_menu.addAction(title)
                action.triggered.connect(lambda checked=False, callback=handler: callback())
                self.icons.append((action, icon))
                group.append(action)
        path_action = actions_menu.addAction(translate("Workspace", "Copy source path"))
        path_action.triggered.connect(self.copy_source_path)
        self.icons.append((path_action, "copy"))
        buttons.addWidget(self.media_actions)
        buttons.addStretch()
        self.media_filter = QComboBox()
        self.media_filter.setAccessibleName(translate("Workspace", "Media Library view"))
        self.media_filter.addItem(translate("Workspace", "Active sources"), False)
        self.media_filter.addItem(translate("Workspace", "Project trash"), True)
        self.media_filter.activated.connect(lambda _: self.refresh_media())
        buttons.addWidget(self.media_filter)
        layout.addWidget(actions)
        self.media_list = QListWidget()
        self.media_list.setAccessibleName(translate("Workspace", "Project media"))
        self.media_list.itemActivated.connect(lambda _: self.open_media_item())
        split = QSplitter()
        split.setChildrenCollapsible(False)
        split.addWidget(self.media_list)
        details = card()
        body = column(details, 12)
        self.media_status = wrap("", "accent")
        body.addWidget(self.media_status)
        self.media_preview = Canvas()
        self.media_preview.setAccessibleName(translate("Workspace", "Cached source thumbnail"))
        self.media_preview.setMinimumSize(140, 110)
        self.media_preview.setMaximumHeight(230)
        self.media_preview.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.media_preview.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        body.addWidget(self.media_preview, 1)
        self.media_info = QPlainTextEdit()
        self.media_info.setReadOnly(True)
        self.media_info.setAccessibleName(translate("Workspace", "Source technical details"))
        body.addWidget(self.media_info, 1)
        split.addWidget(details)
        split.setSizes([375, 675])
        layout.addWidget(split, 1)
        self.media_list.currentItemChanged.connect(self.show_media_info)
        self.update_media_actions()
        return page

    def update_media_actions(self):
        if not hasattr(self, "media_list"):
            return
        asset = self.selected_media()
        ready = self.task is None and asset is not None
        trash_view = bool(self.media_filter.currentData())
        self.media_open.setEnabled(ready and not trash_view)
        self.media_actions.setEnabled(ready)
        for action in self.media_active_actions:
            action.setVisible(not trash_view)
        for action in self.media_trash_actions:
            action.setVisible(trash_view)

    def build_compare(self):
        self.compare = ComparePage()
        self.compare.load_requested.connect(self.load_comparison)
        self.compare.derived_requested.connect(self.derive_comparison)
        return self.compare

    def load_comparison(self):
        if self.task is not None or not self.compare.load.isEnabled():
            return
        requests = [pane.request() for pane in (self.compare.left, self.compare.right)]
        self.compare.changed()

        def show(pair):
            self.compare.show_pair(pair, [self.store.measurements(asset) for asset, _ in pair])
            self.message(translate("Workspace", "Comparison frames loaded"))

        self.run_task(lambda cancel, progress: open_pair(requests, cancel, progress), show,
                      translate("Workspace", "Verifying comparison sources…"), task_icon="compare")

    def derive_comparison(self, mode):
        if self.task is not None or len(self.compare.pair) != 2:
            return
        left, right = [item[1].image for item in self.compare.pair]
        if mode == "overlay":
            self.run_task(lambda *_: blend(left, right), lambda image: self.compare.show_derived(
                image, translate("Workspace", "Overlay · 50% opacity"), translate("Workspace", "Align the frames by selecting comparable sources and times.")))
            return
        dialog = QMessageBox(QMessageBox.Icon.Question, translate("Workspace", "Compare aligned frames"),
                             translate("Workspace", "Are the frames aligned and comparable? Lighting and camera changes affect pixel difference."),
                             QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, self)
        dialog.setDefaultButton(QMessageBox.StandardButton.No)
        if dialog.exec() != QMessageBox.StandardButton.Yes:
            self.compare.mode.setCurrentIndex(0)
            return
        self.run_task(lambda *_: pixel_difference(left, right), lambda result: self.compare.show_derived(
            result[0], translate("Workspace", "Absolute pixel difference"),
            translate("Workspace", "Mean channel difference: {:.2f} out of 255.").format(result[1])),
            translate("Workspace", "Comparing aligned frames…"), indeterminate=True, task_icon="compare")

    def build_settings(self):
        page, layout = self.page_header(translate("Workspace", "Settings"),
                                        translate("Workspace", "Appearance, task feedback, and local project storage."))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        settings_body = QWidget()
        settings_layout = column(settings_body)
        scroll.setWidget(settings_body)
        settings = card()
        content = column(settings, 15, 10)
        content.addWidget(label(translate("Workspace", "Appearance"), "section"))
        self.settings_theme = self.theme_combo()
        content.addWidget(self.settings_theme, alignment=Qt.AlignmentFlag.AlignLeft)
        content.addWidget(divider())
        content.addWidget(label(translate("Workspace", "Language"), "section"))
        language_controls = QWidget()
        language_row = row(language_controls)
        self.settings_language = QComboBox()
        self.settings_language.setAccessibleName(translate("Workspace", "Interface language"))
        for value, title in self.language_options():
            self.settings_language.addItem(title, value)
        self.settings_language.setCurrentIndex(self.settings_language.findData(preference(self.settings)))
        language_row.addWidget(self.settings_language)
        self.language_save = self.button(translate("Workspace", "Save language"),
                                         lambda: self.change_language(self.settings_language.currentData()), icon="save")
        language_row.addWidget(self.language_save)
        language_row.addStretch()
        content.addWidget(language_controls)
        content.addWidget(divider())
        content.addWidget(label(translate("Workspace", "Task feedback"), "section"))
        animations = QCheckBox(translate("Workspace", "Animate task feedback"))
        animations.setChecked(self.animate_feedback)
        animations.toggled.connect(self.set_task_animations)
        content.addWidget(animations)
        sounds = QCheckBox(translate("Workspace", "Play task sounds"))
        sounds.setChecked(self.task_sounds)
        sounds.toggled.connect(self.set_task_sounds)
        content.addWidget(sounds)
        preview_sounds = self.button(translate("Workspace", "Preview sounds…"), lambda: None, icon="sound")
        preview_menu = QMenu(preview_sounds)
        for cue, title in (
            ("started", translate("Workspace", "Task started")), ("progress", translate("Workspace", "Progress milestone")),
            ("completed", translate("Workspace", "Task completed")), ("failed", translate("Workspace", "Task failed")),
        ):
            preview_menu.addAction(title).triggered.connect(
                lambda checked=False, event=cue: self.sound_player.play(event))
        preview_sounds.setMenu(preview_menu)
        content.addWidget(preview_sounds, alignment=Qt.AlignmentFlag.AlignLeft)
        content.addWidget(divider())
        content.addWidget(label(translate("Workspace", "Project library"), "section"))
        path = wrap(str(self.store.path), "mono")
        path.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        content.addWidget(path)
        content.addWidget(wrap(translate("Workspace", "The backup contains project data and measurements. Media files are linked separately.")))
        content.addWidget(self.button(translate("Workspace", "Back up library"), self.backup, icon="download"),
                          alignment=Qt.AlignmentFlag.AlignLeft)
        content.addWidget(self.button(translate("Workspace", "Restore from backup"), self.restore_library, icon="restore"),
                          alignment=Qt.AlignmentFlag.AlignLeft)
        content.addWidget(divider())
        content.addWidget(label(translate("Workspace", "Preview cache"), "section"))
        content.addWidget(wrap(translate("Workspace", "Clearing cached thumbnails preserves source files, measurements and history. "
                                  "Thumbnails are recreated when you open a source.")))
        content.addWidget(self.button(translate("Workspace", "Clear preview cache"), self.clear_preview_cache, icon="trash"),
                          alignment=Qt.AlignmentFlag.AlignLeft)
        settings_layout.addWidget(settings)
        settings_layout.addStretch()
        layout.addWidget(scroll, 1)
        return page

    def set_task_animations(self, enabled):
        self.animate_feedback = enabled
        self.settings.setValue("feedback/animations", enabled)
        self.progress.set_animated(enabled)
        if self.progress.active and self.progress.undetermined:
            self.dashboard.progress.setVisible(enabled)
        if not enabled:
            self.outcome_transition.stop()
            self.outcome_opacity.setOpacity(1.0)

    def set_task_sounds(self, enabled):
        self.task_sounds = enabled
        self.settings.setValue("feedback/sounds", enabled)
        if not enabled:
            self.start_cue.stop()
            self.sound_player.stop()

    def clear_preview_cache(self):
        def cleared(count):
            self.show_media_info(self.media_list.currentItem())
            self.message(translate("Workspace", "Cleared {} cached thumbnail(s)").format(count))

        self.run_task(lambda *_: self.preview_cache.clear(), cleared, translate("Workspace", "Clearing preview cache…"),
                      indeterminate=True, commit_on_result=True)


def main() -> int:
    if sys.platform == "win32":
        import ctypes

        set_app_id = ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID
        set_app_id.argtypes = [ctypes.c_wchar_p]
        set_app_id.restype = ctypes.c_long
        set_app_id("INformigados.VisalytLab")
    app = QApplication(sys.argv)
    app.setApplicationName("Visalyt Lab")
    app.setWindowIcon(QIcon(str(ASSETS / "visalyt-icon.ico")))
    app.setOrganizationName("INformigados")
    app.setApplicationVersion(__version__)
    app.setStyle("Fusion")
    app.setFont(QFont("Segoe UI", 10) if sys.platform == "win32"
                else QFontDatabase.systemFont(QFontDatabase.SystemFont.GeneralFont))
    if sys.platform.startswith("linux"):
        app.setDesktopFileName("io.github.informigados.VisalytLab")
    settings = QSettings()
    translators = install_language(app, preference(settings))
    data_dir = Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppLocalDataLocation))
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
        lock = QLockFile(str(data_dir / "library.lock"))
        lock.setStaleLockTime(0)
        if not lock.tryLock(0):
            raise OSError(translate("Workspace", "The project library is open in another Visalyt Lab window or is unavailable."))
        store = Store(data_dir / "library.sqlite3")
        store.interrupt_runs()
    except (OSError, sqlite3.Error, ValueError) as error:
        box = QMessageBox(QMessageBox.Icon.Critical, "Visalyt Lab", str(error))
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.exec()
        return 1
    with fault_log(data_dir):
        reopen = None
        while True:
            try:
                window = Window(store, settings)
            except (OSError, sqlite3.Error, ValueError) as error:
                box = QMessageBox(QMessageBox.Icon.Critical, "Visalyt Lab", str(error))
                box.setTextFormat(Qt.TextFormat.PlainText)
                box.exec()
                return 1
            window.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            if reopen:
                page, geometry = reopen
                window.restoreGeometry(geometry)
                window.show_page(page)
            window.show()
            result = app.exec()
            reopen = window.reload_page
            if reopen is None:
                return result
            for translator in translators:
                app.removeTranslator(translator)
                translator.deleteLater()
            translators = install_language(app, preference(settings))
