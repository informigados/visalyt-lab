from pathlib import Path

from PySide6.QtCore import QByteArray, Qt
from PySide6.QtGui import QColor, QFontDatabase, QIcon, QPainter, QPalette, QPixmap
from PySide6.QtSvg import QSvgRenderer

ASSETS = Path(__file__).with_name("assets")
COLORS = {
    "dark": dict(base="#0b1324", panel="#121f32", nav="#101a2b", well="#16253a", line="#26364d",
                 text="#f0f5fc", muted="#a0b1c8", accent="#20d6b2", tint="#123b40", inverse="#061b20",
                 canvas="#080f1c", grid="#142237", warn="#e9b349"),
    "light": dict(base="#f4f7fa", panel="#ffffff", nav="#ffffff", well="#edf3f7", line="#d8e2ec",
                  text="#15243a", muted="#4d6078", accent="#087f72", tint="#daf1ed", inverse="#ffffff",
                  canvas="#edf3f8", grid="#dce6ef", warn="#775000"),
}
PATHS = {
    "dashboard": "M3 4h8v7H3zM14 4h7v11h-7zM3 14h8v6H3zM14 18h7v2h-7z",
    "history": "M4 5v5h5m-5 0a8 8 0 1 1 1 8m7-10v5l4 2",
    "help": "M12 22a10 10 0 1 1 0-20 10 10 0 0 1 0 20zM9 9a3 3 0 1 1 4 3c-1 .6-1 1-1 2m0 3v.1",
    "check": "M4 12l5 5L20 6",
    "warning": "M12 3 2.5 20h19zM12 9v4m0 3v.1",
    "workspace": "M8 3H3v5m13-5h5v5m0 8v5h-5m-8 0H3v-5m9-9v10M7 12h10",
    "folder": "M3 7a2 2 0 0 1 2-2h5l2 2h7a2 2 0 0 1 2 2v9H3z",
    "media": "M3 4h18v16H3zM10 8l6 4-6 4z",
    "compare": "M3 4h8v16H3zM13 4h8v16h-8z",
    "settings": "M4 7h16M4 17h16M8 4v6m8 4v6",
    "plus": "M12 5v14M5 12h14",
    "minus": "M5 12h14",
    "download": "M12 3v12m-4-4 4 4 4-4M4 16v5h16v-5",
    "restore": "M4 11a8 8 0 1 1 1 6M4 5v6h6m2-3v4l3 2",
    "trash": "M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13M10 10v6m4-6v6",
    "pan": "m5 3 13 10-6 1-3 6z",
    "point": "M12 7v10m-5-5h10M12 3v1m0 16v1M3 12h1m16 0h1",
    "distance": "m3 16 13-13 5 5-13 13zM8 11l3 3m0-6 2 2m1-5 3 3",
    "angle": "M19 4 5 19h15m-9-6a8 8 0 0 1 2 6",
    "area": "M12 4 3 20h18z",
    "ratio": "M7 4v5m-2-2h4m7 8h4m-15 5L19 4",
    "calibration": "M3 12h18M3 7v10m18-10v10M9 9v6m6-6v6",
    "note": "M4 4h16v12H9l-5 4zM8 8h8m-8 4h5",
    "motion": "M3 18h18M3 6v12m3-3 4-5 4 3 6-7",
    "ai": "M12 2v4m0 12v4M2 12h4m12 0h4M5 5l3 3m8 8 3 3m0-14-3 3m-8 8-3 3m7-11 3 4-3 4-3-4z",
    "report": "M5 3h9l5 5v13H5zM14 3v6h5M8 12h8m-8 4h8",
    "region": "M3 4h5m3 0h2m3 0h5v5m0 3v2m0 3v3h-5m-3 0h-2m-3 0H3v-4m0-3v-2m0-3V4",
    "prev": "M5 5v14m14-14-11 7 11 7z",
    "next": "M19 5v14M5 5l11 7-11 7z",
    "play": "m8 5 11 7-11 7z",
    "pause": "M9 5v14m6-14v14",
    "fit": "M9 3H3v6m12-6h6v6m0 6v6h-6m-6 0H3v-6",
    "theme": "M12 3v2m0 14v2M3 12h2m14 0h2M5.6 5.6 7 7m10 10 1.4 1.4m0-12.8L17 7 7 17l-1.4 1.4M12 7a5 5 0 1 0 0 10 5 5 0 0 0 0-10z",
    "shield": "M12 3 4 6v6c0 5 8 9 8 9s8-4 8-9V6zM8 12l3 3 5-6",
    "panel": "M3 4h18v16H3zM15 4v16",
    "moon": "M21 14A9 9 0 0 1 10 3a9 9 0 1 0 11 11z",
    "language": "M4 5h12M10 3v2m4 0c-1 6-5 10-10 12m2-9c1 3 4 6 7 7m1 5 4-9 4 9m-6-3h4",
    "copy": "M8 8h12v13H8zM4 16V3h12",
    "link": "m10 14 4-4m-6 5-2 2a3 3 0 1 1-4-4l4-4a3 3 0 0 1 4 0m4 6a3 3 0 0 0 4 0l4-4a3 3 0 1 0-4-4l-2 2",
    "edit": "M4 16 16 4l4 4L8 20H4zM13 7l4 4",
    "archive": "M3 4h18v5H3zm2 5v11h14V9m-9 4h4",
    "save": "M4 3h13l3 3v15H4zM8 3v6h8V3M8 21v-8h8v8",
    "more": "M4 12h.1m7.9 0h.1m7.9 0h.1",
    "sound": "M4 9h4l4-4v14l-4-4H4zm11 0a4 4 0 0 1 0 6m2-8a7 7 0 0 1 0 10",
}


