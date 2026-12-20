import sqlite3

from PySide6.QtCore import QPointF, QRectF, QT_TRANSLATE_NOOP, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout,
                               QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMenu, QMessageBox, QPushButton, QVBoxLayout,
                               QWidget)

from .analysis import MAX_INTERVAL_US, configuration, supported_methods
from .localization import translate
from .media import US
from .motion_formula import (CONDITION_OPERATORS, FORMULA_REASONS, REFERENCE_MAX_VALUE, REFERENCE_UNITS,
                             MotionCondition, MotionReference, condition_outcome, condition_threshold, motion_formula)
from .motion_profiles import profile_seed_kind
from .theme import COLORS, action_icon

METHODS = {
    "lucas_kanade": QT_TRANSLATE_NOOP("MotionMethod", "Point tracking · Lucas–Kanade"),
    "farneback": QT_TRANSLATE_NOOP("MotionMethod", "Dense optical flow · Farnebäck"),
}
METHOD_NAMES = {"lucas_kanade": "Lucas–Kanade", "farneback": "Farnebäck"}
OUTCOMES = {
    "running": QT_TRANSLATE_NOOP("MotionPanel", "Running"), "completed": QT_TRANSLATE_NOOP("MotionPanel", "Completed"),
    "cancelled": QT_TRANSLATE_NOOP("MotionPanel", "Cancelled"), "failed": QT_TRANSLATE_NOOP("MotionPanel", "Failed"),
    "interrupted": QT_TRANSLATE_NOOP("MotionPanel", "Interrupted"),
}
QUALITY = {
    "reference": QT_TRANSLATE_NOOP("MotionPanel", "Reference frame"), "ok": QT_TRANSLATE_NOOP("MotionPanel", "Measured"),
    "unavailable": QT_TRANSLATE_NOOP("MotionPanel", "Unavailable"),
    "insufficient_texture": QT_TRANSLATE_NOOP("MotionPanel", "Insufficient texture"),
    "track_lost": QT_TRANSLATE_NOOP("MotionPanel", "Track lost"),
}


