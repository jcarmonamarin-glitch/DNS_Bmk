"""Tema visual: colores, hoja de estilo, fuente e icono de la aplicación.

Sigue el modo claro/oscuro del sistema y cambia en caliente si el usuario lo cambia.
Los widgets dibujados a mano (gráfica, progreso, podio) leen los colores de `current()`
cada vez que se pintan, así que se adaptan solos.
"""
from __future__ import annotations

import tempfile
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QObject, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontDatabase,
    QGuiApplication,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPalette,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import QApplication


@dataclass(frozen=True)
class Theme:
    dark: bool
    window: str
    surface: str
    surface_alt: str
    row_alt: str
    raised: str
    border: str
    border_strong: str
    text: str
    text_muted: str
    text_faint: str
    accent: str
    accent_hover: str
    accent_text: str
    success: str
    danger: str
    warning: str
    # Series de la gráfica.
    cached: str
    uncached: str
    dotcom: str
    cdn: str
    # Podio.
    gold: str
    silver: str
    bronze: str

    def color(self, name: str, alpha: float | None = None) -> QColor:
        color = QColor(getattr(self, name))
        if alpha is not None:
            color.setAlphaF(alpha)
        return color

    def rank_color(self, rank: int) -> QColor:
        return QColor((self.gold, self.silver, self.bronze)[rank - 1])

    def tone(self, tone: str | None) -> QColor:
        """Color de texto para un «tono» semántico (success, danger, muted…)."""
        return {
            "success": self.color("success"),
            "danger": self.color("danger"),
            "warning": self.color("warning"),
            "accent": self.color("accent"),
            "muted": self.color("text_muted"),
            "faint": self.color("text_faint"),
            "cdn": self.color("cdn"),
        }.get(tone or "", self.color("text"))


DARK = Theme(
    dark=True,
    window="#0d1016",
    surface="#151922",
    surface_alt="#1b202b",
    row_alt="#181d26",
    raised="#232a37",
    border="#252c38",
    border_strong="#394253",
    text="#e8ebf2",
    text_muted="#98a2b5",
    text_faint="#5c6578",
    accent="#5b8cff",
    accent_hover="#7ba3ff",
    accent_text="#ffffff",
    success="#3ccb8b",
    danger="#ff6b7a",
    warning="#f5a524",
    cached="#3ccb8b",
    uncached="#5b8cff",
    dotcom="#b28cff",
    cdn="#f5a524",
    gold="#f2c14e",
    silver="#b9c3d2",
    bronze="#de8f60",
)

LIGHT = Theme(
    dark=False,
    window="#f2f4f8",
    surface="#ffffff",
    surface_alt="#f5f7fb",
    row_alt="#fafbfd",
    raised="#eceff5",
    border="#e2e6ee",
    border_strong="#c9d0dc",
    text="#151a25",
    text_muted="#5b6477",
    text_faint="#a1a9b8",
    accent="#2f6bff",
    accent_hover="#4d82ff",
    accent_text="#ffffff",
    success="#12a06a",
    danger="#e5484d",
    warning="#d48800",
    cached="#12a06a",
    uncached="#2f6bff",
    dotcom="#8b5cf6",
    cdn="#e08a00",
    gold="#d9a21b",
    silver="#8f9bb0",
    bronze="#c4703d",
)

_current = DARK


def current() -> Theme:
    return _current


# --- Iconos generados (para la hoja de estilo) ---


