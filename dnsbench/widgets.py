"""Widgets dibujados a mano de la interfaz: tarjetas, progreso, podio y gráfica."""
from __future__ import annotations

import math
import time
from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPalette,
    QPen,
)
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QStyledItemDelegate,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from . import theme
from .engine import CATEGORIES, Phase, Status, is_hijacking

# Rol de los datos de una celda con su «tono» de color (success, danger, muted…) y con el
# puesto del podio de la fila. Se resuelven al pintar, así que siguen el tema actual.
TONE_ROLE = Qt.UserRole + 10
RANK_ROLE = Qt.UserRole + 11

STATUS_TONE = {
    Status.PENDING: "faint",
    Status.TESTING: "accent",
    Status.CDN: "cdn",
    Status.DONE: "success",
    Status.DEAD: "danger",
    Status.CANCELLED: "warning",
    Status.ELIMINATED: "muted",
}

# (clave, etiqueta, atributo de color del tema)
SERIES = [
    ("cached", "Cacheado", "cached"),
    ("uncached", "No cacheado", "uncached"),
    ("dotcom", ".com", "dotcom"),
    ("cdn_ms", "CDN", "cdn"),
]


def fmt_ms(value: float | None) -> str:
    return f"{value:.1f}" if value is not None else "—"


def fmt_duration(seconds: float) -> str:
    seconds = int(round(seconds))
    if seconds < 60:
        return f"{seconds} s"
    minutes, seconds = divmod(seconds, 60)
    if minutes < 60:
        return f"{minutes} min {seconds:02d} s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours} h {minutes:02d} min"


def font_variant(base: QFont, scale: float = 1.0, weight: QFont.Weight | None = None) -> QFont:
    font = QFont(base)
    font.setPointSizeF(base.pointSizeF() * scale)
    if weight is not None:
        font.setWeight(weight)
    return font


def draw_rank_badge(p: QPainter, center: QPointF, diameter: float, rank: int) -> None:
    """Medalla redonda con el puesto (1 oro, 2 plata, 3 bronce)."""
    p.save()
    p.setPen(Qt.NoPen)
    p.setBrush(theme.current().rank_color(rank))
    p.drawEllipse(center, diameter / 2, diameter / 2)
    p.setFont(font_variant(p.font(), diameter / 24, QFont.Bold))
    p.setPen(QColor(24, 22, 18))
    p.drawText(QRectF(center.x() - diameter / 2, center.y() - diameter / 2, diameter, diameter),
               Qt.AlignCenter, str(rank))
    p.restore()


def draw_chip(p: QPainter, x: float, y_center: float, text: str, color: QColor, font: QFont,
              align_right: bool = False) -> float:
    """Etiqueta redondeada con fondo suave del color dado. Devuelve su anchura."""
    fm = QFontMetricsF(font)
    width = fm.horizontalAdvance(text) + 16
    height = fm.height() + 4
    rect = QRectF(x - width if align_right else x, y_center - height / 2, width, height)
    background = QColor(color)
    background.setAlphaF(0.16)
    p.save()
    p.setPen(Qt.NoPen)
    p.setBrush(background)
    p.drawRoundedRect(rect, height / 2, height / 2)
    p.setFont(font)
    p.setPen(color)
    p.drawText(rect, Qt.AlignCenter, text)
    p.restore()
    return width


def rounded_bar(p: QPainter, rect: QRectF, color: QColor) -> None:
    if rect.width() <= 0:
        return
    radius = min(rect.height() / 2, rect.width() / 2)
    p.setPen(Qt.NoPen)
    p.setBrush(color)
    p.drawRoundedRect(rect, radius, radius)


def nice_scale(max_value: float, target_ticks: int = 5) -> tuple[float, float]:
    """Paso y máximo «redondos» para el eje de la gráfica."""
    if max_value <= 0:
        return 1.0, 5.0
    raw = max_value / target_ticks
    magnitude = 10 ** math.floor(math.log10(raw))
    for m in (1, 2, 2.5, 5, 10):
        step = m * magnitude
        if max_value / step <= target_ticks:
            break
    return step, math.ceil(max_value / step) * step


# --- Contenedores ---


