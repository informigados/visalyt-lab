import sys
from pathlib import Path

from PySide6.QtCore import QEasingCurve, QObject, QProcess, Slot, QVariantAnimation
from PySide6.QtWidgets import QProgressBar

from .theme import ASSETS

CUES = ("started", "progress", "completed", "failed")


class TaskSounds(QObject):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.player = QProcess(self)
        self.player.setStandardOutputFile(QProcess.nullDevice())
        self.player.setStandardErrorFile(QProcess.nullDevice())
        self.player.finished.connect(self.play_pending)
        self.pending = None
        candidates = ["/usr/bin/afplay"] if sys.platform == "darwin" else [
            "/usr/bin/pw-play", "/usr/bin/paplay", "/usr/bin/aplay",
        ]
        self.program = next((name for name in candidates if Path(name).is_file()), None)

    def play(self, cue):
        if cue not in CUES:
            return
        sound = str(ASSETS / f"task-{cue}.wav")
        if sys.platform == "win32":
            import winsound

            try:
                winsound.PlaySound(sound, winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
            except RuntimeError:
                pass
        elif self.program:
            if self.player.state() == QProcess.ProcessState.NotRunning:
                self.player.start(self.program, [sound])
            elif cue in {"completed", "failed"}:
                self.pending = cue

    def play_pending(self, *_):
        cue, self.pending = self.pending, None
        if cue is not None:
            self.play(cue)

    def stop(self):
        self.pending = None
        if sys.platform == "win32":
            import winsound

            try:
                winsound.PlaySound(None, 0)
            except RuntimeError:
                pass
        elif self.player.state() != QProcess.ProcessState.NotRunning:
            self.player.kill()


class TaskProgress(QProgressBar):
    """Presents reported progress, with optional interpolation between updates."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.animated = True
        self.active = False
        self.undetermined = False
        self.transition = QVariantAnimation(self)
        self.transition.setDuration(150)
        self.transition.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.transition.valueChanged.connect(self.setValue)

    def start_task(self, *, undetermined=False):
        self.transition.stop()
        self.active = True
        self.undetermined = undetermined
        self.setRange(0, 0 if undetermined else 100)
        self.setValue(0)
        self.setVisible(not undetermined or self.animated)

    @Slot(int)
    def report(self, value):
        if not self.active or self.undetermined:
            return
        value = max(self.minimum(), min(value, self.maximum()))
        self.transition.stop()
        displayed = self.value()
        if self.animated and value > displayed:
            self.transition.setStartValue(displayed)
            self.transition.setEndValue(value)
            self.transition.start()
        else:
            self.setValue(value)

    def end_task(self):
        self.active = False
        self.transition.stop()
        self.hide()

    def set_animated(self, enabled):
        self.animated = enabled
        if not enabled and self.transition.state() == QVariantAnimation.State.Running:
            value = self.transition.endValue()
            self.transition.stop()
            self.setValue(value)
        if self.active and self.undetermined:
            self.setVisible(enabled)