def timecode(timestamp: int) -> str:
    seconds, ms = divmod(max(0, timestamp // 1000), 1000)
    minutes, seconds = divmod(seconds, 60)
    return f"{minutes:02}:{seconds:02}.{ms:03}"


def text_label(text="", role=""):
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    if role:
        label.setProperty("role", role)
    return label


class ReferenceDialog(QDialog):
    def __init__(self, reference, parent):
        super().__init__(parent)
        self.setWindowTitle(self.tr("Motion reference"))
        form = QFormLayout(self)
        self.label = QLineEdit(reference.label if reference else "")
        self.label.setMaxLength(80)
        form.addRow(self.tr("&Label"), self.label)
        self.value = QDoubleSpinBox()
        self.value.setDecimals(6)
        self.value.setRange(-REFERENCE_MAX_VALUE, REFERENCE_MAX_VALUE)
        self.value.setValue(reference.value if reference else 0)
        form.addRow(self.tr("&Value"), self.value)
        self.unit = QComboBox()
        for unit in REFERENCE_UNITS:
            self.unit.addItem(self.tr("Dimensionless") if unit == "1" else unit, unit)
        if reference:
            self.unit.setCurrentIndex(self.unit.findData(reference.unit))
        form.addRow(self.tr("&Unit"), self.unit)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        save = buttons.button(QDialogButtonBox.StandardButton.Ok)
        save.setEnabled(bool(self.label.text().strip()))
        self.label.textChanged.connect(lambda name: save.setEnabled(bool(name.strip())))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        self.removed = False
        if reference:
            buttons.addButton(self.tr("Remove reference"), QDialogButtonBox.ButtonRole.ResetRole).clicked.connect(self.remove)
        form.addRow(buttons)

    def remove(self):
        self.removed = True
        self.accept()

    def selected_reference(self):
        if self.removed:
            return None
        return MotionReference(self.label.text().strip(), self.value.value(), self.unit.currentData())


class ThresholdDialog(QDialog):
    def __init__(self, condition, unit, parent):
        super().__init__(parent)
        self.setWindowTitle(self.tr("Formula threshold"))
        self.unit = unit
        self.removed = False
        form = QFormLayout(self)
        self.comparator = QComboBox()
        for comparator in CONDITION_OPERATORS:
            self.comparator.addItem(comparator, comparator)
        self.comparator.setCurrentIndex(self.comparator.findData(condition.comparator if condition else ">="))
        form.addRow(self.tr("Formula result"), self.comparator)
        self.limit = QDoubleSpinBox()
        self.limit.setDecimals(9)
        self.limit.setRange(-REFERENCE_MAX_VALUE, REFERENCE_MAX_VALUE)
        if unit is not None and unit != "1":
            self.limit.setSuffix(f" {unit}")
        if condition and condition.unit == unit:
            self.limit.setValue(condition.threshold)
        form.addRow(self.tr("&Threshold"), self.limit)
        if unit is None:
            form.addRow(text_label(self.tr("Enter a valid formula before setting a threshold."), "muted"))
        elif condition and condition.unit != unit:
            form.addRow(text_label(self.tr("Enter a new threshold in the formula's current unit."), "muted"))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(unit is not None)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        if condition:
            buttons.addButton(self.tr("Remove condition"), QDialogButtonBox.ButtonRole.ResetRole).clicked.connect(self.remove)
        form.addRow(buttons)

    def remove(self):
        self.removed = True
        self.accept()

    def selected_condition(self):
        if self.removed:
            return None
        return MotionCondition(self.comparator.currentData(), self.limit.value(), self.unit)


class MotionDialog(QDialog):
    def __init__(self, seed: dict, duration_us: int | None, store, parent):
        super().__init__(parent)
        self.setWindowTitle(self.tr("Run motion analysis"))
        self.setMinimumWidth(420)
        self.seed = seed
        self.seed_kind = profile_seed_kind(seed)
        self.store = store
        self.start = seed["timestamp_us"]
        end_limit = self.start + MAX_INTERVAL_US
        self.end_limit = min(end_limit, duration_us) if duration_us and duration_us > self.start else end_limit
        form = QFormLayout(self)
        self.profile = QComboBox()
        form.addRow(self.tr("&Profile"), self.profile)
        self.method = QComboBox()
        for method in supported_methods(seed):
            self.method.addItem(translate("MotionMethod", METHODS[method]), method)
        form.addRow(self.tr("&Method"), self.method)
        form.addRow(self.tr("Start at annotation"), text_label(timecode(self.start), "mono"))
        self.interval = QDoubleSpinBox()
        self.interval.setDecimals(6)
        self.interval.setRange(1 / US, MAX_INTERVAL_US / US)
        self.interval.setValue(min(3 * US, self.end_limit - self.start) / US)
        self.interval.setSingleStep(0.1)
        self.interval.setSuffix(" s")
        form.addRow(self.tr("&Duration"), self.interval)
        self.range = text_label("", "muted")
        form.addRow("", self.range)
        self.target = QLineEdit(self.tr("Tracked point") if self.seed_kind == "point" else self.tr("Tracked region"))
        self.target.setMaxLength(80)
        self.target.setToolTip(self.tr("Name the role of the selected annotation in the profile."))
        form.addRow(self.tr("&Target label"), self.target)
        self.reference = None
        reference_row = QHBoxLayout()
        self.reference_label = text_label(self.tr("No reference"), "muted")
        reference_row.addWidget(self.reference_label, 1)
        reference_button = action_icon(QPushButton(self.tr("Set reference…")), "calibration")
        reference_button.clicked.connect(self.edit_reference)
        reference_row.addWidget(reference_button)
        form.addRow(self.tr("Reference"), reference_row)
        formula_row = QHBoxLayout()
        self.formula_entry = QLineEdit()
        self.formula_entry.setPlaceholderText(self.tr("Optional"))
        self.formula_entry.setAccessibleName(self.tr("Motion formula"))
        formula_row.addWidget(self.formula_entry, 1)
        formula_help = action_icon(QPushButton(self.tr("Inputs…")), "help")
        formula_help.setAccessibleName(self.tr("Show available formula inputs"))
        formula_help.clicked.connect(self.show_formula_help)
        formula_row.addWidget(formula_help)
        formula_label = QLabel(self.tr("&Formula"))
        formula_label.setBuddy(self.formula_entry)
        form.addRow(formula_label, formula_row)
        self.formula_status = text_label("", "muted")
        form.addRow("", self.formula_status)
        self.condition = None
        self.condition_error = ""
        condition_row = QHBoxLayout()
        self.condition_status = text_label("", "muted")
        condition_row.addWidget(self.condition_status, 1)
        self.condition_button = action_icon(QPushButton(self.tr("Set threshold…")), "settings")
        self.condition_button.clicked.connect(self.edit_condition)
        condition_row.addWidget(self.condition_button)
        form.addRow(self.tr("Condition"), condition_row)
        actions = QHBoxLayout()
        self.save_new = action_icon(QPushButton(self.tr("Save as new profile…")), "plus")
        self.save_revision = action_icon(QPushButton(self.tr("Save revision…")), "save")
        actions.addWidget(self.save_new)
        actions.addWidget(self.save_revision)
        form.addRow(actions)
        self.status = text_label("", "accent")
        self.status.hide()
        self.status.setAccessibleName(self.tr("Profile status"))
        form.addRow(self.status)
        form.addRow(text_label(self.tr("Motion is measured in the image plane. Camera movement can affect results."),
                               "muted"))
        self.box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.box.button(QDialogButtonBox.StandardButton.Ok).setText(self.tr("Run analysis"))
        self.box.accepted.connect(self.accept)
        self.box.rejected.connect(self.reject)
        form.addRow(self.box)
        self.reload_profiles()
        self.profile.currentIndexChanged.connect(self.apply_profile)
        self.save_new.clicked.connect(lambda: self.save_profile(None))
        self.save_revision.clicked.connect(lambda: self.save_profile(self.profile.currentData()))
        self.interval.valueChanged.connect(self.update_range)
        self.target.textChanged.connect(self.update_range)
        self.formula_entry.textChanged.connect(self.update_formula)
        self.apply_profile()

    def reload_profiles(self, selected=None):
        profiles = self.store.motion_profiles(self.seed_kind)
        self.profile.blockSignals(True)
        self.profile.clear()
        self.profile.addItem(self.tr("Manual setup"))
        for profile in profiles:
            self.profile.addItem(self.tr("{} · revision {}").format(profile.name, profile.revision), profile)
            if selected and selected.id == profile.id:
                self.profile.setCurrentIndex(self.profile.count() - 1)
        self.profile.blockSignals(False)

    def apply_profile(self):
        profile = self.profile.currentData()
        self.status.hide()
        if profile is not None:
            self.method.setCurrentIndex(self.method.findData(profile.method))
            self.interval.setValue(profile.interval_us / US)
            self.target.setText(profile.target)
        self.set_reference(profile.reference if profile is not None else None)
        self.condition = profile.condition if profile is not None else None
        self.formula_entry.setText(profile.formula if profile is not None else "")
        self.formula_entry.setCursorPosition(0)
        self.update_formula()

    def edit_reference(self):
        dialog = ReferenceDialog(self.reference, self)
        if dialog.exec():
            self.set_reference(dialog.selected_reference())
            self.update_formula()

    def set_reference(self, reference):
        self.reference = reference
        if reference is None:
            self.reference_label.setText(self.tr("No reference"))
        else:
            unit = "" if reference.unit == "1" else f" {reference.unit}"
            self.reference_label.setText(f"{reference.label} · {reference.value:.9g}{unit}")

    def edit_condition(self):
        dialog = ThresholdDialog(self.condition, self.formula.unit if self.formula else None, self)
        if dialog.exec():
            self.condition = dialog.selected_condition()
            self.update_formula()

    def show_formula_help(self):
        box = QMessageBox(QMessageBox.Icon.Information, self.tr("Formula inputs"), self.tr(
            "mean_motion, median_motion, motion_sd (px/frame)\n"
            "mean_rate (px/s)\n"
            "measured_pairs, missing_pairs (counts)\n\n"
            "reference (configured value and unit, when set)\n\n"
            "Point tracking only: tracked_path and net_displacement (px), "
            "tracked_mean_speed (px/s), track_coverage (fraction), "
            "peak_track_acceleration (px/s²)\n\n"
            "Use numbers, parentheses and +, −, *, /.\n"
            "Example: measured_pairs / (measured_pairs + missing_pairs)"), parent=self)
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.exec()

    def update_formula(self, *_):
        expression = self.formula_entry.text().strip()
        self.formula = None
        self.formula_error = ""
        if expression:
            try:
                self.formula = motion_formula(expression, reference=self.reference)
            except ValueError as error:
                self.formula_error = str(error)
        message = self.formula_error
        if self.formula:
            message = self.tr("Output unit: {}").format(
                self.tr("dimensionless") if self.formula.unit == "1" else self.formula.unit)
        self.formula_status.setText(message)
        self.formula_status.setVisible(bool(message))
        self.condition_error = ""
        self.condition_button.setEnabled(self.formula is not None or self.condition is not None)
        if self.condition is None:
            status = self.tr("Optional · add a formula first") if self.formula is None else self.tr("No threshold")
        else:
            try:
                self.condition.validate_unit(self.formula.unit if self.formula else None)
            except ValueError as error:
                self.condition_error = str(error)
            status = self.condition_error or condition_threshold(self.condition.snapshot())
        self.condition_status.setText(status)
        self.update_range()

    def requested_end(self):
        return self.start + round(self.interval.value() * US)

    def update_range(self, *_):
        end = min(self.requested_end(), self.end_limit)
        note = self.tr("Analysis ends at {}").format(timecode(end))
        if end != self.requested_end():
            note += " · " + self.tr("limited by source duration")
        self.range.setText(note)
        valid_target = bool(self.target.text().strip())
        ready = not (self.formula_error or self.condition_error)
        self.save_new.setEnabled(ready and valid_target)
        self.save_revision.setEnabled(
            ready and valid_target and self.profile.currentData() is not None)
        self.box.button(QDialogButtonBox.StandardButton.Ok).setEnabled(
            ready and (self.profile.currentData() is None or valid_target))

    def save_profile(self, previous):
        initial = previous.name if previous is not None else ""
        name, accepted = QInputDialog.getText(self, self.tr("Save motion profile"), self.tr("Profile name"), text=initial)
        if not accepted:
            return
        try:
            profile = self.store.save_motion_profile(name, self.target.text(), self.seed_kind,
                                                     self.method.currentData(), round(self.interval.value() * US),
                                                     previous, formula=self.formula.expression if self.formula else "",
                                                     reference=self.reference, condition=self.condition)
            self.reload_profiles(profile)
            self.apply_profile()
            self.status.setText(self.tr("Saved {} · revision {}").format(profile.name, profile.revision))
        except (sqlite3.Error, ValueError) as error:
            self.status.setText(str(error))
        self.status.show()

    def settings_for_run(self) -> tuple[str, dict]:
        if error := (self.formula_error or self.condition_error):
            raise ValueError(error)
        method = self.method.currentData()
        params = configuration(self.seed, method, min(self.requested_end(), self.end_limit))
        profile = self.profile.currentData()
        if profile is not None:
            params["profile"] = profile.snapshot()
            params["profile_binding"] = {"target": self.target.text().strip(), "seed_id": self.seed["id"],
                                         "requested_interval_us": round(self.interval.value() * US)}
        if self.formula:
            params["formula"] = self.formula.snapshot()
        if self.reference is not None:
            params["motion_reference"] = self.reference.snapshot()
        if self.condition is not None:
            params["motion_condition"] = self.condition.snapshot()
        return method, params


class MotionChart(QWidget):
    seek_requested = Signal(int)

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(134)
        self.setAccessibleName(self.tr("Motion series. Use the video timeline to navigate by keyboard."))
        self.setToolTip(self.tr("Click a sample to seek to its video frame."))
        self.colors = COLORS["dark"]
        self.samples = []
        self.timestamp: int | None = None
        self.key = "value"
        self.plot = QRectF()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        c = self.colors
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(c["well"]))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(0, 0, -1, -1), 7, 7)
        if len(self.samples) < 2:
            painter.setPen(QColor(c["muted"]))
            painter.drawText(self.rect().adjusted(10, 6, -10, -6),
                             int(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap),
                             self.tr("No motion series for this run."))
            return
        start, end = self.samples[0]["timestamp_us"], self.samples[-1]["timestamp_us"]
        values = [sample[self.key] for sample in self.samples if sample[self.key] is not None]
        peak = max(values, default=0) or 1
        y_labels = [f"{peak * fraction:.2g}" for fraction in (0, 0.5, 1)]
        axis_width = max(painter.fontMetrics().horizontalAdvance(text) for text in y_labels) + 11
        plot = QRectF(self.rect()).adjusted(axis_width, 14, -18, -27)
        self.plot = plot
        for fraction, text in zip((0, 0.5, 1), y_labels):
            y = plot.bottom() - fraction * plot.height()
            painter.setPen(QColor(c["line"]))
            painter.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
            painter.setPen(QColor(c["muted"]))
            painter.drawText(QRectF(4, y - 8, axis_width - 10, 16),
                             Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, text)
        painter.drawText(QRectF(plot.left() - 17, plot.bottom() + 5, 63, 18), timecode(start))
        painter.drawText(QRectF(plot.right() - 53, plot.bottom() + 5, 68, 18),
                         Qt.AlignmentFlag.AlignRight, timecode(end))
        line = QPainterPath()
        drawing = False
        for sample in self.samples:
            x = plot.left() + plot.width() * (sample["timestamp_us"] - start) / (end - start)
            value = sample[self.key]
            if value is None:
                drawing = False
                boundary = self.key == "acceleration_px_s2" and sample["status"] == "ok"
                if sample["status"] != "reference" and not boundary:
                    painter.setPen(QColor(c["warn"]))
                    painter.drawLine(QPointF(x, plot.bottom()), QPointF(x, plot.bottom() - 5))
                continue
            point = QPointF(x, plot.bottom() - value / peak * plot.height())
            if drawing:
                line.lineTo(point)
            else:
                line.moveTo(point)
            drawing = True
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(c["accent"]))
            painter.drawEllipse(point, 1.8, 1.8)
        painter.setPen(QPen(QColor(c["accent"]), 1.5))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(line)
        if self.timestamp is not None and start <= self.timestamp <= end:
            x = plot.left() + plot.width() * (self.timestamp - start) / (end - start)
            painter.setPen(QPen(QColor(c["muted"]), 1, Qt.PenStyle.DashLine))
            painter.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))

    def mousePressEvent(self, event):
        if len(self.samples) < 2 or not self.plot.contains(event.position()):
            return
        fraction = (event.position().x() - self.plot.left()) / self.plot.width()
        start, end = self.samples[0]["timestamp_us"], self.samples[-1]["timestamp_us"]
        target = start + fraction * (end - start)
        closest = min(self.samples, key=lambda sample: abs(sample["timestamp_us"] - target))
        self.seek_requested.emit(closest["timestamp_us"])


