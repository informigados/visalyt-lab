from threading import Event
from typing import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import (QComboBox, QDoubleSpinBox, QFormLayout, QHBoxLayout, QLabel,
                               QPushButton, QSplitter, QVBoxLayout, QWidget)

from .theme import action_icon

from .analysis import MAX_FRAME_PIXELS
from .domain import Asset
from .media import MediaReader, Preview, US
from .motion_ui import timecode
from .viewport import Canvas


def open_pair(requests: list[tuple[Asset, int]], cancel: Event, progress: Callable[[int], None]):
    result = []
    reader = MediaReader()
    loaded, first = None, None
    try:
        for index, (asset, timestamp) in enumerate(requests):
            if loaded != asset.id:
                _, first = reader.open(asset.path, asset.project_id, cancel,
                                       lambda value: progress((index * 100 + value) // 2), asset.sha256)
                loaded = asset.id
            preview = first
            if asset.kind == "video" and timestamp > 0:
                preview = reader.frame(timestamp)
                if preview is None:
                    raise ValueError("No video frame could be read near the requested time.")
            result.append((asset, preview))
        progress(100)
    finally:
        reader.close()
    return result


def pixel_difference(left: QImage, right: QImage) -> tuple[QImage, float]:
    import numpy as np

    if left.size() != right.size() or left.width() * left.height() > MAX_FRAME_PIXELS:
        raise ValueError("Pixel difference requires matching frame dimensions up to 4.19 megapixels.")

    def channels(image):
        rgb = image.convertToFormat(QImage.Format.Format_RGB888)
        array = np.frombuffer(rgb.constBits(), np.uint8).reshape(rgb.height(), rgb.bytesPerLine())
        return rgb, array[:, :rgb.width() * 3]

    left_rgb, a = channels(left)
    right_rgb, b = channels(right)
    difference = np.abs(a.astype(np.int16) - b.astype(np.int16)).astype(np.uint8)
    height, width = left_rgb.height(), right_rgb.width()
    image = QImage(memoryview(difference), width, height, width * 3, QImage.Format.Format_RGB888).copy()
    return image, float(difference.mean())


def blend(left: QImage, right: QImage) -> QImage:
    mixed = left.convertToFormat(QImage.Format.Format_RGB32).copy()
    painter = QPainter(mixed)
    painter.setOpacity(0.5)
    painter.drawImage(0, 0, right)
    painter.end()
    return mixed


class ComparePane(QWidget):
    def __init__(self, title: str):
        super().__init__()
        self.setMinimumWidth(300)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(5, 0, 5, 0)
        form = QFormLayout()
        self.asset = QComboBox()
        self.asset.setAccessibleName(title)
        self.asset.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.asset.setMinimumContentsLength(12)
        self.timestamp = QDoubleSpinBox()
        self.timestamp.setDecimals(3)
        self.timestamp.setSuffix(" s")
        self.asset.currentIndexChanged.connect(self.update_range)
        form.addRow(title, self.asset)
        form.addRow(self.tr("Time"), self.timestamp)
        layout.addLayout(form)
        self.caption = QLabel()
        self.caption.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.caption)
        self.canvas = Canvas()
        self.canvas.setMinimumSize(240, 200)
        self.canvas.setAccessibleName(title)
        layout.addWidget(self.canvas, 1)

    def update_range(self):
        asset = self.asset.currentData()
        duration = asset.duration_us if asset and asset.kind == "video" else None
        self.timestamp.setRange(0, duration / US if duration else 0)
        self.timestamp.setEnabled(bool(duration))

    def request(self):
        return self.asset.currentData(), round(self.timestamp.value() * US)

    def show_frame(self, asset: Asset, preview: Preview, rows: list[dict]):
        self.canvas.set_image(preview.image, reset=True)
        self.canvas.overlays = [row for row in rows if row["timestamp_us"] == preview.timestamp_us]
        where = timecode(preview.timestamp_us) if preview.timestamp_us is not None else self.tr("Still image")
        self.caption.setText(f"{where} · {preview.image.width()} × {preview.image.height()} · "
                             + self.tr("{} annotations").format(len(self.canvas.overlays)))


class ComparePage(QWidget):
    load_requested = Signal()
    derived_requested = Signal(str)

    def __init__(self):
        super().__init__()
        self.pair = []
        self.rows = []
        self.busy = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        title = QLabel(self.tr("Compare"))
        title.setProperty("role", "title")
        layout.addWidget(title)
        hint = QLabel(self.tr("Select two sources or two times in the same video."))
        hint.setWordWrap(True)
        hint.setProperty("role", "muted")
        layout.addWidget(hint)
        self.left, self.right = ComparePane(self.tr("Left source")), ComparePane(self.tr("Right source"))
        self.left.asset.currentIndexChanged.connect(self.changed)
        self.right.asset.currentIndexChanged.connect(self.changed)
        self.left.timestamp.valueChanged.connect(self.changed)
        self.right.timestamp.valueChanged.connect(self.changed)
        actions = QHBoxLayout()
        self.load = action_icon(QPushButton(self.tr("Load frames")), "compare")
        self.load.setProperty("role", "primary")
        self.load.clicked.connect(self.load_requested)
        self.sync = action_icon(QPushButton(self.tr("Match right time")), "history")
        self.sync.clicked.connect(lambda: self.right.timestamp.setValue(self.left.timestamp.value()))
        self.mode = QComboBox()
        self.mode.setAccessibleName(self.tr("Comparison display"))
        for key, text in (("side", self.tr("Side by side")), ("overlay", self.tr("Overlay · 50%")),
                          ("diff", self.tr("Pixel difference"))):
            self.mode.addItem(text, key)
        self.mode.currentIndexChanged.connect(self.change_mode)
        for item in (self.load, self.sync, self.mode):
            actions.addWidget(item)
        actions.addStretch(1)
        layout.addLayout(actions)
        splitter = QSplitter()
        splitter.setChildrenCollapsible(False)
        splitter.addWidget(self.left)
        splitter.addWidget(self.right)
        splitter.setSizes([500, 500])
        layout.addWidget(splitter, 1)
        self.summary = QLabel()
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        self.summary.setWordWrap(True)
        self.summary.setProperty("role", "muted")
        layout.addWidget(self.summary)
        self.changed()

    def set_assets(self, assets: list[Asset]):
        if assets == [self.left.asset.itemData(i) for i in range(self.left.asset.count())]:
            return
        for index, pane in enumerate((self.left, self.right)):
            pane.asset.blockSignals(True)
            selected = pane.asset.currentData()
            pane.asset.clear()
            for asset in assets:
                pane.asset.addItem(asset.display_name, asset)
                pane.asset.setItemData(pane.asset.count() - 1, str(asset.path), Qt.ItemDataRole.ToolTipRole)
            match = next((i for i, item in enumerate(assets) if selected and item.id == selected.id), -1)
            if assets:
                pane.asset.setCurrentIndex(match if match >= 0 else min(index, len(assets) - 1))
            pane.asset.blockSignals(False)
            pane.update_range()
        self.changed()

    def changed(self, *_):
        if not hasattr(self, "summary"):
            return
        self.pair = []
        self.rows = []
        for pane in (self.left, self.right):
            pane.canvas.set_image(None)
            pane.canvas.overlays = []
            pane.caption.clear()
        self.mode.blockSignals(True)
        self.mode.setCurrentIndex(0)
        self.mode.blockSignals(False)
        self.summary.setText(self.tr("Load the selected frames to compare them.") if self.left.asset.count()
                             else self.tr("Import media to the project to begin a comparison."))
        self.update_actions()

    def update_actions(self):
        available = bool(self.left.asset.currentData() and self.right.asset.currentData())
        self.load.setEnabled(available and not self.busy)
        self.sync.setEnabled(self.left.timestamp.isEnabled() and self.right.timestamp.isEnabled() and not self.busy)
        compatible = (len(self.pair) == 2 and self.pair[0][1].image.size() == self.pair[1][1].image.size())
        self.mode.setEnabled(compatible and not self.busy)
        self.mode.model().item(2).setEnabled(
            compatible and self.pair[0][1].image.width() * self.pair[0][1].image.height() <= MAX_FRAME_PIXELS)

    def set_busy(self, busy: bool):
        if self.busy == busy:
            return
        self.busy = busy
        for pane in (self.left, self.right):
            pane.asset.setEnabled(not busy)
            pane.update_range()
            if busy:
                pane.timestamp.setEnabled(False)
        self.update_actions()

    def show_pair(self, pair, rows):
        self.pair, self.rows = pair, rows
        for pane, (asset, preview), annotations in zip((self.left, self.right), pair, rows):
            pane.show_frame(asset, preview, annotations)
        self.summary.setText(self.tr("Original frames · Times show the actual decoded positions."))
        self.update_actions()

    def change_mode(self, *_):
        if not self.pair:
            return
        mode = self.mode.currentData()
        if mode == "side":
            self.show_pair(self.pair, self.rows)
        else:
            self.derived_requested.emit(mode)

    def show_derived(self, image: QImage, title: str, description: str):
        self.right.canvas.set_image(image, reset=True)
        self.right.canvas.overlays = []
        self.right.caption.setText(title)
        self.summary.setText(description)
