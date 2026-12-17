"""Interfaz gráfica (PySide6) de DNS Benchmark."""
from __future__ import annotations

import json
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed

from PySide6.QtCore import QObject, QRectF, QSettings, Qt, QThread, QTimer, Signal, Slot
from PySide6.QtGui import QColor, QPainter, QPalette
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .engine import (
    CATEGORIES,
    FINALISTS,
    QUALIFYING_FRACTION,
    Benchmark,
    Status,
    check_server,
    exclusion_reason,
    is_hijacking,
    is_tie,
    parse_address,
    recommend,
    score_servers,
)
from .sources import ADGUARD_PAGE, Candidate, fetch_adguard_providers
from .servers import default_server_list, parse_server_lines, with_current_system_servers

# Oro, plata y bronce para los tres servidores recomendados.
RANK_COLORS = [QColor("#d4a017"), QColor("#9aa4ae"), QColor("#c07a3a")]
CACHED_COLOR = QColor("#2e9d5b")
UNCACHED_COLOR = QColor("#3478c6")
DOTCOM_COLOR = QColor("#8e5bb5")
CDN_COLOR = QColor("#e08a1e")
DEAD_COLOR = QColor("#c0392b")
WARNING_COLOR = QColor("#d35400")
CATEGORY_STYLE = {
    "cached": ("Cacheado", CACHED_COLOR),
    "uncached": ("No cacheado", UNCACHED_COLOR),
    "dotcom": (".com", DOTCOM_COLOR),
}


def fmt_ms(value: float | None) -> str:
    return f"{value:.1f}" if value is not None else "—"


def rank_tint(rank: int) -> QColor:
    """Color de fondo suave para la fila de un servidor recomendado (rank empieza en 1)."""
    color = QColor(RANK_COLORS[rank - 1])
    color.setAlpha(60)
    return color


def server_label(summary: dict) -> str:
    if summary["name"] == summary["address"]:
        return summary["address"]
    return f'{summary["name"]}  ({summary["address"]})'


class BenchmarkWorker(QObject):
    """Ejecuta el Benchmark en un hilo aparte y reenvía su avance como señales."""

    progress = Signal(int, int)
    server_updated = Signal(int, object)
    message = Signal(str)
    finished = Signal()

    def __init__(self, servers: list[tuple[str, str]], queries: int, timeout: float,
                 protected: list[int]):
        super().__init__()
        self._benchmark = Benchmark(
            servers,
            queries=queries,
            timeout=timeout,
            on_update=lambda i, result: self.server_updated.emit(i, result.summary()),
            on_progress=self.progress.emit,
            on_message=self.message.emit,
            protected=protected,
        )

    def initial_summaries(self) -> list[dict]:
        return [r.summary() for r in self._benchmark.results]

    @Slot()
    def run(self) -> None:
        self._benchmark.run()
        self.finished.emit()

    def stop(self) -> None:
        self._benchmark.stop()


def sort_key(s: dict) -> tuple:
    """Primero el podio en orden, después por puntuación y por último por latencia cacheada."""
    rank = s.get("rank") or float("inf")
    score = s.get("score")
    cached = s["cached"]["median"]
    return (rank, score is None, score or 0.0, cached is None, cached or 0.0)


