import json

from PySide6.QtCore import QCoreApplication, QLocale, Qt, Signal
from PySide6.QtWidgets import (QComboBox, QFrame, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                               QPlainTextEdit, QProgressBar, QPushButton, QSplitter, QVBoxLayout, QWidget)

from .theme import action_icon
from .motion_formula import FORMULA_REASONS, condition_outcome, condition_threshold

translate = QCoreApplication.translate


def label(text="", role="", wrap=False):
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setWordWrap(wrap)
    if role:
        widget.setProperty("role", role)
    return widget


def column(parent, margin=0):
    layout = QVBoxLayout(parent)
    layout.setContentsMargins(margin, margin, margin, margin)
    layout.setSpacing(9)
    return layout


def panel():
    widget = QFrame()
    widget.setProperty("role", "card")
    return widget


def button(text, primary=False, *, icon):
    widget = QPushButton(text)
    if primary:
        widget.setProperty("role", "primary")
    return action_icon(widget, icon)


def utc_label(timestamp):
    if not timestamp:
        return "—"
    return timestamp[:19].replace("T", " ") + " UTC"


class Dashboard(QWidget):
    new_project = Signal()
    open_project = Signal(str)
    show_projects = Signal()

    def __init__(self):
        super().__init__()
        layout = column(self, 16)
        header = QHBoxLayout()
        header.addWidget(label(translate("LibraryPages", "Dashboard"), "title"), 1)
        self.new = button(translate("LibraryPages", "New project"), True, icon="plus")
        self.new.clicked.connect(self.new_project)
        header.addWidget(self.new)
        layout.addLayout(header)

        body = QSplitter()
        body.setChildrenCollapsible(False)
        project_card = panel()
        projects = column(project_card, 14)
        projects.addWidget(label(translate("LibraryPages", "Recent projects"), "section"))
        self.recent = QListWidget()
        self.recent.setAccessibleName(translate("LibraryPages", "Recently opened projects"))
        self.recent.itemActivated.connect(self.open_selected)
        self.recent.currentItemChanged.connect(lambda current, _: self.open_button.setEnabled(
            self.ready and current is not None))
        projects.addWidget(self.recent, 1)
        self.empty = label(translate("LibraryPages", "Create a project or open an existing one to start an analysis."), "muted", True)
        projects.addWidget(self.empty)
        actions = QHBoxLayout()
        self.open_button = button(translate("LibraryPages", "Open selected project"), icon="folder")
        self.open_button.clicked.connect(lambda: self.open_selected(self.recent.currentItem()))
        projects_button = button(translate("LibraryPages", "Browse all projects"), icon="folder")
        projects_button.clicked.connect(self.show_projects)
        actions.addWidget(self.open_button)
        actions.addWidget(projects_button)
        actions.addStretch(1)
        projects.addLayout(actions)
        body.addWidget(project_card)

        status = QWidget()
        rail = column(status)
        storage_card = panel()
        storage = column(storage_card, 14)
        storage.addWidget(label(translate("LibraryPages", "Local storage"), "section"))
        self.free = label("", "big")
        storage.addWidget(self.free)
        self.library_size = label("", "muted", True)
        self.cache_size = label("", "muted", True)
        storage.addWidget(self.library_size)
        storage.addWidget(self.cache_size)
        rail.addWidget(storage_card)
        task_card = panel()
        tasks = column(task_card, 14)
        tasks.addWidget(label(translate("LibraryPages", "Tasks"), "section"))
        self.task = label(translate("LibraryPages", "No task running"), "accent", True)
        tasks.addWidget(self.task)
        self.progress = QProgressBar()
        self.progress.setAccessibleName(translate("LibraryPages", "Current task progress"))
        tasks.addWidget(self.progress)
        self.progress.hide()
        self.last_task = label("", "muted", True)
        tasks.addWidget(self.last_task)
        rail.addWidget(task_card)
        rail.addStretch(1)
        body.addWidget(status)
        body.setStretchFactor(0, 2)
        body.setStretchFactor(1, 1)
        body.setSizes([720, 345])
        layout.addWidget(body, 1)
        self.ready = True
        self.open_button.setEnabled(False)

    def open_selected(self, item):
        if self.ready and item:
            self.open_project.emit(item.data(Qt.ItemDataRole.UserRole))

    def set_projects(self, projects, selected):
        self.recent.clear()
        for project in projects:
            date = utc_label(project["recent_at"])
            caption = translate("LibraryPages", "{} media file(s)  ·  {}").format(project["sources"], date)
            item = QListWidgetItem(f"{project['name']}\n{caption}")
            item.setData(Qt.ItemDataRole.UserRole, project["id"])
            self.recent.addItem(item)
            if project["id"] == selected:
                self.recent.setCurrentItem(item)
        if projects and self.recent.currentItem() is None:
            self.recent.setCurrentRow(0)
        self.recent.setVisible(bool(projects))
        self.empty.setVisible(not projects)

    def set_storage(self, free_bytes, db_bytes, previews, cached_bytes):
        locale = QLocale()
        self.free.setText(translate("LibraryPages", "{} available").format(locale.formattedDataSize(free_bytes)))
        self.library_size.setText(translate("LibraryPages", "Project library  ·  {}").format(locale.formattedDataSize(db_bytes)))
        self.cache_size.setText(translate("LibraryPages", "Preview cache  ·  {} thumbnail(s), {}").format(
            previews, locale.formattedDataSize(cached_bytes)))

    def set_task(self, ready, description, minimum=0, maximum=100, value=0):
        self.ready = ready
        self.new.setEnabled(ready)
        self.open_button.setEnabled(ready and self.recent.currentItem() is not None)
        self.task.setText(description or translate("LibraryPages", "No task running"))
        self.progress.setVisible(bool(description))
        if description:
            self.progress.setRange(minimum, maximum)
            self.progress.setValue(value)