class Card(QFrame):
    """Panel con fondo, borde redondeado y título opcional."""

    def __init__(self, title: str | None = None, margins: int = 16):
        super().__init__()
        self.setObjectName("Card")
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(margins, margins - 2, margins, margins)
        self.body.setSpacing(12)
        self.header = QHBoxLayout()
        self.header.setSpacing(8)
        if title:
            self.title = QLabel(title)
            self.title.setObjectName("CardTitle")
            self.header.addWidget(self.title)
            self.header.addStretch(1)
            self.body.addLayout(self.header)


# --- Delegados de las tablas ---


class ToneDelegate(QStyledItemDelegate):
    """Colorea el texto de las celdas según su tono (ver TONE_ROLE)."""

    def initStyleOption(self, option, index) -> None:
        super().initStyleOption(option, index)
        tone = index.data(TONE_ROLE)
        if tone:
            color = theme.current().tone(tone)
            option.palette.setColor(QPalette.Text, color)
            option.palette.setColor(QPalette.HighlightedText, color)


class ResultsDelegate(ToneDelegate):
    """Además del tono, tiñe las filas del podio y dibuja la medalla en la primera columna."""

    def paint(self, painter: QPainter, option, index) -> None:
        rank = index.data(RANK_ROLE)
        if rank:
            tint = theme.current().rank_color(rank)
            tint.setAlphaF(0.13)
            painter.fillRect(option.rect, tint)
        super().paint(painter, option, index)
        if rank and index.column() == 0:
            painter.save()
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setFont(option.font)
            draw_rank_badge(painter, QPointF(option.rect.center()) + QPointF(0.5, 0.5), 22, rank)
            painter.restore()


# --- Progreso ---


@dataclass
class _Stage:
    title: str
    color: str
    rounds: int = 0
    current: int = 0
    done: int = 0
    per_round: int = 0
    # pending, active, done, skipped o stopped
    state: str = "pending"
    caption: str = ""