class BarChart(QWidget):
    """Gráfica de barras horizontales: mediana de cada tipo de consulta."""

    MARGIN = 12
    LEGEND_H = 30
    LABEL_W = 230
    ROW_H = 60
    BADGE_D = 20

    def __init__(self):
        super().__init__()
        self._rows: list[dict] = []

    def set_data(self, summaries: list[dict]) -> None:
        self._rows = sorted(summaries, key=sort_key)
        self.setMinimumHeight(self.MARGIN * 2 + self.LEGEND_H + len(self._rows) * self.ROW_H)
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        pal = self.palette()
        text_color = pal.color(QPalette.WindowText)
        muted_color = pal.color(QPalette.PlaceholderText)
        p.fillRect(self.rect(), pal.color(QPalette.Base))

        if not self._rows:
            p.setPen(muted_color)
            p.drawText(self.rect(), Qt.AlignCenter, "Selecciona servidores y pulsa «Iniciar prueba»")
            return

        width = self.width()
        fm = p.fontMetrics()
        self._draw_legend(p, text_color)

        small_font = p.font()
        small_font.setPointSizeF(small_font.pointSizeF() * 0.85)
        value_w = fm.horizontalAdvance("00000.0 ms") + 8
        bar_x = self.MARGIN + self.LABEL_W
        bar_max_w = max(10, width - bar_x - value_w - self.MARGIN)
        bar_h = (self.ROW_H - 10) / (len(CATEGORIES) + 1)

        values = [v for s in self._rows for v, _ in self._bars(s) if v is not None]
        max_value = max(values, default=1.0)

        top = self.MARGIN + self.LEGEND_H
        for n, s in enumerate(self._rows):
            row_top = top + n * self.ROW_H
            rank = s.get("rank")
            if rank:
                p.fillRect(QRectF(0, row_top, width, self.ROW_H), rank_tint(rank))
            elif n % 2:
                p.fillRect(QRectF(0, row_top, width, self.ROW_H), pal.color(QPalette.AlternateBase))

            p.setFont(self.font())
            if rank:
                self._draw_badge(p, self.MARGIN, row_top + (self.ROW_H - self.BADGE_D) / 2, rank)
            p.setPen(text_color)
            label_x = self.MARGIN + self.BADGE_D + 6
            label_w = self.LABEL_W - (label_x - self.MARGIN) - 10
            label = fm.elidedText(server_label(s), Qt.ElideRight, label_w)
            p.drawText(
                QRectF(label_x, row_top + 4, label_w, self.ROW_H / 2 - 4),
                Qt.AlignBottom | Qt.AlignLeft,
                label,
            )

            if all(s[key]["median"] is None for key in CATEGORIES):
                p.setPen(DEAD_COLOR if s["status"] == Status.DEAD else muted_color)
                p.drawText(
                    QRectF(bar_x, row_top, bar_max_w, self.ROW_H),
                    Qt.AlignVCenter | Qt.AlignLeft,
                    s["status"],
                )
                continue

            # Segunda línea: el aviso de secuestro o la puntuación que decide el puesto.
            second_line = ""
            if is_hijacking(s):
                p.setPen(WARNING_COLOR)
                second_line = "⚠ Secuestra NXDOMAIN"
            elif s.get("score") is not None:
                p.setPen(muted_color)
                second_line = f"Puntuación: {s['score']:.1f} ms"
            elif s.get("note"):
                p.setPen(muted_color)
                second_line = s["note"]
            if second_line:
                p.drawText(
                    QRectF(label_x, row_top + self.ROW_H / 2 + 2, label_w, self.ROW_H / 2 - 6),
                    Qt.AlignTop | Qt.AlignLeft,
                    fm.elidedText(second_line, Qt.ElideRight, label_w),
                )

            p.setFont(small_font)
            for k, (value, color) in enumerate(self._bars(s)):
                if value is None:
                    continue
                bar_y = row_top + 5 + k * bar_h
                bar_w = max(2.0, value / max_value * bar_max_w)
                p.fillRect(QRectF(bar_x, bar_y, bar_w, bar_h - 1), color)
                p.setPen(text_color)
                p.drawText(
                    QRectF(bar_x + bar_w + 4, bar_y, value_w, bar_h),
                    Qt.AlignVCenter | Qt.AlignLeft,
                    f"{value:.1f} ms",
                )

    @staticmethod
    def _bars(s: dict) -> list[tuple[float | None, QColor]]:
        """Valor y color de cada barra de un servidor: medianas y tiempo hasta el CDN."""
        bars = [(s[key]["median"], CATEGORY_STYLE[key][1]) for key in CATEGORIES]
        bars.append((s["cdn_ms"], CDN_COLOR))
        return bars

    def _draw_badge(self, p: QPainter, x: float, y: float, rank: int) -> None:
        """Círculo de color con el puesto del servidor recomendado."""
        p.setPen(Qt.NoPen)
        p.setBrush(RANK_COLORS[rank - 1])
        p.drawEllipse(QRectF(x, y, self.BADGE_D, self.BADGE_D))
        p.setBrush(Qt.NoBrush)
        p.setPen(QColor("white"))
        font = p.font()
        font.setBold(True)
        p.setFont(font)
        p.drawText(QRectF(x, y, self.BADGE_D, self.BADGE_D), Qt.AlignCenter, str(rank))
        p.setFont(self.font())

    def _draw_legend(self, p: QPainter, text_color: QColor) -> None:
        x = self.MARGIN
        y = self.MARGIN
        fm = p.fontMetrics()
        legend = [(f"{label} (mediana)", color) for label, color in CATEGORY_STYLE.values()]
        legend.append(("Conexión al CDN asignado", CDN_COLOR))
        for text, color in legend:
            p.fillRect(QRectF(x, y + 4, 14, 14), color)
            p.setPen(text_color)
            p.drawText(QRectF(x + 20, y, 200, 22), Qt.AlignVCenter | Qt.AlignLeft, text)
            x += 20 + fm.horizontalAdvance(text) + 24


class NumericItem(QTableWidgetItem):
    """Celda que ordena por valor numérico; las celdas vacías van al final."""

    def __init__(self, value: float | None, text: str):
        super().__init__(text)
        self.value = value
        self.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)

    def __lt__(self, other):
        if isinstance(other, NumericItem):
            a = self.value if self.value is not None else float("inf")
            b = other.value if other.value is not None else float("inf")
            return a < b
        return super().__lt__(other)


class CheckWorker(QObject):
    """Comprueba en paralelo qué servidores responden, en un hilo aparte."""

    result = Signal(str, object)
    finished = Signal()

    def __init__(self, addresses: list[str], timeout: float):
        super().__init__()
        self._addresses = addresses
        self._timeout = timeout

    @Slot()
    def run(self) -> None:
        with ThreadPoolExecutor(max_workers=16) as pool:
            futures = {pool.submit(check_server, a, self._timeout): a for a in self._addresses}
            for future in as_completed(futures):
                self.result.emit(futures[future], future.result())
        self.finished.emit()