class History(QWidget):
    refresh_requested = Signal()
    more_requested = Signal()
    open_source = Signal(str)

    def __init__(self):
        super().__init__()
        self.records = {}
        self.ready = True
        self.categories = {"classic": translate("LibraryPages", "Classic"), "ai": translate("LibraryPages", "AI"),
                           "export": translate("LibraryPages", "Export")}
        self.outcomes = {
            "running": translate("LibraryPages", "Running"), "completed": translate("LibraryPages", "Completed"),
            "failed": translate("LibraryPages", "Failed"), "cancelled": translate("LibraryPages", "Cancelled"),
            "interrupted": translate("LibraryPages", "Interrupted"),
        }
        layout = column(self, 16)
        header = QHBoxLayout()
        header.addWidget(label(translate("LibraryPages", "History"), "title"), 1)
        self.filter = QComboBox()
        self.filter.setAccessibleName(translate("LibraryPages", "Filter project history"))
        for title, key in ((translate("LibraryPages", "All activity"), None),
                           (translate("LibraryPages", "Classic analysis"), "classic"),
                           (translate("LibraryPages", "AI interpretations"), "ai"),
                           (translate("LibraryPages", "Exports"), "export")):
            self.filter.addItem(title, key)
        self.filter.currentIndexChanged.connect(lambda _: self.refresh_requested.emit())
        header.addWidget(self.filter)
        refresh = button(translate("LibraryPages", "Refresh"), icon="restore")
        refresh.clicked.connect(self.refresh_requested)
        header.addWidget(refresh)
        layout.addLayout(header)
        self.project = label("", "accent")
        layout.addWidget(self.project)

        split = QSplitter()
        split.setChildrenCollapsible(False)
        left = panel()
        left.setMinimumWidth(270)
        listing = column(left, 12)
        self.items = QListWidget()
        self.items.setAccessibleName(translate("LibraryPages", "Project activity"))
        self.items.currentItemChanged.connect(self.set_detail)
        listing.addWidget(self.items, 1)
        self.more = button(translate("LibraryPages", "Load older activity"), icon="history")
        self.more.clicked.connect(self.more_requested)
        listing.addWidget(self.more, alignment=Qt.AlignmentFlag.AlignLeft)
        split.addWidget(left)
        details = panel()
        body = column(details, 12)
        body.addWidget(label(translate("LibraryPages", "Event details"), "section"))
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setAccessibleName(translate("LibraryPages", "Recorded operation details"))
        body.addWidget(self.details, 1)
        self.open_button = button(translate("LibraryPages", "Open source"), icon="workspace")
        self.open_button.clicked.connect(self.open_current)
        body.addWidget(self.open_button, alignment=Qt.AlignmentFlag.AlignLeft)
        split.addWidget(details)
        split.setSizes([385, 690])
        layout.addWidget(split, 1)
        self.more.hide()
        self.set_detail(None)

    def set_rows(self, rows, project, append=False, more=False):
        self.project.setText(project or translate("LibraryPages", "No project selected"))
        if not append:
            self.items.clear()
            self.records.clear()
        for row in rows:
            if row["id"] in self.records:
                continue
            self.records[row["id"]] = row
            category = self.categories[row["category"]]
            outcome = self.outcomes.get(row["outcome"], row["outcome"])
            item = QListWidgetItem(f"{row['operation']}  ·  {outcome}\n{category}  /  {row['source']}")
            item.setData(Qt.ItemDataRole.UserRole, row["id"])
            self.items.addItem(item)
        if self.items.currentItem() is None:
            self.items.setCurrentRow(0)
            self.set_detail(self.items.currentItem())
        self.more.setVisible(more)

    def current(self, item):
        return self.records.get(item.data(Qt.ItemDataRole.UserRole)) if item else None

    def set_detail(self, item, *_):
        record = self.current(item)
        self.open_button.setEnabled(self.ready and record is not None)
        if not record:
            self.details.setPlainText(translate("LibraryPages", "No activity for this selection."))
            return
        values = [(translate("LibraryPages", "Source"), record["source"]), (translate("LibraryPages", "Source SHA-256"), record["source_sha256"]),
                  (translate("LibraryPages", "Operation"), record["operation"]),
                  (translate("LibraryPages", "Status"), self.outcomes.get(record["outcome"], record["outcome"])),
                  (translate("LibraryPages", "Started"), utc_label(record["started_at"])), (translate("LibraryPages", "Finished"), utc_label(record["finished_at"])),
                  (translate("LibraryPages", "Application version"), record["version"])]
        if record["category"] == "classic" and (profile := record["details"].get("profile")):
            values.append((translate("LibraryPages", "Profile"),
                           translate("LibraryPages", "{} · revision {}").format(profile["name"], profile["revision"])))
        if metric := record.get("derived_metric"):
            value = (FORMULA_REASONS[metric["reason"]] if metric["value"] is None else
                     f"{metric['value']:.9g}" + (f" {metric['unit']}" if metric["unit"] != "1" else ""))
            values.append((translate("LibraryPages", "Formula result"), value))
            if condition := metric.get("condition"):
                values.append((translate("LibraryPages", "Threshold condition"),
                               f"{condition_threshold(condition)} · {condition_outcome(condition)}"))
        trajectory = record.get("trajectory")
        if trajectory is not None:
            values.append((translate("LibraryPages", "Tracking time coverage"), f"{trajectory['coverage']:.1%}"))
            if trajectory["tracked_path_px"] is not None:
                values.append((translate("LibraryPages", "Tracked path"), f"{trajectory['tracked_path_px']:.6g} px"))
            if (peak := trajectory.get("peak_acceleration_px_s2")) is not None:
                values.append((translate("LibraryPages", "Peak apparent acceleration"), f"{peak:.6g} px/s²"))
        for key, title in (("message", translate("LibraryPages", "Issue")),
                           ("destination", translate("LibraryPages", "Destination")),
                           ("revision", translate("LibraryPages", "Revision")),
                           ("output_sha256", translate("LibraryPages", "Export SHA-256"))):
            if record[key] is not None:
                values.append((title, str(record[key])))
        text = "\n\n".join(f"{title}\n{value}" for title, value in values)
        details = record["details"]
        if metric:
            details = details | {"derived_metric": metric}
        if trajectory:
            details = details | {"trajectory": trajectory}
        self.details.setPlainText(text + "\n\n" + translate("LibraryPages", "Recorded parameters and provenance") + "\n"
                                  + json.dumps(details, ensure_ascii=False, indent=2))

    def set_ready(self, ready):
        self.ready = ready
        self.open_button.setEnabled(ready and self.items.currentItem() is not None)

    def open_current(self):
        record = self.current(self.items.currentItem())
        if record and self.ready:
            self.open_source.emit(record["asset_id"])