class ProgressPanel(QWidget):
    """Progreso total y, debajo, las dos fases (clasificación y final) como pasos.

    Cada fase se dibuja como una fila de segmentos, uno por ronda: los completados en
    color, el de la ronda en curso llenándose y con un pulso, y los pendientes en gris.
    """

    STAGE_TOP = 52
    SEGMENT_H = 8

    def __init__(self):
        super().__init__()
        self._stages = {
            Phase.PRE: _Stage("Clasificación", "dotcom"),
            Phase.FINAL: _Stage("Final", "accent"),
        }
        self._done = 0
        self._total = 0
        self._running = False
        self._started = 0.0
        self._status = "Listo para empezar"
        self._pulse = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(40)
        self._timer.timeout.connect(self._tick)
        self.setMinimumHeight(self.STAGE_TOP + 40)

    # --- Estado ---

    def plan(self, pre_rounds: int, final_rounds: int) -> None:
        """Muestra las fases previstas (antes de empezar)."""
        if self._running:
            return
        for phase, rounds in ((Phase.PRE, pre_rounds), (Phase.FINAL, final_rounds)):
            stage = self._stages[phase]
            stage.rounds, stage.current, stage.done, stage.per_round = rounds, 0, 0, 0
            stage.state = "pending" if rounds else "skipped"
            stage.caption = ""
        self._done = self._total = 0
        self._status = "Listo para empezar"
        self.update()

    def start(self, pre_rounds: int, final_rounds: int) -> None:
        self._running = False
        self.plan(pre_rounds, final_rounds)
        self._running = True
        self._started = time.monotonic()
        self._status = "Comprobando servidores…"
        self._timer.start()

    def set_total(self, done: int, total: int) -> None:
        self._done, self._total = done, total
        elapsed = time.monotonic() - self._started
        if done and elapsed > 3 and done < total:
            remaining = elapsed * (total - done) / done
            self._status = f"{fmt_duration(elapsed)} · quedan ~{fmt_duration(remaining)}"
        else:
            self._status = fmt_duration(elapsed)
        self.update()

    def set_phase(self, phase: str, current: int, rounds: int, done: int, per_round: int) -> None:
        stage = self._stages[phase]
        if rounds == 0:
            stage.state, stage.caption = "skipped", ""
            self.update()
            return
        stage.rounds, stage.current, stage.done, stage.per_round = rounds, current, done, per_round
        stage.state = "done" if current == rounds and done == per_round else "active"
        pre = self._stages[Phase.PRE]
        if phase == Phase.PRE:
            stage.caption = f"{per_round} servidores"
        else:
            stage.caption = (f"{per_round} servidores" if pre.state == "skipped"
                             else f"{per_round} finalistas")
            if pre.state == "active":
                pre.state = "done"
        self.update()

    def finish(self, cancelled: bool) -> None:
        self._running = False
        self._timer.stop()
        elapsed = fmt_duration(time.monotonic() - self._started)
        if cancelled:
            for stage in self._stages.values():
                if stage.state == "active":
                    stage.state = "stopped"
            self._status = f"Detenida tras {elapsed}"
        else:
            self._done = self._total = max(self._total, 1)
            self._status = f"Completada en {elapsed}"
        self.update()

    def _tick(self) -> None:
        self._pulse = (self._pulse + 0.035) % 1.0
        self.update()

    # --- Dibujo ---

    def paintEvent(self, event) -> None:
        t = theme.current()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w = self.width()
        base = self.font()
        bold = font_variant(base, 1.0, QFont.DemiBold)
        small = font_variant(base, 0.92)

        fraction = self._done / self._total if self._total else 0.0
        complete = not self._running and self._total and self._done >= self._total

        # Cabecera: «Progreso 59 %» a la izquierda, tiempo a la derecha.
        p.setFont(bold)
        p.setPen(t.color("text"))
        p.drawText(QRectF(0, 0, w, 22), Qt.AlignLeft | Qt.AlignVCenter, "Progreso")
        x = QFontMetricsF(bold).horizontalAdvance("Progreso") + 10
        p.setPen(t.color("success" if complete else "accent"))
        p.drawText(QRectF(x, 0, w, 22), Qt.AlignLeft | Qt.AlignVCenter, f"{fraction * 100:.0f} %")
        p.setFont(small)
        p.setPen(t.color("text_muted"))
        p.drawText(QRectF(0, 0, w, 22), Qt.AlignRight | Qt.AlignVCenter, self._status)

        track = QRectF(0, 30, w, 6)
        rounded_bar(p, track, t.color("border"))
        rounded_bar(p, QRectF(track.x(), track.y(), track.width() * fraction, track.height()),
                    t.color("success" if complete else "accent"))

        gap = 48
        stage_w = (w - gap) / 2
        for k, phase in enumerate((Phase.PRE, Phase.FINAL)):
            rect = QRectF(k * (stage_w + gap), self.STAGE_TOP, stage_w, 40)
            self._paint_stage(p, self._stages[phase], rect, k + 1, bold, small)

        # Flecha entre las dos fases.
        cx, cy = stage_w + gap / 2, self.STAGE_TOP + 30 + self.SEGMENT_H / 2
        pen = QPen(t.color("text_faint"), 2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        path = QPainterPath(QPointF(cx - 10, cy))
        path.lineTo(cx + 8, cy)
        path.moveTo(cx + 3, cy - 5)
        path.lineTo(cx + 8, cy)
        path.lineTo(cx + 3, cy + 5)
        p.drawPath(path)

    def _paint_stage(self, p: QPainter, stage: _Stage, rect: QRectF, number: int,
                     bold: QFont, small: QFont) -> None:
        t = theme.current()
        color = t.color(stage.color)
        center = QPointF(rect.x() + 11, rect.y() + 11)
        radius = 11.0

        # Círculo del paso.
        p.save()
        if stage.state == "active":
            ring = QColor(color)
            ring.setAlphaF(0.45 * (1 - self._pulse))
            p.setPen(Qt.NoPen)
            p.setBrush(ring)
            p.drawEllipse(center, radius + 6 * self._pulse, radius + 6 * self._pulse)
        fill = {"active": color, "done": t.color("success"), "stopped": t.color("warning")}
        if stage.state in fill:
            p.setPen(Qt.NoPen)
            p.setBrush(fill[stage.state])
            p.drawEllipse(center, radius, radius)
            if stage.state == "done":
                pen = QPen(QColor("white"), 2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
                p.setPen(pen)
                path = QPainterPath(QPointF(center.x() - 4.5, center.y() + 0.5))
                path.lineTo(center.x() - 1.2, center.y() + 3.8)
                path.lineTo(center.x() + 4.8, center.y() - 3.5)
                p.setBrush(Qt.NoBrush)
                p.drawPath(path)
            else:
                p.setFont(font_variant(bold, 0.85))
                p.setPen(QColor("white"))
                p.drawText(QRectF(center.x() - radius, center.y() - radius, 2 * radius, 2 * radius),
                           Qt.AlignCenter, str(number))
        else:
            pen = QPen(t.color("border_strong"), 1.5)
            if stage.state == "skipped":
                pen.setStyle(Qt.DashLine)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(center, radius - 0.75, radius - 0.75)
            p.setFont(font_variant(bold, 0.85))
            p.setPen(t.color("text_faint"))
            p.drawText(QRectF(center.x() - radius, center.y() - radius, 2 * radius, 2 * radius),
                       Qt.AlignCenter, "–" if stage.state == "skipped" else str(number))
        p.restore()

        # Título, etiqueta con el número de servidores y contador de rondas.
        inactive = stage.state in ("pending", "skipped")
        p.setFont(bold)
        p.setPen(t.color("text_muted" if inactive else "text"))
        title_x = rect.x() + 2 * radius + 9
        p.drawText(QRectF(title_x, rect.y(), rect.width(), 22), Qt.AlignLeft | Qt.AlignVCenter,
                   stage.title)
        if stage.caption:
            chip_x = title_x + QFontMetricsF(bold).horizontalAdvance(stage.title) + 10
            draw_chip(p, chip_x, center.y(), stage.caption, t.color("text_muted"), small)

        if stage.state == "skipped":
            counter, counter_color = "sin clasificación", t.color("text_faint")
        elif stage.state == "pending":
            counter, counter_color = f"0/{stage.rounds}", t.color("text_faint")
        else:
            counter, counter_color = f"{stage.current}/{stage.rounds}", t.color("text")
        p.setFont(bold if not inactive else small)
        p.setPen(counter_color)
        p.drawText(QRectF(rect.x(), rect.y(), rect.width(), 22), Qt.AlignRight | Qt.AlignVCenter,
                   counter)

        # Segmentos: uno por ronda.
        bar = QRectF(rect.x(), rect.y() + 30, rect.width(), self.SEGMENT_H)
        empty = t.color("border")
        if stage.state == "skipped":
            pen = QPen(t.color("border_strong"), 1.5, Qt.DashLine)
            p.setPen(pen)
            p.drawLine(QPointF(bar.left(), bar.center().y()), QPointF(bar.right(), bar.center().y()))
            return
        rounds = max(stage.rounds, 1)
        if stage.state == "done":
            progress = float(rounds)
        elif stage.state == "pending":
            progress = 0.0
        else:
            progress = stage.current - 1 + (stage.done / stage.per_round if stage.per_round else 0)
        seg_gap = 3.0
        seg_w = (bar.width() - (rounds - 1) * seg_gap) / rounds
        if seg_w < 5:
            # Demasiadas rondas para dibujarlas por separado: barra continua.
            rounded_bar(p, bar, empty)
            rounded_bar(p, QRectF(bar.x(), bar.y(), bar.width() * progress / rounds, bar.height()),
                        color)
            return
        for i in range(rounds):
            seg = QRectF(bar.x() + i * (seg_w + seg_gap), bar.y(), seg_w, bar.height())
            rounded_bar(p, seg, empty)
            filled = min(max(progress - i, 0.0), 1.0)
            if filled > 0:
                rounded_bar(p, QRectF(seg.x(), seg.y(), seg.width() * filled, seg.height()), color)
            if stage.state == "active" and i == stage.current - 1:
                glow = QColor(color)
                glow.setAlphaF(0.25 + 0.25 * math.sin(self._pulse * 2 * math.pi))
                p.setPen(QPen(glow, 2))
                p.setBrush(Qt.NoBrush)
                p.drawRoundedRect(seg.adjusted(-1.5, -1.5, 1.5, 1.5), 5, 5)


# --- Podio ---


class Podium(QWidget):
    """Los tres servidores recomendados, con su puntuación y la comparación con el DNS actual."""

    TILE_H = 108
    FOOTER_H = 30

    def __init__(self):
        super().__init__()
        self._entries: list[dict] = []
        self._footer = ""
        self._footer_tone = "muted"
        self.setMinimumHeight(self.TILE_H + self.FOOTER_H)
        self.setVisible(False)

    def set_results(self, entries: list[dict], footer: str = "", footer_tone: str = "muted") -> None:
        self._entries = entries
        self._footer, self._footer_tone = footer, footer_tone
        self.setVisible(bool(entries))
        self.update()

    def paintEvent(self, event) -> None:
        t = theme.current()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        base = self.font()
        bold = font_variant(base, 1.05, QFont.DemiBold)
        small = font_variant(base, 0.9)
        big = font_variant(base, 2.0, QFont.Bold)
        gap = 12
        tile_w = (self.width() - 2 * gap) / 3

        for k, e in enumerate(self._entries[:3]):
            rect = QRectF(k * (tile_w + gap) + 0.5, 0.5, tile_w - 1, self.TILE_H - 1)
            rank_color = t.rank_color(e["rank"])
            path = QPainterPath()
            path.addRoundedRect(rect, 12, 12)
            p.fillPath(path, t.color("surface_alt"))
            glow = QColor(rank_color)
            glow.setAlphaF(0.16 if t.dark else 0.14)
            fade = QColor(rank_color)
            fade.setAlphaF(0.0)
            gradient = QLinearGradient(rect.topLeft(), rect.bottomLeft())
            gradient.setColorAt(0, glow)
            gradient.setColorAt(1, fade)
            p.fillPath(path, gradient)
            border = QColor(rank_color)
            border.setAlphaF(0.55)
            p.setPen(QPen(border, 1))
            p.setBrush(Qt.NoBrush)
            p.drawPath(path)

            draw_rank_badge(p, QPointF(rect.x() + 32, rect.y() + 32), 34, e["rank"])
            text_x = rect.x() + 60
            text_w = rect.right() - text_x - 12
            p.setFont(bold)
            p.setPen(t.color("text"))
            name = QFontMetricsF(bold).elidedText(e["name"], Qt.ElideRight, text_w)
            p.drawText(QRectF(text_x, rect.y() + 12, text_w, 22), Qt.AlignLeft | Qt.AlignVCenter, name)
            addresses = [a for a in (e["address"] if e["name"] != e["address"] else None,
                                     e.get("secondary")) if a]
            if addresses:
                # Primaria y, si la hay, la otra IP del mismo servicio (secundaria).
                p.setFont(small)
                p.setPen(t.color("text_muted"))
                p.drawText(QRectF(text_x, rect.y() + 34, text_w, 18), Qt.AlignLeft | Qt.AlignVCenter,
                           QFontMetricsF(small).elidedText("  ·  ".join(addresses), Qt.ElideRight, text_w))

            # Puntuación grande abajo a la izquierda.
            p.setFont(big)
            p.setPen(t.color("text"))
            score = f"{e['score']:.1f}"
            score_rect = QRectF(rect.x() + 18, rect.bottom() - 50, tile_w, 40)
            p.drawText(score_rect, Qt.AlignLeft | Qt.AlignVCenter, score)
            unit_x = score_rect.x() + QFontMetricsF(big).horizontalAdvance(score) + 5
            p.setFont(small)
            p.setPen(t.color("text_muted"))
            p.drawText(QRectF(unit_x, score_rect.y() + 6, 80, 40), Qt.AlignLeft | Qt.AlignVCenter,
                       "ms")

            # Comparación con el DNS actual abajo a la derecha.
            chip_y = rect.bottom() - 30
            chip_font = font_variant(base, 0.88, QFont.DemiBold)
            if e.get("system"):
                draw_chip(p, rect.right() - 14, chip_y, "Tu DNS actual", t.color("accent"),
                          chip_font, align_right=True)
            elif e.get("delta") is not None:
                pct = abs(e["delta"]) * 100
                if pct < 0.5:
                    text, color = "igual que tu DNS", t.color("text_muted")
                elif e["delta"] > 0:
                    text, color = f"−{pct:.0f} % vs tu DNS", t.color("success")
                else:
                    text, color = f"+{pct:.0f} % vs tu DNS", t.color("warning")
                draw_chip(p, rect.right() - 14, chip_y, text, color, chip_font, align_right=True)

        if self._footer:
            p.setFont(small)
            p.setPen(t.tone(self._footer_tone))
            text = QFontMetricsF(small).elidedText(self._footer, Qt.ElideRight, self.width())
            p.drawText(QRectF(2, self.TILE_H + 6, self.width(), self.FOOTER_H - 6),
                       Qt.AlignLeft | Qt.AlignVCenter, text)


# --- Gráfica ---


def sort_key(s: dict) -> tuple:
    """Primero el podio en orden, después por puntuación y por último por latencia cacheada."""
    rank = s.get("rank") or float("inf")
    score = s.get("score")
    cached = s["cached"]["median"]
    return (rank, score is None, score or 0.0, cached is None, cached or 0.0)


def server_label(summary: dict) -> str:
    if summary["name"] == summary["address"]:
        return summary["address"]
    return f'{summary["name"]}  ({summary["address"]})'


def _series_value(s: dict, key: str) -> float | None:
    return s["cdn_ms"] if key == "cdn_ms" else s[key]["median"]


class BarChart(QWidget):
    """Barras horizontales: mediana de cada tipo de consulta y tiempo hasta el CDN."""

    MARGIN = 18
    LEGEND_H = 26
    AXIS_H = 26
    LABEL_W = 250
    SCORE_W = 170
    ROW_H = 70
    BAR_H = 9
    BAR_GAP = 5

    def __init__(self):
        super().__init__()
        self._rows: list[dict] = []
        self._eliminated = 0
        self._hover = -1
        self.setMouseTracking(True)

    def set_data(self, summaries: list[dict]) -> None:
        # Los descartados en la clasificación no se dibujan: sus datos son solo de las
        # pre-consultas y no compiten en la final. Quedan en la pestaña Tabla.
        self._rows = sorted((s for s in summaries if s["status"] != Status.ELIMINATED),
                            key=sort_key)
        self._eliminated = len(summaries) - len(self._rows)
        footer = self.ROW_H if self._eliminated else 0
        self.setMinimumHeight(self._rows_top() + len(self._rows) * self.ROW_H + footer + self.MARGIN)
        self.update()

    def _rows_top(self) -> int:
        return self.MARGIN + self.LEGEND_H + self.AXIS_H

    def _row_at(self, y: float) -> int:
        n = int((y - self._rows_top()) // self.ROW_H)
        return n if 0 <= n < len(self._rows) and y >= self._rows_top() else -1

    def mouseMoveEvent(self, event) -> None:
        row = self._row_at(event.position().y())
        if row != self._hover:
            self._hover = row
            self.update()
        if row >= 0:
            QToolTip.showText(event.globalPosition().toPoint(), self._tooltip(self._rows[row]), self)
        else:
            QToolTip.hideText()

    def leaveEvent(self, event) -> None:
        self._hover = -1
        self.update()

    @staticmethod
    def _tooltip(s: dict) -> str:
        lines = [f"<b>{server_label(s)}</b>", f"Estado: {s['status']}"]
        for key, label, _ in SERIES[:3]:
            stats = s[key]
            lines.append(f"{label}: mediana {fmt_ms(stats['median'])} ms · p90 {fmt_ms(stats['p90'])} ms")
        lines.append(f"CDN: {fmt_ms(s['cdn_ms'])} ms")
        if s["reliability"] is not None:
            lines.append(f"Fiabilidad: {s['reliability']:.0f} %")
        if s.get("score") is not None:
            lines.append(f"Puntuación: <b>{s['score']:.1f} ms</b>")
        if s.get("note"):
            lines.append(s["note"])
        return "<br>".join(lines)

    def paintEvent(self, event) -> None:
        t = theme.current()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), t.color("surface"))
        base = self.font()
        bold = font_variant(base, 1.0, QFont.DemiBold)
        small = font_variant(base, 0.86)
        score_font = font_variant(base, 1.35, QFont.Bold)

        if not self._rows:
            self._paint_empty(p, base, bold)
            return

        width = self.width()
        self._paint_legend(p, small)

        value_w = QFontMetricsF(small).horizontalAdvance("000.0 ms") + 8
        bar_x = self.MARGIN + self.LABEL_W
        score_x = width - self.MARGIN - self.SCORE_W
        bar_max_w = max(40.0, score_x - 20 - bar_x - value_w)
        values = sorted(v for s in self._rows for key, _, _ in SERIES
                        if (v := _series_value(s, key)) is not None)
        # Un servidor muy lento no debe aplastar al resto: la escala se corta en ~3 veces
        # la mediana de todos los valores y las barras más largas llevan una marca de corte.
        axis_max = max(values, default=1.0)
        if values:
            axis_max = min(axis_max, 3 * values[len(values) // 2])
        step, top_value = nice_scale(axis_max)

        top = self._rows_top()
        bottom = top + len(self._rows) * self.ROW_H

        # Eje: marcas arriba y líneas verticales muy suaves.
        p.setFont(small)
        grid = t.color("border")
        n_ticks = int(round(top_value / step))
        for k in range(n_ticks + 1):
            x = bar_x + bar_max_w * k * step / top_value
            p.setPen(QPen(grid, 1, Qt.DashLine if k else Qt.SolidLine))
            p.drawLine(QPointF(x, top - 4), QPointF(x, bottom))
            p.setPen(t.color("text_faint"))
            label = f"{k * step:g}" + (" ms" if k == n_ticks else "")
            p.drawText(QRectF(x - 40, top - self.AXIS_H, 80, self.AXIS_H - 6),
                       Qt.AlignHCenter | Qt.AlignBottom, label)

        for n, s in enumerate(self._rows):
            row_top = top + n * self.ROW_H
            row = QRectF(0, row_top, width, self.ROW_H)
            rank = s.get("rank")
            if rank:
                tint = t.rank_color(rank)
                tint.setAlphaF(0.10)
                p.fillRect(row, tint)
                p.fillRect(QRectF(0, row_top + 8, 3, self.ROW_H - 16), t.rank_color(rank))
            if n == self._hover:
                p.fillRect(row, t.color("raised", 0.55))
            p.setPen(QPen(t.color("border"), 1))
            p.drawLine(QPointF(self.MARGIN, row.bottom() - 0.5), QPointF(width - self.MARGIN, row.bottom() - 0.5))

            # Nombre y dirección.
            label_x = self.MARGIN + 34
            label_w = self.LABEL_W - 44
            if rank:
                draw_rank_badge(p, QPointF(self.MARGIN + 12, row.center().y()), 24, rank)
            name = s["name"] if s["name"] != s["address"] else s["address"]
            p.setFont(bold)
            p.setPen(t.color("text" if s["status"] != Status.DEAD else "text_muted"))
            p.drawText(QRectF(label_x, row_top + 10, label_w, 24), Qt.AlignLeft | Qt.AlignVCenter,
                       QFontMetricsF(bold).elidedText(name, Qt.ElideRight, label_w))
            if s["name"] != s["address"]:
                p.setFont(small)
                p.setPen(t.color("text_muted"))
                p.drawText(QRectF(label_x, row_top + 34, label_w, 20), Qt.AlignLeft | Qt.AlignVCenter,
                           s["address"])

            # Barras.
            bars = [(_series_value(s, key), t.color(attr)) for key, _, attr in SERIES]
            if all(v is None for v, _ in bars):
                draw_chip(p, bar_x, row.center().y(), s["status"],
                          t.tone(STATUS_TONE.get(s["status"])), small)
            else:
                block_h = len(bars) * self.BAR_H + (len(bars) - 1) * self.BAR_GAP
                y = row.center().y() - block_h / 2
                p.setFont(small)
                for k, (value, color) in enumerate(bars):
                    if value is None and k == len(bars) - 1:
                        # El CDN se mide al acabar las rondas (para no interferir con las
                        # consultas): mientras tanto, un hueco punteado que lo explica.
                        self._paint_cdn_placeholder(p, s, bar_x, y, small)
                    if value is not None:
                        clipped = value > top_value
                        bar_w = max(3.0, min(value, top_value) / top_value * bar_max_w)
                        rounded_bar(p, QRectF(bar_x, y, bar_w, self.BAR_H), color)
                        if clipped:
                            # Marca de corte: dos rayas inclinadas del color del fondo.
                            p.setPen(QPen(t.color("surface"), 2))
                            for dx in (-12, -7):
                                x0 = bar_x + bar_w + dx
                                p.drawLine(QPointF(x0, y + self.BAR_H + 1), QPointF(x0 + 4, y - 1))
                        p.setPen(t.color("text_muted"))
                        p.drawText(QRectF(bar_x + bar_w + 6, y - 4, value_w, self.BAR_H + 8),
                                   Qt.AlignLeft | Qt.AlignVCenter, f"{value:.1f} ms")
                    y += self.BAR_H + self.BAR_GAP

            # Columna derecha: puntuación, aviso o estado.
            right = width - self.MARGIN
            if is_hijacking(s):
                draw_chip(p, right, row.center().y(), "⚠ Secuestra NXDOMAIN", t.color("warning"),
                          small, align_right=True)
            elif s.get("score") is not None:
                p.setFont(score_font)
                p.setPen(t.color("text"))
                p.drawText(QRectF(score_x, row_top + 8, self.SCORE_W, 30),
                           Qt.AlignRight | Qt.AlignVCenter, f"{s['score']:.1f} ms")
                p.setFont(small)
                p.setPen(t.color("text_muted"))
                p.drawText(QRectF(score_x, row_top + 36, self.SCORE_W, 18),
                           Qt.AlignRight | Qt.AlignVCenter, "puntuación")
            elif s.get("note"):
                p.setFont(small)
                p.setPen(t.color("text_muted"))
                p.drawText(QRectF(score_x - 20, row_top + 6, self.SCORE_W + 20, self.ROW_H - 12),
                           Qt.AlignRight | Qt.AlignVCenter | Qt.TextWordWrap, s["note"])
            elif any(v is not None for v, _ in bars):
                draw_chip(p, right, row.center().y(), s["status"],
                          t.tone(STATUS_TONE.get(s["status"])), small, align_right=True)

        if self._eliminated:
            p.setFont(small)
            p.setPen(t.color("text_muted"))
            p.drawText(QRectF(self.MARGIN, bottom, width - 2 * self.MARGIN, self.ROW_H), Qt.AlignCenter,
                       f"{self._eliminated} servidores descartados en la clasificación · "
                       "sus datos están en la pestaña Tabla")

    def _paint_cdn_placeholder(self, p: QPainter, s: dict, x: float, y: float, font: QFont) -> None:
        t = theme.current()
        if s["status"] == Status.CDN:
            text, color = "midiendo CDN…", t.color("cdn")
        elif s["status"] in (Status.PENDING, Status.TESTING):
            text, color = "CDN: se mide al terminar las rondas", t.color("text_faint")
        elif s["status"] == Status.CANCELLED:
            text, color = "CDN: no medido (prueba detenida)", t.color("text_faint")
        else:
            text, color = "CDN: sin datos", t.color("text_faint")
        width = 26.0
        pen = QPen(t.color("cdn", 0.6) if s["status"] == Status.CDN else t.color("border_strong"),
                   1.2, Qt.DashLine)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(QRectF(x + 0.5, y + 0.5, width, self.BAR_H - 1), 3, 3)
        p.setFont(font)
        p.setPen(color)
        p.drawText(QRectF(x + width + 6, y - 4, 400, self.BAR_H + 8), Qt.AlignLeft | Qt.AlignVCenter, text)

    def _paint_legend(self, p: QPainter, font: QFont) -> None:
        t = theme.current()
        x = self.MARGIN
        y = self.MARGIN
        p.setFont(font)
        fm = QFontMetricsF(font)
        for _, label, attr in SERIES:
            text = "Conexión al CDN" if attr == "cdn" else f"{label} (mediana)"
            rounded_bar(p, QRectF(x, y + 7, 10, 10), t.color(attr))
            p.setPen(t.color("text_muted"))
            p.drawText(QRectF(x + 16, y, 300, 24), Qt.AlignLeft | Qt.AlignVCenter, text)
            x += 16 + fm.horizontalAdvance(text) + 22
        p.setPen(t.color("text_faint"))
        p.drawText(QRectF(x, y, self.width() - x - self.MARGIN, 24), Qt.AlignRight | Qt.AlignVCenter,
                   "Menos es mejor")

    def _paint_empty(self, p: QPainter, base: QFont, bold: QFont) -> None:
        t = theme.current()
        center = QPointF(self.width() / 2, max(self.height() / 2 - 30, 90))
        # Dibujo sencillo: tres barras de distinta longitud dentro de un círculo.
        p.setPen(Qt.NoPen)
        p.setBrush(t.color("surface_alt"))
        p.drawEllipse(center, 46, 46)
        for k, (length, attr) in enumerate(((44, "cached"), (30, "uncached"), (20, "dotcom"))):
            rounded_bar(p, QRectF(center.x() - 22, center.y() - 15 + k * 12, length, 7), t.color(attr))
        p.setFont(font_variant(bold, 1.15))
        p.setPen(t.color("text"))
        p.drawText(QRectF(0, center.y() + 58, self.width(), 26), Qt.AlignCenter, "Aún no hay resultados")
        p.setFont(base)
        p.setPen(t.color("text_muted"))
        p.drawText(QRectF(0, center.y() + 86, self.width(), 22), Qt.AlignCenter,
                   "Marca los servidores que quieres comparar y pulsa «Iniciar prueba».")