class ServerList(QWidget):
    """Lista editable de servidores con casilla para incluirlos en la prueba."""

    NAME_COL, ADDRESS_COL, STATUS_COL = range(3)
    ALIVE, DEAD = "alive", "dead"

    check_requested = Signal()
    import_requested = Signal()
    checking_changed = Signal(bool)

    def __init__(self):
        super().__init__()
        self._check_thread: QThread | None = None
        self._check_worker: CheckWorker | None = None

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Nombre", "Dirección IP", "Estado"])
        header = self.table.horizontalHeader()
        # Columnas redimensionables con el ratón; la última ocupa el espacio que sobra.
        header.setSectionResizeMode(QHeaderView.Interactive)
        header.setStretchLastSection(True)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.itemChanged.connect(self._on_item_changed)

        add_btn = QPushButton("Añadir…")
        add_btn.setToolTip("Añade uno o varios servidores (una IP por línea)")
        add_btn.clicked.connect(self._add_dialog)
        remove_btn = QPushButton("Quitar")
        remove_btn.clicked.connect(self._remove_selected)
        all_btn = QPushButton("Todos")
        all_btn.clicked.connect(lambda: self._check_all(True))
        none_btn = QPushButton("Ninguno")
        none_btn.clicked.connect(lambda: self._check_all(False))
        reset_btn = QPushButton("Predefinidos")
        reset_btn.setToolTip("Restaura la lista de DNS predefinida")
        reset_btn.clicked.connect(self._reset)

        self.check_btn = QPushButton("Comprobar servidores")
        self.check_btn.setToolTip("Envía una consulta DNS a cada servidor para ver cuáles responden")
        self.check_btn.clicked.connect(self.check_requested)
        self.remove_dead_btn = QPushButton("Borrar muertos")
        self.remove_dead_btn.setToolTip("Quita de la lista los servidores que no han respondido")
        self.remove_dead_btn.setEnabled(False)
        self.remove_dead_btn.clicked.connect(self._remove_dead)
        import_btn = QPushButton("Importar de AdGuard…")
        import_btn.setToolTip("Descarga la lista de proveedores DNS conocidos que mantiene AdGuard\n"
                              "y deja elegir cuáles añadir")
        import_btn.clicked.connect(self.import_requested)

        edit_buttons = QHBoxLayout()
        for btn in (add_btn, remove_btn, all_btn, none_btn, reset_btn):
            edit_buttons.addWidget(btn)
        check_buttons = QHBoxLayout()
        check_buttons.addWidget(self.check_btn)
        check_buttons.addWidget(self.remove_dead_btn)
        check_buttons.addWidget(import_btn)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.table)
        layout.addLayout(edit_buttons)
        layout.addLayout(check_buttons)

    # Ancho máximo inicial de la columna de nombre, para que quepan la IP y el estado.
    NAME_MAX_W = 200

    def set_servers(self, servers: list[dict]) -> None:
        self.table.setRowCount(0)
        for s in servers:
            self._append(s["name"], s["address"], s.get("enabled", True), s.get("system", False))
        self._update_remove_dead_btn()
        self.fit_columns()

    def fit_columns(self) -> None:
        """Ajusta el ancho inicial de las columnas al contenido (luego se pueden cambiar)."""
        self.table.resizeColumnToContents(self.NAME_COL)
        self.table.resizeColumnToContents(self.ADDRESS_COL)
        if self.table.columnWidth(self.NAME_COL) > self.NAME_MAX_W:
            self.table.setColumnWidth(self.NAME_COL, self.NAME_MAX_W)

    def servers(self) -> list[dict]:
        result = []
        for row in range(self.table.rowCount()):
            name_item = self.table.item(row, self.NAME_COL)
            address_item = self.table.item(row, self.ADDRESS_COL)
            server = {
                "name": name_item.text().strip(),
                "address": address_item.text().strip(),
                "enabled": name_item.checkState() == Qt.Checked,
            }
            if name_item.data(Qt.UserRole):
                server["system"] = True
            result.append(server)
        return result

    # --- Comprobación de servidores ---

    def is_checking(self) -> bool:
        return self._check_thread is not None and self._check_thread.isRunning()

    def check(self, timeout: float) -> None:
        """Comprueba todos los servidores de la lista (marcados o no)."""
        if self.is_checking():
            return
        addresses = []
        for row in range(self.table.rowCount()):
            address = parse_address(self.table.item(row, self.ADDRESS_COL).text())
            if address:
                addresses.append(address)
                self._set_status_item(row, "Comprobando…", None)
            else:
                self._set_status_item(row, "IP no válida", self.DEAD)
        if not addresses:
            self._update_remove_dead_btn()
            return

        # El hilo de una comprobación anterior puede estar terminando todavía.
        self.wait_for_check()
        self._check_worker = CheckWorker(list(dict.fromkeys(addresses)), timeout)
        self._check_thread = QThread()
        self._check_worker.moveToThread(self._check_thread)
        self._check_thread.started.connect(self._check_worker.run)
        self._check_worker.result.connect(self.set_status)
        self._check_worker.finished.connect(self._check_thread.quit)
        self._check_worker.finished.connect(self._on_check_finished)
        self._set_checking(True)
        self._check_thread.start()

    def wait_for_check(self) -> None:
        if self._check_thread is not None:
            self._check_thread.wait()

    @Slot(str, object)
    def set_status(self, address: str, ms: float | None) -> None:
        """Marca como vivo (con su tiempo de respuesta) o muerto un servidor."""
        for row in range(self.table.rowCount()):
            if parse_address(self.table.item(row, self.ADDRESS_COL).text()) == address:
                if ms is None:
                    self._set_status_item(row, "✗ Sin respuesta", self.DEAD)
                else:
                    self._set_status_item(row, f"✓ {ms:.0f} ms", self.ALIVE)
        self._update_remove_dead_btn()

    def dead_count(self) -> int:
        return sum(1 for row in range(self.table.rowCount()) if self._status_of(row) == self.DEAD)

    @Slot()
    def _on_check_finished(self) -> None:
        self._set_checking(False)
        self._update_remove_dead_btn()

    def _set_checking(self, checking: bool) -> None:
        self.check_btn.setEnabled(not checking)
        self.check_btn.setText("Comprobando…" if checking else "Comprobar servidores")
        self.table.setEnabled(not checking)
        self.checking_changed.emit(checking)

    def _status_of(self, row: int) -> str | None:
        item = self.table.item(row, self.STATUS_COL)
        return item.data(Qt.UserRole) if item else None

    def _set_status_item(self, row: int, text: str, state: str | None) -> None:
        item = QTableWidgetItem(text)
        item.setFlags(item.flags() & ~Qt.ItemIsEditable)
        item.setData(Qt.UserRole, state)
        if state == self.DEAD:
            item.setForeground(DEAD_COLOR)
        elif state == self.ALIVE:
            item.setForeground(CACHED_COLOR)
        self.table.blockSignals(True)
        self.table.setItem(row, self.STATUS_COL, item)
        self.table.blockSignals(False)

    def _remove_dead(self) -> None:
        for row in reversed(range(self.table.rowCount())):
            if self._status_of(row) == self.DEAD:
                self.table.removeRow(row)
        self._update_remove_dead_btn()

    def _update_remove_dead_btn(self) -> None:
        dead = self.dead_count()
        self.remove_dead_btn.setEnabled(dead > 0)
        self.remove_dead_btn.setText(f"Borrar muertos ({dead})" if dead else "Borrar muertos")

    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        # Si se edita la dirección, el estado anterior deja de ser válido.
        if item.column() == self.ADDRESS_COL:
            self._set_status_item(item.row(), "", None)
            self._update_remove_dead_btn()

    # --- Edición de la lista ---

    def _append(self, name: str, address: str, enabled: bool = True, system: bool = False) -> None:
        row = self.table.rowCount()
        self.table.blockSignals(True)
        self.table.insertRow(row)
        name_item = QTableWidgetItem(name)
        name_item.setFlags(name_item.flags() | Qt.ItemIsUserCheckable)
        name_item.setCheckState(Qt.Checked if enabled else Qt.Unchecked)
        if system:
            # Las entradas del sistema se regeneran en cada arranque.
            name_item.setData(Qt.UserRole, True)
            name_item.setToolTip("DNS que está usando el sistema ahora mismo")
        self.table.setItem(row, self.NAME_COL, name_item)
        self.table.setItem(row, self.ADDRESS_COL, QTableWidgetItem(address))
        self.table.blockSignals(False)
        self._set_status_item(row, "", None)

    def add_servers(self, servers: list[tuple[str, str, float | None]]) -> int:
        """Añade (nombre, IP, ms de la comprobación) que no estén ya en la lista.

        Devuelve cuántos se han añadido.
        """
        existing = {parse_address(s["address"]) for s in self.servers()}
        added = 0
        for name, address, ms in servers:
            if address in existing:
                continue
            existing.add(address)
            self._append(name, address)
            if ms is not None:
                self._set_status_item(self.table.rowCount() - 1, f"✓ {ms:.0f} ms", self.ALIVE)
            added += 1
        if added:
            self.table.scrollToBottom()
        self._update_remove_dead_btn()
        return added

    def _add_dialog(self) -> None:
        text, ok = QInputDialog.getMultiLineText(
            self,
            "Añadir servidores",
            "Un servidor por línea: dirección IP y, opcionalmente, un nombre.\n"
            "Ejemplos:  1.1.1.1 Cloudflare   ·   Google, 8.8.8.8   ·   2001:4860:4860::8888",
        )
        if not ok:
            return
        new_servers, invalid = parse_server_lines(text)
        existing = {parse_address(s["address"]) for s in self.servers()}
        added = 0
        for name, address in new_servers:
            if address not in existing:
                existing.add(address)
                self._append(name, address)
                added += 1
        if invalid:
            QMessageBox.warning(
                self,
                "Líneas no válidas",
                "No se encontró una dirección IP válida en:\n\n" + "\n".join(invalid[:20]),
            )
        if added:
            self.table.scrollToBottom()
            self.check_requested.emit()

    def _remove_selected(self) -> None:
        rows = sorted({index.row() for index in self.table.selectedIndexes()}, reverse=True)
        for row in rows:
            self.table.removeRow(row)
        self._update_remove_dead_btn()

    def _check_all(self, checked: bool) -> None:
        state = Qt.Checked if checked else Qt.Unchecked
        for row in range(self.table.rowCount()):
            self.table.item(row, self.NAME_COL).setCheckState(state)

    def _reset(self) -> None:
        answer = QMessageBox.question(
            self, "Restaurar lista", "¿Sustituir la lista actual por los servidores predefinidos?"
        )
        if answer == QMessageBox.Yes:
            self.set_servers(default_server_list())
            self.check_requested.emit()


