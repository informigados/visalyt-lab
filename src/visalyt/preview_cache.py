import re
from pathlib import Path

from PySide6.QtCore import QBuffer, QIODevice, Qt
from PySide6.QtGui import QColor, QImage, QImageReader, QPainter

from .storage import write_atomic

MAX_EDGE = 480
MAX_ENTRY_BYTES = 160 * 1024
MAX_ENTRIES = 240
MAX_BYTES = 24 * 1024 * 1024
_ENTRY = re.compile(r"[0-9a-f]{64}\.jpg")


class PreviewCache:
    """Disposable contact previews. The analysis viewer always reads the source."""

    def __init__(self, data_dir: Path):
        self.directory = data_dir.resolve() / "media-previews"

    def valid_root(self):
        return self.directory.resolve() == self.directory

    def path_for(self, digest):
        name = f"{digest}.jpg"
        if not _ENTRY.fullmatch(name) or not self.valid_root():
            return None
        path = self.directory / name
        return path if not (path.is_symlink() or path.is_junction()) else None

    def entries(self):
        if not self.valid_root() or not self.directory.is_dir():
            return []
        records = []
        for path in self.directory.iterdir():
            try:
                if _ENTRY.fullmatch(path.name) and not path.is_symlink() and not path.is_junction() and path.is_file():
                    records.append((path, path.stat()))
            except OSError:
                continue
        return records

    def usage(self) -> tuple[int, int]:
        records = self.entries()
        return len(records), sum(info.st_size for _, info in records)

    def put(self, digest: str, image: QImage):
        path = self.path_for(digest)
        if path is None or image.isNull():
            return
        rendered = image.scaled(MAX_EDGE, MAX_EDGE, Qt.AspectRatioMode.KeepAspectRatio,
                                Qt.TransformationMode.SmoothTransformation)
        solid = QImage(rendered.size(), QImage.Format.Format_RGB32)
        solid.fill(QColor("#ffffff"))
        painter = QPainter(solid)
        painter.drawImage(0, 0, rendered)
        painter.end()
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        if not solid.save(buffer, "JPEG", 82) or not 0 < buffer.size() <= MAX_ENTRY_BYTES:
            return
        self.directory.mkdir(parents=True, exist_ok=True)
        write_atomic(path, bytes(buffer.data()))
        self.trim()

    def get(self, digest: str) -> QImage | None:
        try:
            path = self.path_for(digest)
            if path is None or not path.is_file() or not 0 < path.stat().st_size <= MAX_ENTRY_BYTES:
                return None
            reader = QImageReader(str(path), b"jpeg")
            size = reader.size()
            if not 0 < size.width() <= MAX_EDGE or not 0 < size.height() <= MAX_EDGE:
                return None
            image = reader.read()
            return None if image.isNull() else image
        except OSError:
            return None

    def trim(self):
        entries = sorted(self.entries(), key=lambda item: item[1].st_mtime_ns)
        size = sum(info.st_size for _, info in entries)
        count = len(entries)
        for path, info in entries:
            if count <= MAX_ENTRIES and size <= MAX_BYTES:
                break
            path.unlink(missing_ok=True)
            count -= 1
            size -= info.st_size

    def clear(self) -> int:
        entries = self.entries()
        for path, _ in entries:
            path.unlink(missing_ok=True)
        return len(entries)