def _draw_check(p: QPainter, size: float, color: QColor) -> None:
    pen = QPen(color, size * 0.14, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    p.setPen(pen)
    path = QPainterPath(QPointF(size * 0.24, size * 0.52))
    path.lineTo(size * 0.43, size * 0.70)
    path.lineTo(size * 0.77, size * 0.32)
    p.drawPath(path)


def _draw_chevron(p: QPainter, size: float, color: QColor, up: bool) -> None:
    pen = QPen(color, size * 0.14, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    p.setPen(pen)
    y1, y2 = (size * 0.62, size * 0.36) if up else (size * 0.38, size * 0.64)
    path = QPainterPath(QPointF(size * 0.25, y1))
    path.lineTo(size * 0.5, y2)
    path.lineTo(size * 0.75, y1)
    p.drawPath(path)


def _write_assets(theme: Theme) -> dict[str, str]:
    """Dibuja los iconos de la hoja de estilo en una carpeta temporal (con versión @2x)."""
    folder = Path(tempfile.gettempdir()) / f"dnsbenchmark-theme-{'dark' if theme.dark else 'light'}"
    folder.mkdir(exist_ok=True)
    painters = {
        "check": (16, lambda p, s: _draw_check(p, s, QColor("#ffffff"))),
        "up": (10, lambda p, s: _draw_chevron(p, s, theme.color("text_muted"), True)),
        "down": (10, lambda p, s: _draw_chevron(p, s, theme.color("text_muted"), False)),
        "up-off": (10, lambda p, s: _draw_chevron(p, s, theme.color("text_faint"), True)),
        "down-off": (10, lambda p, s: _draw_chevron(p, s, theme.color("text_faint"), False)),
    }
    paths = {}
    for name, (size, draw) in painters.items():
        for scale, suffix in ((1, ""), (2, "@2x"), (3, "@3x")):
            pixmap = QPixmap(size * scale, size * scale)
            pixmap.fill(Qt.transparent)
            p = QPainter(pixmap)
            p.setRenderHint(QPainter.Antialiasing)
            draw(p, size * scale)
            p.end()
            pixmap.save(str(folder / f"{name}{suffix}.png"))
        paths[name] = (folder / f"{name}.png").as_posix()
    return paths


# --- Hoja de estilo ---


def _stylesheet(t: Theme, a: dict[str, str]) -> str:
    accent_soft = t.color("accent", 0.22).name(QColor.HexArgb)
    accent_disabled = t.color("accent", 0.35).name(QColor.HexArgb)
    danger_soft = t.color("danger", 0.12).name(QColor.HexArgb)
    return f"""
QWidget {{ color: {t.text}; }}
QMainWindow, QDialog {{ background: {t.window}; }}
QToolTip {{
    background: {t.raised}; color: {t.text}; border: 1px solid {t.border_strong};
    border-radius: 6px; padding: 6px 8px;
}}

/* Tarjetas */
QFrame#Card {{ background: {t.surface}; border: 1px solid {t.border}; border-radius: 12px; }}
QLabel#CardTitle {{ font-size: 11.5pt; font-weight: 600; }}
QLabel#Muted {{ color: {t.text_muted}; }}
QLabel#Badge {{
    background: {t.raised}; color: {t.text_muted}; border-radius: 9px;
    padding: 2px 9px; font-size: 8.5pt; font-weight: 600;
}}
QLabel#FormLabel {{ color: {t.text_muted}; }}
QLabel#Error {{ color: {t.danger}; }}

/* Botones */
QPushButton {{
    background: {t.surface_alt}; border: 1px solid {t.border}; border-radius: 8px;
    padding: 6px 12px; font-weight: 500;
}}
QPushButton:hover {{ background: {t.raised}; border-color: {t.border_strong}; }}
QPushButton:pressed {{ background: {t.border}; }}
QPushButton:disabled {{ color: {t.text_faint}; background: {t.surface}; border-color: {t.border}; }}
QPushButton#Primary {{
    background: {t.accent}; color: {t.accent_text}; border: none;
    padding: 10px 18px; font-weight: 600; font-size: 10.5pt;
}}
QPushButton#Primary:hover {{ background: {t.accent_hover}; }}
QPushButton#Primary:disabled {{ background: {accent_disabled}; color: {t.accent_text}; }}
QPushButton#Danger {{
    background: transparent; color: {t.danger}; border: 1px solid {t.danger};
    padding: 10px 18px; font-weight: 600; font-size: 10.5pt;
}}
QPushButton#Danger:hover {{ background: {danger_soft}; }}
QPushButton#Danger:disabled {{ color: {t.text_faint}; border-color: {t.border}; }}
QFrame#SegmentBox {{ background: {t.surface_alt}; border: 1px solid {t.border}; border-radius: 9px; }}
QPushButton#Segment {{
    background: transparent; border: none; border-radius: 7px;
    padding: 5px 16px; color: {t.text_muted}; font-weight: 600;
}}
QPushButton#Segment:hover {{ color: {t.text}; }}
QPushButton#Segment:checked {{ background: {t.raised}; color: {t.text}; }}

/* Campos */
QSpinBox, QLineEdit, QPlainTextEdit {{
    background: {t.surface_alt}; border: 1px solid {t.border}; border-radius: 8px;
    padding: 5px 8px; selection-background-color: {t.accent}; selection-color: {t.accent_text};
}}
QSpinBox:hover, QLineEdit:hover, QPlainTextEdit:hover {{ border-color: {t.border_strong}; }}
QSpinBox:focus, QLineEdit:focus, QPlainTextEdit:focus {{ border-color: {t.accent}; }}
QSpinBox:disabled {{ color: {t.text_faint}; background: {t.surface}; }}
QSpinBox::up-button, QSpinBox::down-button {{
    subcontrol-origin: border; width: 22px; border: none; background: transparent;
}}
QSpinBox::up-button {{ subcontrol-position: top right; margin: 3px 3px 0 0; }}
QSpinBox::down-button {{ subcontrol-position: bottom right; margin: 0 3px 3px 0; }}
QSpinBox::up-button:hover, QSpinBox::down-button:hover {{ background: {t.raised}; border-radius: 4px; }}
QSpinBox::up-arrow {{ image: url("{a['up']}"); width: 10px; height: 10px; }}
QSpinBox::down-arrow {{ image: url("{a['down']}"); width: 10px; height: 10px; }}
QSpinBox::up-arrow:disabled, QSpinBox::up-arrow:off {{ image: url("{a['up-off']}"); }}
QSpinBox::down-arrow:disabled, QSpinBox::down-arrow:off {{ image: url("{a['down-off']}"); }}

/* Tablas */
QTableView {{
    background: {t.surface}; alternate-background-color: {t.row_alt};
    border: 1px solid {t.border}; border-radius: 8px; gridline-color: transparent;
    selection-background-color: {accent_soft}; selection-color: {t.text};
}}
QTableView#Flat {{ border: none; }}
QTableView::item {{ padding: 0 8px; border: none; }}
QTableView::item:hover {{ background: {t.raised}; }}
QTableView::item:selected {{ background: {accent_soft}; color: {t.text}; }}
QTableView::indicator {{
    width: 16px; height: 16px; border-radius: 5px;
    border: 1.5px solid {t.border_strong}; background: {t.surface_alt};
}}
QTableView::indicator:hover {{ border-color: {t.accent}; }}
QTableView::indicator:checked {{ background: {t.accent}; border-color: {t.accent}; image: url("{a['check']}"); }}
QHeaderView {{ background: transparent; }}
QHeaderView::section {{
    background: {t.surface}; color: {t.text_muted}; border: none;
    border-bottom: 1px solid {t.border}; padding: 7px 8px; font-weight: 600; font-size: 9pt;
}}
QHeaderView::section:hover {{ color: {t.text}; }}
QTableCornerButton::section {{ background: {t.surface}; border: none; }}

/* Barras de desplazamiento */
QScrollArea {{ background: transparent; border: none; }}
QScrollBar:vertical {{ background: transparent; width: 12px; margin: 2px; }}
QScrollBar:horizontal {{ background: transparent; height: 12px; margin: 2px; }}
QScrollBar::handle {{ background: {t.border_strong}; border-radius: 4px; }}
QScrollBar::handle:vertical {{ min-height: 32px; margin: 0 2px; }}
QScrollBar::handle:horizontal {{ min-width: 32px; margin: 2px 0; }}
QScrollBar::handle:hover {{ background: {t.text_faint}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

QSplitter::handle {{ background: transparent; }}
QStatusBar {{ background: {t.window}; color: {t.text_muted}; border-top: 1px solid {t.border}; }}
QStatusBar::item {{ border: none; }}
QStatusBar QLabel {{ color: {t.text_muted}; padding: 0 8px; }}
QDialogButtonBox QPushButton {{ min-width: 90px; }}
"""


def _palette(t: Theme) -> QPalette:
    pal = QPalette()
    roles = {
        QPalette.Window: t.window,
        QPalette.WindowText: t.text,
        QPalette.Base: t.surface,
        QPalette.AlternateBase: t.row_alt,
        QPalette.Text: t.text,
        QPalette.Button: t.surface_alt,
        QPalette.ButtonText: t.text,
        QPalette.BrightText: t.danger,
        QPalette.Highlight: t.accent,
        QPalette.HighlightedText: t.accent_text,
        QPalette.ToolTipBase: t.raised,
        QPalette.ToolTipText: t.text,
        QPalette.PlaceholderText: t.text_muted,
        QPalette.Link: t.accent,
        QPalette.LinkVisited: t.accent,
        QPalette.Light: t.raised,
        QPalette.Midlight: t.border_strong,
        QPalette.Mid: t.border,
        QPalette.Dark: t.window,
        QPalette.Shadow: "#000000",
    }
    for role, value in roles.items():
        pal.setColor(role, QColor(value))
    for role in (QPalette.Text, QPalette.WindowText, QPalette.ButtonText):
        pal.setColor(QPalette.Disabled, role, QColor(t.text_faint))
    return pal


def _pick_font() -> QFont:
    families = set(QFontDatabase.families())
    for family in ("Segoe UI Variable Text", "Segoe UI", "Inter", "SF Pro Text", "Cantarell"):
        if family in families:
            font = QFont(family)
            break
    else:
        font = QApplication.font()
    font.setPointSizeF(9.5)
    return font


def make_app_icon() -> QIcon:
    """Icono de la aplicación: un indicador de velocidad sobre un degradado."""
    icon = QIcon()
    for size in (16, 24, 32, 48, 64, 128, 256):
        pixmap = QPixmap(size, size)
        pixmap.fill(Qt.transparent)
        p = QPainter(pixmap)
        p.setRenderHint(QPainter.Antialiasing)
        gradient = QLinearGradient(0, 0, size, size)
        gradient.setColorAt(0, QColor("#5b8cff"))
        gradient.setColorAt(1, QColor("#8b5cf6"))
        p.setPen(Qt.NoPen)
        p.setBrush(gradient)
        p.drawRoundedRect(QRectF(0, 0, size, size), size * 0.22, size * 0.22)
        # Arco del indicador.
        pen = QPen(QColor(255, 255, 255, 235), max(1.5, size * 0.09), Qt.SolidLine, Qt.RoundCap)
        p.setPen(pen)
        arc = QRectF(size * 0.2, size * 0.26, size * 0.6, size * 0.6)
        p.drawArc(arc, 200 * 16, -220 * 16)
        # Aguja.
        center = arc.center()
        pen.setWidthF(max(1.5, size * 0.08))
        p.setPen(pen)
        p.drawLine(center, QPointF(center.x() + size * 0.17, center.y() - size * 0.15))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#ffffff"))
        p.drawEllipse(center, size * 0.06, size * 0.06)
        p.end()
        icon.addPixmap(pixmap)
    return icon


def _draw_icon(p: QPainter, name: str, size: float, color: QColor) -> None:
    pen = QPen(color, size * 0.11, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    c = size / 2
    if name == "play":
        path = QPainterPath(QPointF(size * 0.3, size * 0.2))
        path.lineTo(size * 0.82, c)
        path.lineTo(size * 0.3, size * 0.8)
        path.closeSubpath()
        p.setPen(QPen(color, size * 0.08, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(color)
        p.drawPath(path)
    elif name == "stop":
        p.setPen(Qt.NoPen)
        p.setBrush(color)
        p.drawRoundedRect(QRectF(size * 0.24, size * 0.24, size * 0.52, size * 0.52), size * 0.1, size * 0.1)
    elif name == "plus":
        p.setPen(pen)
        p.drawLine(QPointF(c, size * 0.2), QPointF(c, size * 0.8))
        p.drawLine(QPointF(size * 0.2, c), QPointF(size * 0.8, c))
    elif name == "refresh":
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        rect = QRectF(size * 0.2, size * 0.2, size * 0.6, size * 0.6)
        p.drawArc(rect, 70 * 16, 290 * 16)
        head = QPainterPath(QPointF(size * 0.5, size * 0.06))
        head.lineTo(size * 0.66, size * 0.2)
        head.lineTo(size * 0.5, size * 0.34)
        p.drawPath(head)
    elif name == "download":
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawLine(QPointF(c, size * 0.14), QPointF(c, size * 0.62))
        head = QPainterPath(QPointF(size * 0.3, size * 0.44))
        head.lineTo(c, size * 0.64)
        head.lineTo(size * 0.7, size * 0.44)
        p.drawPath(head)
        p.drawLine(QPointF(size * 0.2, size * 0.84), QPointF(size * 0.8, size * 0.84))


def icon(name: str, color: QColor | str) -> QIcon:
    """Icono vectorial sencillo (play, stop, plus, refresh, download) del color dado."""
    color = QColor(color)
    result = QIcon()
    for size in (16, 24, 32, 48):
        pixmap = QPixmap(size, size)
        pixmap.fill(Qt.transparent)
        p = QPainter(pixmap)
        p.setRenderHint(QPainter.Antialiasing)
        _draw_icon(p, name, size, color)
        p.end()
        result.addPixmap(pixmap)
    return result


_manager: "ThemeManager | None" = None


def on_change(callback) -> None:
    """Llama a callback cada vez que cambia el tema (y no hace nada si no hay tema)."""
    if _manager is not None:
        _manager.changed.connect(callback)


class ThemeManager(QObject):
    """Aplica el tema y lo vuelve a aplicar si cambia el modo claro/oscuro del sistema."""

    changed = Signal()

    def __init__(self, app: QApplication):
        super().__init__(app)
        global _manager
        _manager = self
        self._app = app
        app.setStyle("Fusion")
        app.setFont(_pick_font())
        app.setWindowIcon(make_app_icon())
        hints = QGuiApplication.styleHints()
        hints.colorSchemeChanged.connect(lambda *_: self.apply())
        self.apply()

    @staticmethod
    def _system_is_dark() -> bool:
        scheme = QGuiApplication.styleHints().colorScheme()
        if scheme == Qt.ColorScheme.Dark:
            return True
        if scheme == Qt.ColorScheme.Light:
            return False
        return QGuiApplication.palette().color(QPalette.Window).lightness() < 128

    def apply(self) -> None:
        global _current
        _current = DARK if self._system_is_dark() else LIGHT
        self._app.setPalette(_palette(_current))
        self._app.setStyleSheet(_stylesheet(_current, _write_assets(_current)))
        self.changed.emit()