class ImportWorker(QObject):
    """Descarga la lista de AdGuard y comprueba qué servidores responden."""

    loaded = Signal(object)  # list[Candidate]
    failed = Signal(str)
    result = Signal(str, object)
    finished = Signal()

    def __init__(self, exclude: set[str], timeout: float):
        super().__init__()
        self._exclude = exclude
        self._timeout = timeout
        self._stopped = False

    def stop(self) -> None:
        self._stopped = True

    @Slot()
    def run(self) -> None:
        try:
            candidates = fetch_adguard_providers()
        except (OSError, ValueError) as error:
            self.failed.emit(str(error))
            self.finished.emit()
            return
        candidates = [c for c in candidates if c.address not in self._exclude]
        self.loaded.emit(candidates)
        with ThreadPoolExecutor(max_workers=16) as pool:
            futures = {pool.submit(check_server, c.address, self._timeout): c.address
                       for c in candidates}
            for future in as_completed(futures):
                if self._stopped:
                    pool.shutdown(wait=False, cancel_futures=True)
                    break
                self.result.emit(futures[future], future.result())
        self.finished.emit()


class ImportDialog(QDialog):
    """Lista de servidores de AdGuard para elegir cuáles añadir.

    Se marcan de entrada los que responden rápido, no filtran y no son servidores
    personales (de una sola persona, con menos garantías de continuidad).
    """

    NAME_COL, ADDRESS_COL, SECTION_COL, FILTER_COL, STATUS_COL = range(5)
    # Respuesta máxima para marcar un servidor de entrada. Desde España los DNS
    # europeos responden en unas decenas de ms; los de Asia o América, en 100 o más.
    PRESELECT_MAX_MS = 80
    FILTER_TEXT = {True: "Sí", False: "No", None: "?"}

    def __init__(self, parent: QWidget, exclude: set[str], timeout: float):
        super().__init__(parent)
        self.setWindowTitle("Importar servidores de AdGuard")
        self.resize(820, 600)
        self._candidates: dict[str, Candidate] = {}
        self._ms: dict[str, float | None] = {}
        self._rows: dict[str, int] = {}

        self.info = QLabel(f'Descargando la lista de <a href="{ADGUARD_PAGE}">proveedores DNS '
                           f'conocidos de AdGuard</a>…')
        self.info.setOpenExternalLinks(True)
        self.info.setWordWrap(True)

        self.table = QTableWidget(0, 5)
        headers = [
            ("Nombre", ""),
            ("Dirección IP", ""),
            ("Tipo", "Global: anycast con servidores en muchos países\n"
                     "Regional: pensado para un país o zona\n"
                     "Personal: mantenido por una persona; menos garantías de continuidad"),
            ("Filtra", "Si bloquea anuncios, malware o contenido adulto, según su nombre.\n"
                       "«?» si el nombre no lo deja claro. Un DNS que filtra puede dar\n"
                       "respuestas distintas, así que no se marca de entrada."),
            ("Respuesta", "Tiempo de respuesta de una consulta de prueba"),
        ]
        for col, (title, tip) in enumerate(headers):
            item = QTableWidgetItem(title)
            item.setToolTip(tip)
            self.table.setHorizontalHeaderItem(col, item)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.itemChanged.connect(self._update_add_button)

        all_btn = QPushButton("Todos")
        all_btn.clicked.connect(lambda: self._check_all(True))
        none_btn = QPushButton("Ninguno")
        none_btn.clicked.connect(lambda: self._check_all(False))
        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.add_btn = self.buttons.button(QDialogButtonBox.Ok)
        self.add_btn.setEnabled(False)
        self.buttons.button(QDialogButtonBox.Cancel).setText("Cancelar")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        bottom = QHBoxLayout()
        bottom.addWidget(all_btn)
        bottom.addWidget(none_btn)
        bottom.addStretch(1)
        bottom.addWidget(self.buttons)

        layout = QVBoxLayout(self)
        layout.addWidget(self.info)
        layout.addWidget(self.table, 1)
        layout.addLayout(bottom)
        self._update_add_button()

        self._worker = ImportWorker(exclude, timeout)
        self._thread = QThread()
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.loaded.connect(self._on_loaded)
        self._worker.failed.connect(self._on_failed)
        self._worker.result.connect(self._on_result)
        self._worker.finished.connect(self._thread.quit)
        self._worker.finished.connect(self._on_finished)
        self._thread.start()

    def selected(self) -> list[tuple[str, str, float | None]]:
        """(nombre, IP, ms) de los servidores marcados."""
        result = []
        for row in range(self.table.rowCount()):
            name_item = self.table.item(row, self.NAME_COL)
            if name_item.checkState() == Qt.Checked:
                address = self.table.item(row, self.ADDRESS_COL).text()
                result.append((name_item.text(), address, self._ms.get(address)))
        return result

    def done(self, result: int) -> None:
        # Al cerrar (aceptar o cancelar) se para la comprobación que quede pendiente.
        self._worker.stop()
        self._thread.wait()
        super().done(result)

    @Slot(object)
    def _on_loaded(self, candidates: list[Candidate]) -> None:
        self.table.blockSignals(True)
        self.table.setRowCount(len(candidates))
        for row, c in enumerate(candidates):
            self._candidates[c.address] = c
            self._rows[c.address] = row
            name_item = QTableWidgetItem(c.name)
            name_item.setFlags(name_item.flags() | Qt.ItemIsUserCheckable)
            name_item.setCheckState(Qt.Unchecked)
            items = [
                name_item,
                QTableWidgetItem(c.address),
                QTableWidgetItem(c.section),
                QTableWidgetItem(self.FILTER_TEXT[c.filtered]),
                NumericItem(None, "Comprobando…"),
            ]
            for col, item in enumerate(items):
                self.table.setItem(row, col, item)
        self.table.blockSignals(False)
        self.table.resizeColumnsToContents()
        self.info.setText(f'{len(candidates)} servidores IPv4 en la lista de '
                          f'<a href="{ADGUARD_PAGE}">AdGuard</a> que no tienes ya. '
                          f'Comprobando cuáles responden…')

    @Slot(str)
    def _on_failed(self, message: str) -> None:
        self.info.setText(f"No se ha podido descargar la lista: {message}")
        self.info.setStyleSheet(f"color: {DEAD_COLOR.name()}")

    @Slot(str, object)
    def _on_result(self, address: str, ms: float | None) -> None:
        self._ms[address] = ms
        row = self._rows[address]
        c = self._candidates[address]
        item = NumericItem(ms, f"✓ {ms:.0f} ms" if ms is not None else "✗ Sin respuesta")
        item.setForeground(CACHED_COLOR if ms is not None else DEAD_COLOR)
        self.table.setItem(row, self.STATUS_COL, item)
        preselect = (ms is not None and ms <= self.PRESELECT_MAX_MS
                     and c.filtered is not True and c.section != "Personal")
        if preselect:
            self.table.item(row, self.NAME_COL).setCheckState(Qt.Checked)

    @Slot()
    def _on_finished(self) -> None:
        if not self._candidates:
            return
        alive = sum(1 for ms in self._ms.values() if ms is not None)
        self.info.setText(
            f'{len(self._candidates)} servidores IPv4 en la lista de <a href="{ADGUARD_PAGE}">'
            f'AdGuard</a> que no tienes ya; responden {alive}. Vienen marcados los que '
            f'responden en menos de {self.PRESELECT_MAX_MS} ms, no filtran y no son personales.'
        )
        # Ya no llegan más resultados: se puede ordenar sin perder la fila de cada IP.
        self.table.setSortingEnabled(True)
        self.table.sortItems(self.STATUS_COL, Qt.AscendingOrder)

    def _check_all(self, checked: bool) -> None:
        state = Qt.Checked if checked else Qt.Unchecked
        for row in range(self.table.rowCount()):
            self.table.item(row, self.NAME_COL).setCheckState(state)

    def _update_add_button(self, *args) -> None:
        count = len(self.selected())
        self.add_btn.setText(f"Añadir {count}" if count else "Añadir")
        self.add_btn.setEnabled(count > 0)