class MotionPanel(QWidget):
    run_changed = Signal()
    repeat_requested = Signal()
    correct_requested = Signal()

    def __init__(self):
        super().__init__()
        self.runs = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        self.selector = QComboBox()
        self.selector.setAccessibleName(self.tr("Run history for the current source"))
        self.selector.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.selector.setMinimumContentsLength(15)
        self.selector.currentIndexChanged.connect(self.refresh_run)
        self.summary = text_label(self.tr("Run an analysis from a point or region annotation."), "muted")
        self.unit = QComboBox()
        self.unit.setAccessibleName(self.tr("Motion chart series"))
        self.unit.addItem("px/frame", "value")
        self.unit.addItem("px/s", "px_per_second")
        self.unit.currentIndexChanged.connect(self.refresh_unit)
        self.chart = MotionChart()
        self.peaks = action_icon(QPushButton(self.tr("Jump to peak…")), "motion")
        self.peak_menu = QMenu(self.peaks)
        self.peaks.setMenu(self.peak_menu)
        self.frame_info = text_label("", "mono")
        self.repeat = action_icon(QPushButton(self.tr("Repeat run")), "restore")
        self.repeat.clicked.connect(self.repeat_requested)
        self.correct = action_icon(QPushButton(self.tr("Correct tracked point")), "edit")
        self.correct.clicked.connect(self.correct_requested)
        for widget in (text_label(self.tr("Run history"), "section"), self.selector, self.summary, self.unit,
                       self.chart, self.frame_info, self.peaks, self.repeat, self.correct):
            layout.addWidget(widget)
        layout.addStretch(1)
        self.set_runs([])

    def set_runs(self, runs: list[dict], selected: str | None = None):
        previous = selected or self.selector.currentData()
        self.runs = {run["id"]: run for run in runs}
        self.selector.blockSignals(True)
        self.selector.clear()
        for run in runs:
            status = self.tr(OUTCOMES[run["outcome"]])
            time = run["started_at"][11:19] + " UTC"
            title = f"{METHOD_NAMES[run['method']]} · {time}"
            self.selector.addItem(title, run["id"])
            self.selector.setItemData(self.selector.count() - 1,
                                      f"{translate('MotionMethod', METHODS[run['method']])} · {status} · {time}",
                                      Qt.ItemDataRole.ToolTipRole)
        index = self.selector.findData(previous)
        self.selector.setCurrentIndex(index if index >= 0 else (0 if runs else -1))
        self.selector.blockSignals(False)
        self.refresh_run()

    def current_run(self):
        return self.runs.get(self.selector.currentData())

    def refresh_run(self, *_):
        run = self.current_run()
        result = (run["result"] if run else None) or {}
        self.chart.samples = result.get("samples", [])
        stats = result.get("statistics_px_per_frame")
        if stats and stats["count"]:
            summary = self.tr("{} measured pairs · {} unavailable\nMean {:.3g} · Median {:.3g} · SD {:.3g}\nStatistics in px/frame")
            text = summary.format(stats["count"], stats["missing"], stats["mean"], stats["median"], stats["stddev"])
        elif stats:
            text = self.tr("Inconclusive · {} unavailable pairs").format(stats["missing"])
        elif run:
            text = self.tr(OUTCOMES[run["outcome"]])
            if run["message"]:
                text += f" · {run['message']}"
        else:
            text = self.tr("Run an analysis from a point or region annotation.")
        if result.get("truncated"):
            text += "\n" + self.tr("Stopped at the 240-pair processing limit.")
        if result.get("timing"):
            text += "\n" + self.tr("Median sampled rate: {:.3g} fps").format(result["timing"]["median_fps"])
        trajectory = result.get("trajectory")
        acceleration_count = (trajectory or {}).get("acceleration_samples")
        for key, caption, available in (
            ("tracked_path_px", self.tr("Tracked path (px)"), trajectory is not None),
            ("acceleration_px_s2", self.tr("Apparent acceleration (px/s²)"), bool(acceleration_count)),
        ):
            index = self.unit.findData(key)
            if available and index == -1:
                self.unit.addItem(caption, key)
            elif not available and index != -1:
                self.unit.removeItem(index)
        if trajectory is not None:
            text += "\n\n" + self.tr("Tracking covers {:.1%} of sampled time").format(trajectory["coverage"])
            if trajectory["tracked_path_px"] is not None:
                text += "\n" + self.tr("Tracked path: {:.3g} px").format(trajectory["tracked_path_px"])
                text += "\n" + self.tr("Mean / peak speed: {:.3g} / {:.3g} px/s").format(
                    trajectory["mean_speed_px_s"], trajectory["peak_speed_px_s"])
                net = trajectory["net_displacement_px"]
                text += "\n" + (self.tr("Net displacement: {:.3g} px").format(net) if net is not None
                                else self.tr("Net displacement unavailable for a partial track."))
            if acceleration_count:
                text += "\n" + self.tr("Apparent acceleration · Peak {:.3g} px/s² · Estimates: {}").format(
                    trajectory["peak_acceleration_px_s2"], acceleration_count)
            elif acceleration_count == 0:
                text += "\n" + self.tr("Acceleration requires three consecutively tracked frames.")
        events = (trajectory or {}).get("peak_events", {})
        self.peak_menu.clear()
        for kind, caption, key in (
            ("speed", self.tr("Peak speed · {}"), "px_per_second"),
            ("acceleration", self.tr("Peak acceleration · {}"), "acceleration_px_s2"),
        ):
            if event := events.get(kind):
                timestamp = event["timestamp_us"]
                action = self.peak_menu.addAction(caption.format(timecode(timestamp)))
                action.triggered.connect(lambda checked=False, series=key, at=timestamp: self.jump_to_peak(series, at))
        self.peaks.setVisible(bool(events))
        if metric := result.get("derived_metric"):
            value = metric["value"]
            if value is None:
                text += "\n" + self.tr("Formula unavailable · {}").format(FORMULA_REASONS[metric["reason"]])
            else:
                unit = "" if metric["unit"] == "1" else f" {metric['unit']}"
                text += "\n" + self.tr("Formula result · {:.6g}{}").format(value, unit)
            if condition := metric.get("condition"):
                text += "\n" + self.tr("Threshold {} · {}").format(condition_threshold(condition),
                                                                    condition_outcome(condition))
        if run and run["corrections"]:
            text += "\n" + self.tr("Manual corrections: {}").format(len(run["corrections"]))
        profile = run["params"].get("profile") if run else None
        if profile:
            text = self.tr("{} · revision {}").format(profile["name"], profile["revision"]) + "\n" + text
        self.summary.setText(text)
        self.unit.setEnabled(bool(stats and stats["count"]))
        self.repeat.setVisible(run is not None)
        self.correct.setVisible(bool(run and run["method"] == "lucas_kanade" and result))
        if run:
            self.correct.setText(self.tr("Correct tracked point") if run["params"]["seed_kind"] == "point"
                                 else self.tr("Correct representative position"))
        self.chart.update()
        self.run_changed.emit()

    def refresh_unit(self, *_):
        self.chart.key = self.unit.currentData()
        self.show_frame(self.chart.timestamp)

    def jump_to_peak(self, series, timestamp):
        self.unit.setCurrentIndex(self.unit.findData(series))
        self.chart.seek_requested.emit(timestamp)

    def show_frame(self, timestamp: int | None):
        self.chart.timestamp = timestamp
        self.chart.update()
        run = self.current_run()
        samples = self.chart.samples
        sample = next((value for value in samples if value["timestamp_us"] == timestamp), None)
        correction = next((item for item in reversed(run["corrections"]) if item["timestamp_us"] == timestamp),
                          None) if run else None
        if correction:
            x, y = correction["point"]
            text = self.tr("Manual correction · ({:.1f}, {:.1f}) px").format(x, y)
        elif sample:
            value = sample["value"]
            text = self.tr(QUALITY[sample["status"]])
            if value is not None:
                text = f"{value:.2f} px/frame · {sample['px_per_second']:.2f} px/s"
                angle = sample.get("direction_deg")
                if angle is not None:
                    text += f" · {angle:.1f}°"
                if sample.get("grid"):
                    text += "\n" + self.tr("Map scale: 0–{:.3g} px/frame").format(max(value * 3, 1))
            if self.chart.key == "tracked_path_px" and sample.get("tracked_path_px") is not None:
                text += "\n" + self.tr("Tracked path: {:.3g} px").format(sample["tracked_path_px"])
            if self.chart.key == "acceleration_px_s2":
                acceleration = sample.get("acceleration_px_s2")
                text += "\n" + (self.tr("Apparent acceleration: {:.3g} px/s²").format(acceleration)
                                if acceleration is not None else self.tr("No acceleration estimate at this frame."))
        else:
            text = self.tr("No sample at this frame") if samples else ""
        self.frame_info.setText(text)
        return sample, correction
