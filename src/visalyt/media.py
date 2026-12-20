import hashlib
import os
import stat
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from threading import Event
from typing import BinaryIO, Callable
from uuid import uuid4

import av
from PySide6.QtCore import QFile, QIODevice
from PySide6.QtGui import QImage, QImageReader

from .localization import translate
from .domain import Asset

MAX_BYTES = 20 * 1024**3
MAX_PIXELS = 24_000_000
MAX_SEEK_FRAMES = 2400
US = 1_000_000


class Cancelled(Exception):
    pass


class SourceContentChanged(ValueError):
    pass


@dataclass(frozen=True)
class Preview:
    image: QImage
    timestamp_us: int | None


def recorded_probe(state, preview, video, image_format):
    container = video.container if video else None
    stream = video.stream if video else None
    audio = next(iter(container.streams.audio), None) if container else None
    return {
        "size_bytes": state[2], "modified_ns": state[3],
        "container": container.format.name if container else image_format,
        "video_stream": stream.index if stream else None,
        "stream_time_base": str(stream.time_base) if stream and stream.time_base else None,
        "stream_start_pts": stream.start_time if stream else None,
        "stream_start_us": (round(stream.start_time * stream.time_base * US)
                            if stream and stream.start_time is not None and stream.time_base else None),
        "first_decoded_us": preview.timestamp_us,
        "pixel_format": stream.codec_context.pix_fmt if stream else preview.image.format().name,
        "audio_codec": audio.codec_context.name if audio else None,
        "engine": f"FFmpeg libavformat {'.'.join(map(str, av.library_versions['libavformat']))}"
                  if stream else "Qt Image I/O",
    }


def dimensions(width: int, height: int):
    if not (0 < width <= 12_000 and 0 < height <= 12_000 and width * height <= MAX_PIXELS):
        raise ValueError(translate("media", "The media exceeds the supported resolution limit (24 megapixels)."))


def source_state(path: Path) -> tuple[int, int, int, int]:
    info = path.stat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(translate("media", "Select a regular media file."))
    if not 0 < info.st_size <= MAX_BYTES:
        raise ValueError(translate("media", "The media must be nonempty and at most 20 GiB."))
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def local_source(path: Path) -> Path:
    path = Path(os.path.abspath(path))
    if os.name == "nt":
        import ctypes

        drive_type = ctypes.windll.kernel32.GetDriveTypeW
        drive_type.argtypes = [ctypes.c_wchar_p]
        drive_type.restype = ctypes.c_uint
        if path.drive.startswith("\\\\") or drive_type(path.anchor) == 4:
            raise ValueError(translate("media", "Copy the media to a local drive before importing it."))
        path = path.resolve(strict=True)
        if path.drive.startswith("\\\\") or drive_type(path.anchor) == 4:
            raise ValueError(translate("media", "Copy the media to a local drive before importing it."))
        return path
    return path.resolve(strict=True)


def inspect_header(header: bytes) -> tuple[str | None, str | None]:
    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png", None
    if header.startswith(b"\xff\xd8\xff"):
        return "jpeg", None
    if header.startswith(b"RIFF") and header[8:12] == b"AVI ":
        return None, "avi"
    if header.startswith(b"\x1a\x45\xdf\xa3"):
        return None, "matroska"
    if header[4:8] in {b"ftyp", b"moov", b"mdat", b"wide", b"free", b"skip"}:
        return None, "mov"
    raise ValueError(translate("media", "Unsupported media. Choose a PNG, JPEG, MP4, MOV, AVI or MKV file."))


def fingerprint(path: Path, cancel: Event, progress: Callable[[int], None]) -> str:
    current = source_state(path)
    digest = hashlib.sha256()
    consumed = 0
    last_percent = -1
    with path.open("rb") as source:
        while block := source.read(1024 * 1024):
            if cancel.is_set():
                raise Cancelled
            consumed += len(block)
            if consumed > current[2]:
                raise ValueError(translate("media", "The source changed while it was being read."))
            digest.update(block)
            percent = consumed * 100 // current[2]
            if percent != last_percent:
                progress(percent)
                last_percent = percent
    if consumed != current[2] or source_state(path) != current:
        raise ValueError(translate("media", "The source changed while it was being read."))
    return digest.hexdigest()


