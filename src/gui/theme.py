"""Colours, text size and focus styling.

Every text/background pair below meets WCAG AA (4.5:1) and every control
border 3:1; tests/test_gui.py checks it. When the system asks for high
contrast, none of this is applied and the system's own colours are used.
"""

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

from src.paths import resource_dir

LIGHT = {
    "window": "#f3f4f6", "card": "#ffffff", "text": "#1a1c20", "muted": "#4d535c",
    "border": "#747b85", "accent": "#0b5cad", "accent_hover": "#084a8c", "on_accent": "#ffffff",
    "hover": "#e4e7eb", "success": "#17663a", "error": "#b3261e", "warning": "#7a4b00",
}
DARK = {
    "window": "#17191d", "card": "#22252b", "text": "#f0f2f5", "muted": "#b8bec8",
    "border": "#868e9a", "accent": "#8ab8ff", "accent_hover": "#b0cfff", "on_accent": "#0b1a2e",
    "hover": "#343942", "success": "#7ddc9f", "error": "#ffb4ab", "warning": "#ffcf7a",
}

_SCHEMES = {"light": Qt.ColorScheme.Light, "dark": Qt.ColorScheme.Dark}
_base_point_size: float | None = None


def high_contrast(app: QApplication) -> bool:
    try:
        # Named, not chained: PySide deletes the child with a temporary parent.
        hints = app.styleHints()
        accessibility = hints.accessibility()
        return accessibility.contrastPreference() == Qt.ContrastPreference.HighContrast
    except AttributeError:   # Qt older than 6.10
        return False


def apply(app: QApplication, mode: str, text_scale: int) -> None:
    global _base_point_size
    if _base_point_size is None:
        _base_point_size = max(app.font().pointSizeF(), 10.0)
        app.setStyle("Fusion")
    size = _base_point_size * max(100, min(200, text_scale)) / 100

    font = app.font()
    font.setPointSizeF(size)
    app.setFont(font)
    app.styleHints().setColorScheme(_SCHEMES.get(mode, Qt.ColorScheme.Unknown))

    fonts = f"""
        * {{ font-size: {size:.1f}pt; }}
        #heading {{ font-size: {size * 1.25:.1f}pt; font-weight: 600; }}
        #title, #fieldLabel {{ font-weight: 600; }}
    """
    if high_contrast(app):
        app.setPalette(QPalette())
        app.setStyleSheet(fonts)
        return

    # The system reports its scheme a moment after a change, so an explicit
    # choice is used directly. "system" is re-applied when the report arrives.
    scheme = _SCHEMES.get(mode) or app.styleHints().colorScheme()
    c = DARK if scheme == Qt.ColorScheme.Dark else LIGHT
    app.setPalette(_palette(c))
    app.setStyleSheet(fonts + _stylesheet(c))


def _palette(c: dict) -> QPalette:
    role = QPalette.ColorRole
    palette = QPalette()
    for r, key in (
        (role.Window, "window"), (role.WindowText, "text"), (role.Base, "card"),
        (role.AlternateBase, "window"), (role.Text, "text"), (role.Button, "card"),
        (role.ButtonText, "text"), (role.Highlight, "accent"), (role.Accent, "accent"),
        (role.HighlightedText, "on_accent"), (role.Link, "accent"),
        (role.PlaceholderText, "muted"), (role.ToolTipBase, "card"), (role.ToolTipText, "text"),
    ):
        palette.setColor(r, QColor(c[key]))
    for r in (role.Text, role.ButtonText, role.WindowText):
        palette.setColor(QPalette.ColorGroup.Disabled, r, QColor(c["muted"]))
    return palette


def _stylesheet(c: dict) -> str:
    images = {"theme": "dark" if c is DARK else "light", "assets": (resource_dir() / "assets").as_posix()}
    return """
        QPushButton { background: %(card)s; color: %(text)s; border: 1px solid %(border)s;
                      border-radius: 6px; padding: 6px 14px; margin: 2px; }
        QPushButton:hover { background: %(hover)s; }
        QPushButton:focus { border: 3px solid %(accent)s; padding: 4px 12px; }
        QPushButton:disabled { color: %(muted)s; border-style: dashed; }
        QPushButton#primary { background: %(accent)s; color: %(on_accent)s; border-color: %(accent)s;
                              font-weight: 600; padding: 10px 28px; }
        QPushButton#primary:hover { background: %(accent_hover)s; }
        QPushButton#primary:focus { border: 3px solid %(text)s; padding: 8px 26px; }
        QLineEdit, QPlainTextEdit { background: %(card)s; border: 1px solid %(border)s;
                                    border-radius: 6px; padding: 6px; }
        QLineEdit:focus, QPlainTextEdit:focus { border: 2px solid %(accent)s; padding: 5px; }
        QCheckBox { border: 2px solid transparent; border-radius: 4px; padding: 4px; }
        QCheckBox:focus { border-color: %(accent)s; }
        QCheckBox::indicator { width: 18px; height: 18px; border: 2px solid %(border)s;
                               border-radius: 4px; background: %(card)s; }
        QCheckBox::indicator:checked { background: %(accent)s; border-color: %(accent)s;
                                       image: url("%(assets)s/check-%(theme)s.png"); }
        QComboBox { background: %(card)s; border: 1px solid %(border)s; border-radius: 6px;
                    padding: 6px 10px; }
        QComboBox:focus { border: 3px solid %(accent)s; padding: 4px 8px; }
        QComboBox::drop-down { border: none; width: 26px; }
        QComboBox::down-arrow { image: url("%(assets)s/arrow-%(theme)s.png"); width: 14px; height: 14px; }
        QProgressBar { background: %(window)s; border: 1px solid %(border)s; border-radius: 4px; }
        QProgressBar::chunk { background: %(accent)s; border-radius: 3px; }
        QScrollArea { border: none; background: transparent; }
        #listBody { background: transparent; }
        #card, #banner { background: %(card)s; border: 1px solid %(border)s; border-radius: 8px; }
        #card:focus { border: 3px solid %(accent)s; }
        #muted { color: %(muted)s; }
        QLabel[tone="success"] { color: %(success)s; font-weight: 600; }
        QLabel[tone="error"] { color: %(error)s; font-weight: 600; }
        QLabel[tone="warning"] { color: %(warning)s; font-weight: 600; }
        QLabel[tone="active"] { color: %(accent)s; font-weight: 600; }
        QLabel[tone="muted"] { color: %(muted)s; font-weight: 600; }
    """ % {**c, **images}


def set_tone(label, tone: str) -> None:
    """Colour a label by meaning. The wording must carry the meaning too."""
    if label.property("tone") != tone:
        label.setProperty("tone", tone)
        label.style().unpolish(label)
        label.style().polish(label)