# (título, explicación que se muestra al pasar el ratón por la cabecera)
RESULT_COLUMNS = [
    ("Top", "Los 3 servidores recomendados. Al ordenar por esta columna, el resto va por puntuación."),
    ("Servidor", ""),
    ("Dirección", ""),
    ("Estado", ""),
    ("Puntuación\n(ms)", "Tiempo estimado que cuesta el servidor al navegar; menos es mejor.\n"
     "Combina, por tipo de consulta, (mediana + p90) / 2 más 1 s por cada consulta perdida,\n"
     "con pesos 60 % cacheado, 25 % no cacheado y 15 % .com, y suma el tiempo hasta el CDN."),
    ("Cacheado\nmediana", "Mediana (ms) de dominios populares que ya están en la caché del servidor:\n"
     "sobre todo, la distancia de red hasta él."),
    ("Cacheado\np90", "El 90 % de las consultas cacheadas tardó esto o menos (ms)."),
    ("No cacheado\nmediana", "Mediana (ms) de subdominios aleatorios: el servidor tiene que preguntar\n"
     "al autoritativo del dominio."),
    ("No cacheado\np90", "El 90 % de las consultas no cacheadas tardó esto o menos (ms)."),
    (".com\nmediana", "Mediana (ms) de dominios .com aleatorios inexistentes: el servidor tiene que\n"
     "preguntar a los servidores de .com."),
    (".com\np90", "El 90 % de las consultas .com tardó esto o menos (ms)."),
    ("CDN\n(ms)", "Tiempo medio de conexión a los servidores web (Google, YouTube, Facebook,\n"
     "Microsoft, Apple, Amazon) a los que te envía este DNS. Un DNS lejano o que no\n"
     "localiza bien al usuario te manda a nodos más lejanos y las webs cargan más lento."),
    ("Fiabilidad", "Porcentaje de consultas respondidas correctamente a tiempo."),
    ("Observaciones", "Por qué un servidor no entra en el top."),
]
SORT_COLUMN = 0  # top 3 y después por puntuación


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("DNS Benchmark")
        self.resize(1250, 720)
        self._settings = QSettings("DNSBenchmark", "DNSBenchmark")
        self._thread: QThread | None = None
        self._worker: BenchmarkWorker | None = None
        self._summaries: list[dict] = []

        # --- Panel izquierdo: servidores y opciones ---
        self.server_list = ServerList()
        self.server_list.set_servers(self._load_servers())
        # Anchos de columna que dejó el usuario la última vez.
        columns = self._settings.value("server_columns")
        if columns is not None:
            self.server_list.table.horizontalHeader().restoreState(columns)
        self.server_list.check_requested.connect(self._check_servers)
        self.server_list.import_requested.connect(self._import_servers)
        self.server_list.checking_changed.connect(self._on_checking_changed)
        servers_box = QGroupBox("Servidores DNS")
        QVBoxLayout(servers_box).addWidget(self.server_list)

        self.queries_spin = QSpinBox()
        self.queries_spin.setRange(5, 500)
        self.queries_spin.setValue(int(self._settings.value("queries", 30)))
        self.queries_spin.setToolTip(
            "Rondas por servidor. En cada una se envía una consulta cacheada, una no cacheada\n"
            "y una .com. Más rondas dan resultados más estables (GRC usa 50).\n\n"
            f"Con muchos servidores, tras el {QUALIFYING_FRACTION:.0%} de las rondas solo siguen\n"
            f"los {FINALISTS} mejores (y el DNS del sistema); los demás quedan descartados."
        )
        self.timeout_spin = QSpinBox()
        self.timeout_spin.setRange(250, 10000)
        self.timeout_spin.setSingleStep(250)
        self.timeout_spin.setSuffix(" ms")
        self.timeout_spin.setValue(int(self._settings.value("timeout_ms", 2000)))
        self.timeout_spin.setToolTip("Tiempo tras el que una consulta se da por perdida")
        options_box = QGroupBox("Opciones")
        options_layout = QFormLayout(options_box)
        options_layout.addRow("Consultas por servidor:", self.queries_spin)
        options_layout.addRow("Tiempo de espera:", self.timeout_spin)

        self.start_btn = QPushButton("Iniciar prueba")
        self.start_btn.setDefault(True)
        self.start_btn.clicked.connect(self._start)
        self.stop_btn = QPushButton("Detener")
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self._stop)
        run_buttons = QHBoxLayout()
        run_buttons.addWidget(self.start_btn)
        run_buttons.addWidget(self.stop_btn)
        self.progress = QProgressBar()
        self.progress.setValue(0)

        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.addWidget(servers_box, 1)
        left_layout.addWidget(options_box)
        left_layout.addLayout(run_buttons)
        left_layout.addWidget(self.progress)

        # --- Panel derecho: resultados ---
        self.chart = BarChart()
        chart_scroll = QScrollArea()
        chart_scroll.setWidgetResizable(True)
        chart_scroll.setWidget(self.chart)

        self.results_table = QTableWidget(0, len(RESULT_COLUMNS))
        for col, (title, tip) in enumerate(RESULT_COLUMNS):
            header_item = QTableWidgetItem(title)
            header_item.setToolTip(tip)
            self.results_table.setHorizontalHeaderItem(col, header_item)
        self.results_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.results_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.results_table.verticalHeader().setVisible(False)
        header = self.results_table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Interactive)
        header.setStretchLastSection(True)

        tabs = QTabWidget()
        tabs.addTab(chart_scroll, "Gráfica")
        tabs.addTab(self.results_table, "Tabla")

        splitter = QSplitter()
        splitter.addWidget(left)
        splitter.addWidget(tabs)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([420, 830])
        self.setCentralWidget(splitter)
        self.statusBar().showMessage("Listo")
        # Comprobación inicial de qué servidores responden.
        QTimer.singleShot(0, self._check_servers)

    # --- Comprobación de servidores ---

    def _import_servers(self) -> None:
        existing = {parse_address(s["address"]) for s in self.server_list.servers()}
        dialog = ImportDialog(self, existing, self.timeout_spin.value() / 1000)
        if dialog.exec() == QDialog.Accepted:
            added = self.server_list.add_servers(dialog.selected())
            self.statusBar().showMessage(f"Añadidos {added} servidores de la lista de AdGuard")

    def _check_servers(self) -> None:
        self.statusBar().showMessage("Comprobando qué servidores responden…")
        self.server_list.check(self.timeout_spin.value() / 1000)

    @Slot(bool)
    def _on_checking_changed(self, checking: bool) -> None:
        self.start_btn.setEnabled(not checking)
        if not checking:
            dead = self.server_list.dead_count()
            if dead:
                self.statusBar().showMessage(
                    f"{dead} servidores no responden. "
                    "Pulsa «Borrar muertos» para quitarlos de la lista."
                )
            else:
                self.statusBar().showMessage("Todos los servidores responden")

    # --- Ejecución de la prueba ---

    def _start(self) -> None:
        selected = [s for s in self.server_list.servers() if s["enabled"]]
        if not selected:
            QMessageBox.information(self, "Sin servidores", "Marca al menos un servidor para probar.")
            return
        invalid = [s for s in selected if parse_address(s["address"]) is None]
        if invalid:
            QMessageBox.warning(
                self,
                "Direcciones no válidas",
                "Corrige estas direcciones antes de empezar:\n\n"
                + "\n".join(f'{s["name"]}: {s["address"]!r}' for s in invalid),
            )
            return
        targets = [(s["name"] or s["address"], parse_address(s["address"])) for s in selected]

        # El hilo de una prueba anterior puede estar terminando todavía.
        if self._thread is not None:
            self._thread.wait()

        # El DNS del sistema pasa siempre la clasificación previa: es la referencia
        # para saber si merece la pena cambiar.
        protected = [i for i, s in enumerate(selected) if s.get("system")]
        self._worker = BenchmarkWorker(
            targets,
            queries=self.queries_spin.value(),
            timeout=self.timeout_spin.value() / 1000,
            protected=protected,
        )
        self._summaries = self._worker.initial_summaries()
        self._reset_results_table()
        self.chart.set_data(self._summaries)
        self.progress.setValue(0)

        self._thread = QThread()
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.server_updated.connect(self._on_server_updated)
        self._worker.progress.connect(self._on_progress)
        self._worker.message.connect(self.statusBar().showMessage)
        self._worker.finished.connect(self._thread.quit)
        self._worker.finished.connect(self._on_finished)
        self._set_running(True)
        self.statusBar().showMessage(f"Probando {len(targets)} servidores…")
        self._thread.start()

    def _stop(self) -> None:
        if self._worker is not None:
            self._worker.stop()
            self.stop_btn.setEnabled(False)
            self.statusBar().showMessage("Deteniendo…")

    def _set_running(self, running: bool) -> None:
        self.start_btn.setEnabled(not running)
        self.stop_btn.setEnabled(running)
        self.server_list.setEnabled(not running)
        self.queries_spin.setEnabled(not running)
        self.timeout_spin.setEnabled(not running)

    @Slot(int, object)
    def _on_server_updated(self, index: int, summary: dict) -> None:
        self._summaries[index] = summary
        self._fill_row(index, summary)
        self.chart.set_data(self._summaries)

    @Slot(int, int)
    def _on_progress(self, done: int, total: int) -> None:
        self.progress.setMaximum(total)
        self.progress.setValue(done)

    @Slot()
    def _on_finished(self) -> None:
        self._set_running(False)
        for s in self._summaries:
            if s["status"] == Status.DEAD:
                self.server_list.set_status(s["address"], None)

        cancelled = any(s["status"] == Status.CANCELLED for s in self._summaries)
        # Con una prueba detenida a medias los datos no son comparables: sin
        # puntuación ni top 3.
        top = [] if cancelled else recommend(self._summaries)
        if not cancelled:
            scores = score_servers(self._summaries)
            ranks = {index: rank for rank, index in enumerate(top, start=1)}
            for i, s in enumerate(self._summaries):
                self._summaries[i] = {
                    **s,
                    "score": scores[i],
                    "rank": ranks.get(i),
                    "note": exclusion_reason(s) or "",
                }
                # La ordenación sigue desactivada: la fila coincide con el índice.
                self._fill_row(i, self._summaries[i])
        self.chart.set_data(self._summaries)

        self.results_table.setSortingEnabled(True)
        self.results_table.sortItems(SORT_COLUMN, Qt.AscendingOrder)
        self.results_table.resizeColumnsToContents()

        if cancelled:
            self.statusBar().showMessage("Prueba detenida")
        elif top:
            podium = " · ".join(
                f"{rank}º {server_label(self._summaries[i])}" for rank, i in enumerate(top, start=1)
            )
            message = f"Prueba completada · Recomendados: {podium}"
            if len(top) > 1:
                best, second = (self._summaries[i]["score"] for i in top[:2])
                if is_tie(best, second):
                    message += " · 1º y 2º empatados: la diferencia está dentro del margen de error"
            self.statusBar().showMessage(message)
        elif any(s["cached"]["median"] is not None for s in self._summaries):
            self.statusBar().showMessage(
                "Prueba completada: ningún servidor cumple los requisitos para recomendarlo "
                "(mira la columna «Observaciones» de la tabla)"
            )
        else:
            self.statusBar().showMessage("Prueba completada: ningún servidor respondió")

    # --- Tabla de resultados ---

    def _reset_results_table(self) -> None:
        # Mientras dura la prueba la fila i corresponde al servidor i, así que
        # la ordenación se desactiva hasta el final.
        self.results_table.setSortingEnabled(False)
        self.results_table.setRowCount(0)
        self.results_table.setRowCount(len(self._summaries))
        for i, summary in enumerate(self._summaries):
            self._fill_row(i, summary)
        self.results_table.resizeColumnsToContents()

    def _fill_row(self, row: int, s: dict) -> None:
        status_item = QTableWidgetItem(s["status"])
        if s["status"] == Status.DEAD:
            status_item.setForeground(DEAD_COLOR)
        elif s["status"] == Status.ELIMINATED:
            status_item.setForeground(self.palette().color(QPalette.PlaceholderText))
        reliability = s["reliability"]
        rank = s.get("rank")
        score = s.get("score")
        # Al ordenar por esta columna va primero el podio, después el resto por
        # puntuación y por último los excluidos por latencia cacheada.
        cached_median = s["cached"]["median"]
        if rank:
            sort_value = rank
        elif score is not None:
            sort_value = 1e6 + score
        elif cached_median is not None:
            sort_value = 1e9 + cached_median
        else:
            sort_value = None
        rank_item = NumericItem(sort_value, f"{rank}º" if rank else "")
        rank_item.setTextAlignment(Qt.AlignCenter)
        if rank:
            font = rank_item.font()
            font.setBold(True)
            rank_item.setFont(font)
            rank_item.setBackground(RANK_COLORS[rank - 1])
            rank_item.setForeground(QColor("white"))
        items = [
            rank_item,
            QTableWidgetItem(s["name"]),
            QTableWidgetItem(s["address"]),
            status_item,
            NumericItem(score, fmt_ms(score)),
        ]
        if score is not None:
            font = items[-1].font()
            font.setBold(True)
            items[-1].setFont(font)
        for key in CATEGORIES:
            for stat in ("median", "p90"):
                value = s[key][stat]
                items.append(NumericItem(value, fmt_ms(value)))
        items.append(NumericItem(s["cdn_ms"], fmt_ms(s["cdn_ms"])))
        items.append(NumericItem(
            -reliability if reliability is not None else None,  # mayor fiabilidad primero
            f"{reliability:.0f} %" if reliability is not None else "—",
        ))
        note = s.get("note") or ("Secuestra NXDOMAIN" if is_hijacking(s) else "")
        note_item = QTableWidgetItem(note)
        if is_hijacking(s):
            note_item.setForeground(WARNING_COLOR)
        items.append(note_item)
        for col, item in enumerate(items):
            if rank and col > 0:
                item.setBackground(rank_tint(rank))
            self.results_table.setItem(row, col, item)

    # --- Persistencia ---

    def _load_servers(self) -> list[dict]:
        raw = self._settings.value("servers")
        if raw:
            try:
                servers = json.loads(raw)
                if isinstance(servers, list):
                    return with_current_system_servers(servers)
            except (TypeError, ValueError):
                pass
        return default_server_list()

    def closeEvent(self, event) -> None:
        self.server_list.wait_for_check()
        if self._thread is not None and self._thread.isRunning():
            self._stop()
            self._thread.wait()
        self._settings.setValue("servers", json.dumps(self.server_list.servers()))
        self._settings.setValue(
            "server_columns", self.server_list.table.horizontalHeader().saveState()
        )
        self._settings.setValue("queries", self.queries_spin.value())
        self._settings.setValue("timeout_ms", self.timeout_spin.value())
        super().closeEvent(event)


def main() -> None:
    app = QApplication(sys.argv)
    app.setApplicationName("DNS Benchmark")
    window = MainWindow()
    window.show()
    sys.exit(app.exec())