class Video:
    def __init__(self, path: Path, format_name: str):
        self.file: BinaryIO = path.open("rb")
        try:
            self.container = av.open(self.file, format=format_name, mode="r", options={
                "protocol_whitelist": "pipe",
                "enable_drefs": "0",
                "probesize": "5000000",
                "analyzeduration": "5000000",
            }, timeout=(8, 5))
        except BaseException:
            self.file.close()
            raise
        try:
            self.stream = next((stream for stream in self.container.streams.video
                                if not stream.disposition & stream.disposition.attached_pic), None)
            if self.stream is None:
                raise ValueError(translate("media", "No video stream was found."))
            codec = self.stream.codec_context
            dimensions(codec.width, codec.height)
            codec.thread_count = 2
            self.origin = self.stream.start_time
            self.frames = self.container.decode(self.stream)
            self.duration = (round(self.stream.duration * self.stream.time_base * US)
                             if self.stream.duration and self.stream.time_base else self.container.duration)
        except BaseException:
            self.close()
            raise

    def close(self):
        self.container.close()
        self.file.close()

    def timestamp_us(self, frame: av.VideoFrame) -> int:
        if frame.pts is None or not frame.time_base or not self.stream.time_base:
            raise ValueError(translate("media", "The video frame is missing its presentation timestamp."))
        if self.origin is None:
            self.origin = round(frame.pts * frame.time_base / self.stream.time_base)
        return round((frame.pts * frame.time_base - self.origin * self.stream.time_base) * US)

    @staticmethod
    def _preview(frame: av.VideoFrame, timestamp: int) -> Preview:
        dimensions(frame.width, frame.height)
        rgb = frame.reformat(format="rgb24")
        plane = rgb.planes[0]
        image = QImage(memoryview(plane), rgb.width, rgb.height, plane.line_size, QImage.Format.Format_RGB888)
        return Preview(image.copy(), timestamp)

    def next(self) -> Preview | None:
        frame = next(self.frames, None)
        if frame is None:
            return None
        return self._preview(frame, self.timestamp_us(frame))

    def seek_decode(self, target: int):
        base = self.stream.time_base
        if base is None or self.origin is None:
            raise ValueError(translate("media", "The video stream does not support timestamp seeking."))
        self.container.seek(self.origin + int(Fraction(max(0, target), US) / base),
                            stream=self.stream, backward=True)
        self.frames = self.container.decode(self.stream)

    def seek(self, target: int, previous: bool = False) -> Preview | None:
        self.seek_decode(target - int(previous))
        candidate = None
        for index, frame in enumerate(self.frames):
            if index >= MAX_SEEK_FRAMES:
                raise ValueError(translate("media", "Seek exceeded the decode limit. Try a nearby position."))
            timestamp = self.timestamp_us(frame)
            if timestamp >= target:
                if previous and candidate is not None:
                    # Keep the first frame at or after the old position available to Next.
                    from itertools import chain

                    self.frames = chain((frame,), self.frames)
                    return self._preview(*candidate)
                return self._preview(frame, timestamp)
            candidate = frame, timestamp
        return self._preview(*candidate) if candidate else None


class MediaReader:
    """Owned by a single worker queue for the life of the workspace."""

    def __init__(self):
        self.video: Video | None = None
        self.path: Path | None = None
        self.state: tuple[int, int, int, int] | None = None
        self.probe: dict | None = None

    def close(self):
        if self.video is not None:
            self.video.close()
        self.video = None
        self.path = None
        self.state = None
        self.probe = None

    def open(self, path: Path, project_id: str, cancel: Event, progress: Callable[[int], None],
             expected_hash: str | None = None) -> tuple[Asset, Preview]:
        self.close()
        path = local_source(path)
        state = source_state(path)
        # Compare existing sources before parsing so a replacement in another format
        # also follows the explicit recovery flow.
        if expected_hash is not None:
            sha256 = fingerprint(path, cancel, progress)
            if sha256 != expected_hash:
                raise SourceContentChanged("The source contents differ from the imported file.")
        with path.open("rb") as source:
            image_format, video_format = inspect_header(source.read(32))
        if expected_hash is None:
            sha256 = fingerprint(path, cancel, progress)
        if cancel.is_set():
            raise Cancelled
        average_fps = None
        try:
            if image_format:
                file = QFile(str(path))
                if not file.open(QIODevice.OpenModeFlag.ReadOnly):
                    raise OSError(file.errorString())
                reader = QImageReader(file, image_format.encode("ascii"))
                size = reader.size()
                dimensions(size.width(), size.height())
                image = reader.read()
                if image.isNull():
                    raise ValueError(translate("media", "The image could not be decoded."))
                preview = Preview(image, None)
                kind, codec, duration = "image", image_format, None
            else:
                assert video_format is not None
                self.video = Video(path, video_format)
                preview = self.video.next()
                if preview is None:
                    raise ValueError(translate("media", "The video contains no decodable frames."))
                kind, codec, duration = "video", self.video.stream.codec_context.name, self.video.duration
                estimated_rate = self.video.stream.average_rate
                if estimated_rate and estimated_rate > 0:
                    average_fps = float(estimated_rate)
            if cancel.is_set():
                raise Cancelled
            if source_state(path) != state:
                raise ValueError(translate("media", "The source changed while it was being read."))
            self.probe = recorded_probe(state, preview, self.video, image_format)
        except BaseException:
            self.close()
            raise
        self.path, self.state = path, state
        asset = Asset(str(uuid4()), project_id, path, sha256, kind, preview.image.width(),
                      preview.image.height(), duration, codec, average_fps)
        return asset, preview

    def frame(self, target: int | None = None, previous: bool = False) -> Preview | None:
        if self.video is None or self.path is None:
            return None
        if source_state(self.path) != self.state:
            raise ValueError(translate("media", "The source changed. Reopen the original file or relink it."))
        result = self.video.next() if target is None else self.video.seek(target, previous)
        if source_state(self.path) != self.state:
            raise ValueError(translate("media", "The source changed. Reopen the original file or relink it."))
        return result