def glyph(name: str, color: str, size: int = 18) -> QIcon:
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
           f'<path d="{PATHS[name]}" fill="none" stroke="{color}" stroke-width="1.6" '
           'stroke-linecap="round" stroke-linejoin="round"/></svg>')
    pixmap = QPixmap(size * 2, size * 2)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    QSvgRenderer(QByteArray(svg.encode())).render(painter)
    painter.end()
    pixmap.setDevicePixelRatio(2)
    return QIcon(pixmap)


def action_icon(widget, name):
    widget.setProperty("actionIcon", name)
    color = widget.palette().color(QPalette.ColorRole.ButtonText)
    widget.setIcon(glyph(name, color.name()))
    return widget


def apply(app, colors: dict[str, str]):
    c = colors
    palette = QPalette()
    for role, color in {
        "Window": c["base"], "WindowText": c["text"], "Base": c["panel"],
        "AlternateBase": c["well"], "Text": c["text"], "Button": c["panel"],
        "ButtonText": c["text"], "Highlight": c["accent"], "HighlightedText": c["inverse"],
        "PlaceholderText": c["muted"], "ToolTipBase": c["panel"], "ToolTipText": c["text"],
    }.items():
        palette.setColor(getattr(QPalette.ColorRole, role), QColor(color))
    app.setPalette(palette)
    for widget in app.allWidgets():
        name = widget.property("actionIcon")
        if name:
            color = c["inverse"] if widget.property("role") == "primary" else c["muted"]
            widget.setIcon(glyph(name, color))
    fixed_font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont).family()
    app.setStyleSheet(f"""
        QWidget {{font-size: 13px; color:{c['text']};}}
        QMainWindow, QDialog {{background:{c['base']};}}
        #top, #nav {{background:{c['nav']};}}
        #top {{border-bottom:1px solid {c['line']};}}
        #nav {{border-right:1px solid {c['line']};}}
        #footer {{border-top:1px solid {c['line']};}}
        #aiFramePreview {{background:{c['canvas']}; border:1px solid {c['line']}; border-radius:8px; color:{c['muted']};}}
        QLabel[role="muted"], QLabel[role="caption"] {{color:{c['muted']};}}
        QLabel[role="caption"] {{font-size:11px; font-weight:600;}}
        QLabel[role="accent"] {{color:{c['accent']}; font-weight:700;}}
        QLabel[role="title"] {{font-size:29px; font-weight:700;}}
        QLabel[role="section"] {{font-size:14px; font-weight:700;}}
        QLabel[role="emptyTitle"] {{font-size:23px; font-weight:700;}}
        QLabel[role="mono"] {{font-family:'{fixed_font}'; font-size:12px; color:{c['muted']};}}
        QLabel[role="big"] {{font-size:23px; font-weight:700; color:{c['accent']};}}
        QLabel[role="warn"] {{color:{c['warn']};}}
        QFrame[role="card"] {{background:{c['panel']}; border:1px solid {c['line']}; border-radius:10px;}}
        #separator {{background:{c['line']}; min-height:1px; max-height:1px;}}
        QPushButton, QComboBox, QLineEdit, QDoubleSpinBox {{
            background:{c['panel']}; border:1px solid {c['line']}; border-radius:6px;
            padding:6px 10px; min-height:18px;
        }}
        QPushButton {{font-weight:600;}}
        QCheckBox::indicator:unchecked {{width:13px; height:13px; border:1px solid {c['muted']}; border-radius:3px;}}
        QPushButton:hover, QComboBox:hover {{background:{c['well']};}}
        QPushButton:focus, QComboBox:focus, QListWidget:focus, QLineEdit:focus, QSlider:focus {{
            border:1px solid {c['accent']};
        }}
        QPushButton:disabled {{color:{c['muted']}; background:{c['base']};}}
        QPushButton[role="primary"]:enabled {{
            background:{c['accent']}; color:{c['inverse']}; border-color:{c['accent']};
        }}
        QPushButton[role="primary"]:hover {{border-color:{c['text']};}}
        QPushButton[role="nav"] {{text-align:left; border-color:transparent; background:transparent; padding:9px 10px;}}
        QPushButton[role="nav"]:hover, QPushButton[role="tool"]:hover {{background:{c['well']};}}
        QPushButton[role="nav"]:checked, QPushButton[role="tool"]:checked {{
            background:{c['tint']}; color:{c['accent']}; border-color:{c['tint']};
        }}
        QPushButton[role="nav"]:focus, QPushButton[role="tool"]:focus {{border-color:{c['accent']};}}
        QPushButton[role="tool"] {{padding:4px; min-height:24px; background:transparent; border-color:transparent;}}
        QListWidget {{background:{c['panel']}; border:1px solid {c['line']}; border-radius:7px; outline:0;}}
        QListWidget::item {{padding:8px; border-bottom:1px solid {c['line']};}}
        QListWidget::item:selected {{background:{c['tint']}; color:{c['text']};}}
        QListWidget::item:hover {{background:{c['well']};}}
        QPlainTextEdit {{background:{c['panel']}; border:1px solid {c['line']}; border-radius:7px; padding:7px;}}
        QPlainTextEdit:focus {{border-color:{c['accent']};}}
        QScrollArea {{border:none; background:transparent;}}
        QScrollBar:vertical {{background:{c['base']}; width:9px;}}
        QScrollBar::handle:vertical {{background:{c['line']}; border-radius:4px; min-height:18px;}}
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{height:0;}}
        QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{background:{c['base']};}}
        QSlider::groove:horizontal {{height:5px; background:{c['line']}; border-radius:2px;}}
        QSlider::sub-page:horizontal {{background:{c['accent']}; border-radius:2px;}}
        QSlider::handle:horizontal {{background:{c['accent']}; width:12px; margin:-4px 0; border-radius:6px;}}
        QProgressBar {{border:1px solid {c['line']}; border-radius:4px; background:{c['well']}; text-align:center;}}
        QProgressBar::chunk {{background:{c['accent']}; border-radius:3px;}}
        QSplitter::handle {{background:transparent;}}
        QSplitter::handle:hover {{background:{c['line']};}}
        QTabWidget::pane {{border:1px solid {c['line']}; border-radius:8px; background:{c['panel']};}}
        QTabBar::tab {{color:{c['muted']}; padding:8px 8px; border-bottom:2px solid transparent;}}
        QTabBar::tab:selected {{color:{c['accent']}; border-color:{c['accent']}; font-weight:600;}}
        QTabBar::tab:hover {{color:{c['text']}; background:{c['well']};}}
    """)
