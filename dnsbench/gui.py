"""Interfaz gráfica (PySide6) de DNS Benchmark."""
from __future__ import annotations

import json
import sys

from PySide6.QtCore import QObject, QRectF, QSettings, Qt, QThread, Signal, Slot
from PySide6.QtGui import QColor, QPainter, QPalette
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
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

from .engine import Benchmark, Status, parse_address
from .servers import default_server_list, parse_server_lines

CACHED_COLOR = QColor("#2e9d5b")
UNCACHED_COLOR = QColor("#3478c6")
DEAD_COLOR = QColor("#c0392b")


def fmt_ms(value: float | None) -> str:
    return f"{value:.1f}" if value is not None else "—"


def server_label(summary: dict) -> str:
    if summary["name"] == summary["address"]:
        return summary["address"]
    return f'{summary["name"]}  ({summary["address"]})'


class BenchmarkWorker(QObject):
    """Ejecuta el Benchmark en un hilo aparte y reenvía su avance como señales."""

    progress = Signal(int, int)
    server_updated = Signal(int, object)
    finished = Signal()

    def __init__(self, servers: list[tuple[str, str]], queries: int, timeout: float):
        super().__init__()
        self._benchmark = Benchmark(
            servers,
            queries=queries,
            timeout=timeout,
            on_update=lambda i, result: self.server_updated.emit(i, result.summary()),
            on_progress=self.progress.emit,
        )

    def initial_summaries(self) -> list[dict]:
        return [r.summary() for r in self._benchmark.results]

    @Slot()
    def run(self) -> None:
        self._benchmark.run()
        self.finished.emit()

    def stop(self) -> None:
        self._benchmark.stop()


class BarChart(QWidget):
    """Gráfica de barras horizontales: latencia media cacheada y no cacheada."""

    MARGIN = 12
    LEGEND_H = 30
    LABEL_W = 230
    ROW_H = 36

    def __init__(self):
        super().__init__()
        self._rows: list[dict] = []

    def set_data(self, summaries: list[dict]) -> None:
        def sort_key(s):
            cached, uncached = s["cached"]["mean"], s["uncached"]["mean"]
            return (cached is None, cached or 0.0, uncached or float("inf"))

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
        bar_h = (self.ROW_H - 10) / 2

        means = [
            s[key]["mean"]
            for s in self._rows
            for key in ("cached", "uncached")
            if s[key]["mean"] is not None
        ]
        max_value = max(means, default=1.0)

        top = self.MARGIN + self.LEGEND_H
        for n, s in enumerate(self._rows):
            row_top = top + n * self.ROW_H
            if n % 2:
                p.fillRect(QRectF(0, row_top, width, self.ROW_H), pal.color(QPalette.AlternateBase))

            p.setFont(self.font())
            p.setPen(text_color)
            label = fm.elidedText(server_label(s), Qt.ElideRight, self.LABEL_W - 10)
            p.drawText(
                QRectF(self.MARGIN, row_top, self.LABEL_W - 10, self.ROW_H),
                Qt.AlignVCenter | Qt.AlignLeft,
                label,
            )

            if s["cached"]["mean"] is None and s["uncached"]["mean"] is None:
                p.setPen(DEAD_COLOR if s["status"] == Status.DEAD else muted_color)
                p.drawText(
                    QRectF(bar_x, row_top, bar_max_w, self.ROW_H),
                    Qt.AlignVCenter | Qt.AlignLeft,
                    s["status"],
                )
                continue

            p.setFont(small_font)
            for k, (key, color) in enumerate((("cached", CACHED_COLOR), ("uncached", UNCACHED_COLOR))):
                value = s[key]["mean"]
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

    def _draw_legend(self, p: QPainter, text_color: QColor) -> None:
        x = self.MARGIN
        y = self.MARGIN
        fm = p.fontMetrics()
        for text, color in (("Cacheado (media)", CACHED_COLOR), ("No cacheado (media)", UNCACHED_COLOR)):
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


class ServerList(QWidget):
    """Lista editable de servidores con casilla para incluirlos en la prueba."""

    def __init__(self):
        super().__init__()
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["Nombre", "Dirección IP"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)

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
        reset_btn.setToolTip("Restaura la lista de DNS públicos predefinida")
        reset_btn.clicked.connect(self._reset)

        buttons = QHBoxLayout()
        for btn in (add_btn, remove_btn, all_btn, none_btn, reset_btn):
            buttons.addWidget(btn)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.table)
        layout.addLayout(buttons)

    def set_servers(self, servers: list[dict]) -> None:
        self.table.setRowCount(0)
        for s in servers:
            self._append(s["name"], s["address"], s.get("enabled", True))

    def servers(self) -> list[dict]:
        result = []
        for row in range(self.table.rowCount()):
            name_item, address_item = self.table.item(row, 0), self.table.item(row, 1)
            result.append({
                "name": name_item.text().strip(),
                "address": address_item.text().strip(),
                "enabled": name_item.checkState() == Qt.Checked,
            })
        return result

    def _append(self, name: str, address: str, enabled: bool = True) -> None:
        row = self.table.rowCount()
        self.table.insertRow(row)
        name_item = QTableWidgetItem(name)
        name_item.setFlags(name_item.flags() | Qt.ItemIsUserCheckable)
        name_item.setCheckState(Qt.Checked if enabled else Qt.Unchecked)
        self.table.setItem(row, 0, name_item)
        self.table.setItem(row, 1, QTableWidgetItem(address))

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

    def _remove_selected(self) -> None:
        rows = sorted({index.row() for index in self.table.selectedIndexes()}, reverse=True)
        for row in rows:
            self.table.removeRow(row)

    def _check_all(self, checked: bool) -> None:
        state = Qt.Checked if checked else Qt.Unchecked
        for row in range(self.table.rowCount()):
            self.table.item(row, 0).setCheckState(state)

    def _reset(self) -> None:
        answer = QMessageBox.question(
            self, "Restaurar lista", "¿Sustituir la lista actual por los servidores predefinidos?"
        )
        if answer == QMessageBox.Yes:
            self.set_servers(default_server_list())


RESULT_COLUMNS = [
    "Servidor",
    "Dirección",
    "Estado",
    "Cacheado\nmedia (ms)",
    "Cacheado\nmín",
    "Cacheado\nmáx",
    "No cacheado\nmedia (ms)",
    "No cacheado\nmín",
    "No cacheado\nmáx",
    "Fiabilidad",
]
SORT_COLUMN = 3  # cacheado, media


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
        servers_box = QGroupBox("Servidores DNS")
        QVBoxLayout(servers_box).addWidget(self.server_list)

        self.queries_spin = QSpinBox()
        self.queries_spin.setRange(5, 500)
        self.queries_spin.setValue(int(self._settings.value("queries", 20)))
        self.queries_spin.setToolTip("Consultas cacheadas y no cacheadas que se envían a cada servidor")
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
        self.results_table.setHorizontalHeaderLabels(RESULT_COLUMNS)
        self.results_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.results_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.results_table.verticalHeader().setVisible(False)
        header = self.results_table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeToContents)
        header.setSectionResizeMode(0, QHeaderView.Stretch)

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

        self._worker = BenchmarkWorker(
            targets, queries=self.queries_spin.value(), timeout=self.timeout_spin.value() / 1000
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
        self.results_table.setSortingEnabled(True)
        self.results_table.sortItems(SORT_COLUMN, Qt.AscendingOrder)

        tested = [s for s in self._summaries if s["cached"]["mean"] is not None]
        if any(s["status"] == Status.CANCELLED for s in self._summaries):
            self.statusBar().showMessage("Prueba detenida")
        elif tested:
            best_cached = min(tested, key=lambda s: s["cached"]["mean"])
            with_uncached = [s for s in tested if s["uncached"]["mean"] is not None]
            message = f'Prueba completada · Más rápido cacheado: {server_label(best_cached)}'
            if with_uncached:
                best_uncached = min(with_uncached, key=lambda s: s["uncached"]["mean"])
                message += f' · Más rápido no cacheado: {server_label(best_uncached)}'
            self.statusBar().showMessage(message)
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

    def _fill_row(self, row: int, s: dict) -> None:
        status_item = QTableWidgetItem(s["status"])
        if s["status"] == Status.DEAD:
            status_item.setForeground(DEAD_COLOR)
        reliability = s["reliability"]
        items = [
            QTableWidgetItem(s["name"]),
            QTableWidgetItem(s["address"]),
            status_item,
        ]
        for key in ("cached", "uncached"):
            for stat in ("mean", "min", "max"):
                value = s[key][stat]
                items.append(NumericItem(value, fmt_ms(value)))
        items.append(NumericItem(
            -reliability if reliability is not None else None,  # mayor fiabilidad primero
            f"{reliability:.0f} %" if reliability is not None else "—",
        ))
        for col, item in enumerate(items):
            self.results_table.setItem(row, col, item)

    # --- Persistencia ---

    def _load_servers(self) -> list[dict]:
        raw = self._settings.value("servers")
        if raw:
            try:
                servers = json.loads(raw)
                if isinstance(servers, list):
                    return servers
            except (TypeError, ValueError):
                pass
        return default_server_list()

    def closeEvent(self, event) -> None:
        if self._thread is not None and self._thread.isRunning():
            self._stop()
            self._thread.wait()
        self._settings.setValue("servers", json.dumps(self.server_list.servers()))
        self._settings.setValue("queries", self.queries_spin.value())
        self._settings.setValue("timeout_ms", self.timeout_spin.value())
        super().closeEvent(event)


def main() -> None:
    app = QApplication(sys.argv)
    app.setApplicationName("DNS Benchmark")
    window = MainWindow()
    window.show()
    sys.exit(app.exec())
