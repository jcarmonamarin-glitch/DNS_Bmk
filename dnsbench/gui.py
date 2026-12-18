"""Interfaz gráfica (PySide6) de DNS Benchmark."""
from __future__ import annotations

import json
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed

from PySide6.QtCore import QObject, QSettings, Qt, QThread, QTimer, Signal, Slot
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from . import theme
from .engine import (
    CATEGORIES,
    FINALISTS,
    RECOMMENDED_PRE_QUERIES,
    Benchmark,
    Status,
    check_server,
    exclusion_reason,
    is_hijacking,
    is_tie,
    parse_address,
    provider_groups,
    provider_key,
    recommend,
    score_servers,
)
from .servers import default_server_list, parse_server_lines, with_current_system_servers
from .sources import ADGUARD_PAGE, Candidate, fetch_adguard_providers
from .widgets import (
    RANK_ROLE,
    STATUS_TONE,
    TONE_ROLE,
    BarChart,
    Card,
    Podium,
    ProgressPanel,
    ResultsDelegate,
    ToneDelegate,
    fmt_ms,
    server_label,
)


def set_tone(item: QTableWidgetItem, tone: str | None) -> QTableWidgetItem:
    item.setData(TONE_ROLE, tone)
    return item


def bold(item: QTableWidgetItem) -> QTableWidgetItem:
    font = QFont(item.font())
    font.setWeight(QFont.DemiBold)
    item.setFont(font)
    return item


def style_table(table: QTableWidget, row_height: int = 32) -> None:
    """Aspecto común de las tablas: sin rejilla, filas alternas y altura cómoda."""
    table.setShowGrid(False)
    table.setAlternatingRowColors(True)
    table.verticalHeader().setVisible(False)
    table.verticalHeader().setDefaultSectionSize(row_height)
    table.setSelectionBehavior(QAbstractItemView.SelectRows)
    table.setFocusPolicy(Qt.NoFocus)
    table.setWordWrap(False)
    header = table.horizontalHeader()
    header.setSectionResizeMode(QHeaderView.Interactive)
    header.setStretchLastSection(True)
    header.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    header.setHighlightSections(False)


class BenchmarkWorker(QObject):
    """Ejecuta el Benchmark en un hilo aparte y reenvía su avance como señales."""

    progress = Signal(int, int)
    server_updated = Signal(int, object)
    message = Signal(str)
    phase = Signal(str, int, int, int, int)
    finished = Signal()

    def __init__(self, servers: list[tuple[str, str]], queries: int, timeout: float,
                 pre_queries: int, protected: list[int]):
        super().__init__()
        self._benchmark = Benchmark(
            servers,
            queries=queries,
            timeout=timeout,
            pre_queries=pre_queries,
            on_update=lambda i, result: self.server_updated.emit(i, result.summary()),
            on_progress=self.progress.emit,
            on_message=self.message.emit,
            on_phase=self.phase.emit,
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

        # Resumen para la cabecera de la tarjeta («48 de 59 marcados»).
        self.summary_label = QLabel()
        self.summary_label.setObjectName("Badge")

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Nombre", "Dirección IP", "Estado"])
        style_table(self.table, 30)
        self.table.setItemDelegate(ToneDelegate(self.table))
        self.table.itemChanged.connect(self._on_item_changed)

        add_btn = QPushButton("Añadir…")
        add_btn.setToolTip("Añade uno o varios servidores (una IP por línea)")
        add_btn.clicked.connect(self._add_dialog)
        remove_btn = QPushButton("Quitar")
        remove_btn.setToolTip("Quita de la lista los servidores seleccionados")
        remove_btn.clicked.connect(self._remove_selected)
        all_btn = QPushButton("Todos")
        all_btn.setToolTip("Marca todos los servidores")
        all_btn.clicked.connect(lambda: self._check_all(True))
        none_btn = QPushButton("Ninguno")
        none_btn.setToolTip("Desmarca todos los servidores")
        none_btn.clicked.connect(lambda: self._check_all(False))
        reset_btn = QPushButton("Predefinidos")
        reset_btn.setToolTip("Restaura la lista de DNS predefinida")
        reset_btn.clicked.connect(self._reset)

        self.check_btn = QPushButton("Comprobar")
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

        # Iconos (se redibujan al cambiar el tema claro/oscuro).
        self._icon_buttons = [(add_btn, "plus"), (self.check_btn, "refresh"), (import_btn, "download")]
        self._apply_icons()
        theme.on_change(self._apply_icons)

        edit_buttons = QHBoxLayout()
        edit_buttons.setSpacing(6)
        for btn in (add_btn, remove_btn, all_btn, none_btn, reset_btn):
            edit_buttons.addWidget(btn)
        check_buttons = QHBoxLayout()
        check_buttons.setSpacing(6)
        for btn in (self.check_btn, self.remove_dead_btn, import_btn):
            check_buttons.addWidget(btn)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        layout.addWidget(self.table)
        layout.addLayout(edit_buttons)
        layout.addLayout(check_buttons)

    # Ancho máximo inicial de la columna de nombre, para que quepan la IP y el estado.
    NAME_MAX_W = 200

    def _apply_icons(self) -> None:
        color = theme.current().text_muted
        for button, name in self._icon_buttons:
            button.setIcon(theme.icon(name, color))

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
        self.check_btn.setText("Comprobando…" if checking else "Comprobar")
        self.table.setEnabled(not checking)
        self.checking_changed.emit(checking)

    def _status_of(self, row: int) -> str | None:
        item = self.table.item(row, self.STATUS_COL)
        return item.data(Qt.UserRole) if item else None

    def _set_status_item(self, row: int, text: str, state: str | None) -> None:
        item = QTableWidgetItem(text)
        item.setFlags(item.flags() & ~Qt.ItemIsEditable)
        item.setData(Qt.UserRole, state)
        set_tone(item, {self.DEAD: "danger", self.ALIVE: "success"}.get(state, "muted"))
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
        self._update_summary()

    def _update_summary(self) -> None:
        total = self.table.rowCount()
        checked = sum(
            1 for row in range(total)
            if self.table.item(row, self.NAME_COL).checkState() == Qt.Checked
        )
        self.summary_label.setText(f"{checked} de {total} marcados")

    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        # Si se edita la dirección, el estado anterior deja de ser válido.
        if item.column() == self.ADDRESS_COL:
            self._set_status_item(item.row(), "", None)
            self._update_remove_dead_btn()
        elif item.column() == self.NAME_COL:
            self._update_summary()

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
            bold(name_item)
        self.table.setItem(row, self.NAME_COL, name_item)
        self.table.setItem(row, self.ADDRESS_COL, set_tone(QTableWidgetItem(address), "muted"))
        self.table.blockSignals(False)
        self._set_status_item(row, "", None)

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
            self._update_summary()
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
    FILTER_TEXT = {True: ("Sí", "warning"), False: ("No", "success"), None: ("?", "muted")}

    def __init__(self, parent: QWidget, exclude: set[str], timeout: float):
        super().__init__(parent)
        self.setWindowTitle("Importar servidores de AdGuard")
        self.resize(900, 640)
        self._candidates: dict[str, Candidate] = {}
        self._ms: dict[str, float | None] = {}
        self._rows: dict[str, int] = {}

        title = QLabel("Importar de AdGuard")
        title.setObjectName("CardTitle")
        self.info = QLabel(f'Descargando la lista de <a href="{ADGUARD_PAGE}">proveedores DNS '
                           f'conocidos de AdGuard</a>…')
        self.info.setObjectName("Muted")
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
        for col, (header_title, tip) in enumerate(headers):
            item = QTableWidgetItem(header_title)
            item.setToolTip(tip)
            self.table.setHorizontalHeaderItem(col, item)
        style_table(self.table, 30)
        self.table.setItemDelegate(ToneDelegate(self.table))
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.itemChanged.connect(self._update_add_button)

        all_btn = QPushButton("Todos")
        all_btn.clicked.connect(lambda: self._check_all(True))
        none_btn = QPushButton("Ninguno")
        none_btn.clicked.connect(lambda: self._check_all(False))
        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.add_btn = self.buttons.button(QDialogButtonBox.Ok)
        self.add_btn.setObjectName("Primary")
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
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)
        layout.addWidget(title)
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
            filter_text, filter_tone = self.FILTER_TEXT[c.filtered]
            items = [
                name_item,
                set_tone(QTableWidgetItem(c.address), "muted"),
                QTableWidgetItem(c.section),
                set_tone(QTableWidgetItem(filter_text), filter_tone),
                set_tone(NumericItem(None, "Comprobando…"), "muted"),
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
        self.info.setObjectName("Error")
        self.info.style().unpolish(self.info)
        self.info.style().polish(self.info)

    @Slot(str, object)
    def _on_result(self, address: str, ms: float | None) -> None:
        self._ms[address] = ms
        row = self._rows[address]
        c = self._candidates[address]
        item = NumericItem(ms, f"✓ {ms:.0f} ms" if ms is not None else "✗ Sin respuesta")
        set_tone(item, "success" if ms is not None else "danger")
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
    ("Puntuación", "Tiempo estimado que cuesta el servidor al navegar, en ms; menos es mejor.\n"
     "Combina, por tipo de consulta, (mediana + p90) / 2 más 1 s por cada consulta perdida,\n"
     "con pesos 60 % cacheado, 25 % no cacheado y 15 % .com, y suma el tiempo hasta el CDN."),
    ("Cacheado", "Mediana (ms) de dominios populares que ya están en la caché del servidor:\n"
     "sobre todo, la distancia de red hasta él."),
    ("p90", "El 90 % de las consultas cacheadas tardó esto o menos (ms)."),
    ("No cacheado", "Mediana (ms) de subdominios aleatorios: el servidor tiene que preguntar\n"
     "al autoritativo del dominio."),
    ("p90", "El 90 % de las consultas no cacheadas tardó esto o menos (ms)."),
    (".com", "Mediana (ms) de dominios .com aleatorios inexistentes: el servidor tiene que\n"
     "preguntar a los servidores de .com."),
    ("p90", "El 90 % de las consultas .com tardó esto o menos (ms)."),
    ("CDN", "Tiempo medio de conexión (ms) a los servidores web (Google, YouTube, Facebook,\n"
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
        self.resize(1440, 900)
        self.setMinimumSize(1100, 680)
        self._settings = QSettings("DNSBenchmark", "DNSBenchmark")
        self._thread: QThread | None = None
        self._worker: BenchmarkWorker | None = None
        self._summaries: list[dict] = []
        self._system_indices: set[int] = set()

        # --- Opciones ---
        self.pre_queries_spin = QSpinBox()
        self.pre_queries_spin.setRange(0, 500)
        self.pre_queries_spin.setSpecialValueText("Sin clasificación")
        self.pre_queries_spin.setValue(int(self._settings.value("pre_queries", 10)))
        self.pre_queries_spin.setToolTip(
            "Rondas de clasificación que hacen todos los servidores. Al terminarlas solo\n"
            f"pasan a la final los {FINALISTS} mejores (más los empatados con el último y el\n"
            "DNS del sistema); los demás quedan descartados.\n"
            f"Conviene un mínimo de {RECOMMENDED_PRE_QUERIES} para que la medición CDN sea completa.\n"
            f"Con 0, o con {FINALISTS} servidores o menos, no hay clasificación."
        )
        self.queries_spin = QSpinBox()
        self.queries_spin.setRange(5, 500)
        self.queries_spin.setValue(int(self._settings.value("queries", 30)))
        self.queries_spin.setToolTip(
            "Rondas de la final (o de la prueba, si no hay clasificación). En cada una se envía\n"
            "una consulta cacheada, una no cacheada y una .com. Más rondas dan resultados más\n"
            "estables (GRC usa 50). Los finalistas empiezan de cero."
        )
        self.timeout_spin = QSpinBox()
        self.timeout_spin.setRange(250, 10000)
        self.timeout_spin.setSingleStep(250)
        self.timeout_spin.setSuffix(" ms")
        self.timeout_spin.setValue(int(self._settings.value("timeout_ms", 2000)))
        self.timeout_spin.setToolTip("Tiempo tras el que una consulta se da por perdida")
        for spin in (self.pre_queries_spin, self.queries_spin, self.timeout_spin):
            spin.setMinimumWidth(150)
            spin.setAlignment(Qt.AlignRight)

        options_card = Card("Opciones")
        options_form = QFormLayout()
        options_form.setHorizontalSpacing(16)
        options_form.setVerticalSpacing(10)
        options_form.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        for text, spin in (("Pre-consultas (clasificación)", self.pre_queries_spin),
                           ("Consultas (final)", self.queries_spin),
                           ("Tiempo de espera", self.timeout_spin)):
            label = QLabel(text)
            label.setObjectName("FormLabel")
            label.setToolTip(spin.toolTip())
            options_form.addRow(label, spin)
        options_card.body.addLayout(options_form)

        # --- Servidores ---
        self.server_list = ServerList()
        self.server_list.set_servers(self._load_servers())
        # Anchos de columna que dejó el usuario la última vez.
        columns = self._settings.value("server_columns")
        if columns is not None:
            self.server_list.table.horizontalHeader().restoreState(columns)
        self.server_list.check_requested.connect(self._check_servers)
        self.server_list.import_requested.connect(self._import_servers)
        self.server_list.checking_changed.connect(self._on_checking_changed)
        servers_card = Card("Servidores DNS")
        servers_card.header.addWidget(self.server_list.summary_label)
        servers_card.body.addWidget(self.server_list, 1)

        # --- Botones de la prueba ---
        self.start_btn = QPushButton("Iniciar prueba")
        self.start_btn.setObjectName("Primary")
        self.start_btn.setDefault(True)
        self.start_btn.setCursor(Qt.PointingHandCursor)
        self.start_btn.clicked.connect(self._start)
        self.stop_btn = QPushButton("Detener")
        self.stop_btn.setObjectName("Danger")
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self._stop)
        self._apply_run_icons()
        theme.on_change(self._apply_run_icons)
        run_buttons = QHBoxLayout()
        run_buttons.setSpacing(10)
        run_buttons.addWidget(self.start_btn, 2)
        run_buttons.addWidget(self.stop_btn, 1)

        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(12)
        left_layout.addWidget(servers_card, 1)
        left_layout.addWidget(options_card)
        left_layout.addLayout(run_buttons)

        # --- Progreso (arriba, a lo ancho) ---
        self.progress_panel = ProgressPanel()
        progress_card = Card(margins=18)
        progress_card.body.addWidget(self.progress_panel)
        self.pre_queries_spin.valueChanged.connect(self._plan_progress)
        self.queries_spin.valueChanged.connect(self._plan_progress)
        self._plan_progress()

        # --- Resultados ---
        self.podium = Podium()
        self.chart = BarChart()
        chart_scroll = QScrollArea()
        chart_scroll.setWidgetResizable(True)
        chart_scroll.setFrameShape(QFrame.NoFrame)
        chart_scroll.setWidget(self.chart)

        self.results_table = QTableWidget(0, len(RESULT_COLUMNS))
        self.results_table.setObjectName("Flat")
        for col, (title, tip) in enumerate(RESULT_COLUMNS):
            header_item = QTableWidgetItem(title)
            header_item.setToolTip(tip)
            self.results_table.setHorizontalHeaderItem(col, header_item)
        style_table(self.results_table, 36)
        self.results_table.setItemDelegate(ResultsDelegate(self.results_table))
        self.results_table.setEditTriggers(QAbstractItemView.NoEditTriggers)

        self.results_stack = QStackedWidget()
        self.results_stack.addWidget(chart_scroll)
        self.results_stack.addWidget(self.results_table)

        segment_box = QFrame()
        segment_box.setObjectName("SegmentBox")
        segment_layout = QHBoxLayout(segment_box)
        segment_layout.setContentsMargins(3, 3, 3, 3)
        segment_layout.setSpacing(2)
        self._view_group = QButtonGroup(self)
        for index, text in enumerate(("Gráfica", "Tabla")):
            btn = QPushButton(text)
            btn.setObjectName("Segment")
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setChecked(index == 0)
            self._view_group.addButton(btn, index)
            segment_layout.addWidget(btn)
        self._view_group.idClicked.connect(self.results_stack.setCurrentIndex)

        self.results_info = QLabel("")
        self.results_info.setObjectName("Muted")
        results_card = Card("Resultados")
        results_card.header.insertWidget(1, self.results_info)
        results_card.header.addWidget(segment_box)
        results_card.body.addWidget(self.podium)
        results_card.body.addWidget(self.results_stack, 1)

        self.splitter = QSplitter()
        self.splitter.setHandleWidth(14)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.addWidget(left)
        self.splitter.addWidget(results_card)
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setSizes([480, 960])

        central = QWidget()
        central_layout = QVBoxLayout(central)
        central_layout.setContentsMargins(16, 16, 16, 12)
        central_layout.setSpacing(14)
        central_layout.addWidget(progress_card)
        central_layout.addWidget(self.splitter, 1)
        self.setCentralWidget(central)
        self.statusBar().setSizeGripEnabled(False)
        self.statusBar().showMessage("Listo")

        # Tamaño y reparto de la ventana de la última vez.
        geometry = self._settings.value("geometry")
        if geometry is not None:
            self.restoreGeometry(geometry)
        splitter_state = self._settings.value("splitter")
        if splitter_state is not None:
            self.splitter.restoreState(splitter_state)

        # Comprobación inicial de qué servidores responden.
        QTimer.singleShot(0, self._check_servers)

    def _apply_run_icons(self) -> None:
        t = theme.current()
        self.start_btn.setIcon(theme.icon("play", t.accent_text))
        self.stop_btn.setIcon(theme.icon("stop", t.danger))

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

    def _plan_progress(self) -> None:
        self.progress_panel.plan(self.pre_queries_spin.value(), self.queries_spin.value())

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

        # El DNS del sistema pasa siempre la clasificación: es la referencia para saber
        # si merece la pena cambiar.
        self._system_indices = {i for i, s in enumerate(selected) if s.get("system")}
        self._worker = BenchmarkWorker(
            targets,
            queries=self.queries_spin.value(),
            pre_queries=self.pre_queries_spin.value(),
            timeout=self.timeout_spin.value() / 1000,
            protected=sorted(self._system_indices),
        )
        self._summaries = self._worker.initial_summaries()
        self._reset_results_table()
        self.chart.set_data(self._summaries)
        self.podium.set_results([])
        self.results_info.setText(f"{len(targets)} servidores")
        self.progress_panel.start(self.pre_queries_spin.value(), self.queries_spin.value())

        self._thread = QThread()
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.server_updated.connect(self._on_server_updated)
        self._worker.progress.connect(self.progress_panel.set_total)
        self._worker.message.connect(self.statusBar().showMessage)
        self._worker.phase.connect(self.progress_panel.set_phase)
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
        self.pre_queries_spin.setEnabled(not running)
        self.timeout_spin.setEnabled(not running)

    @Slot(int, object)
    def _on_server_updated(self, index: int, summary: dict) -> None:
        self._summaries[index] = summary
        self._fill_row(index, summary)
        self.chart.set_data(self._summaries)

    @Slot()
    def _on_finished(self) -> None:
        self._set_running(False)
        for s in self._summaries:
            if s["status"] == Status.DEAD:
                self.server_list.set_status(s["address"], None)

        cancelled = any(s["status"] == Status.CANCELLED for s in self._summaries)
        self.progress_panel.finish(cancelled)
        # Con una prueba detenida a medias los datos no son comparables: sin
        # puntuación ni top 3.
        top = [] if cancelled else recommend(self._summaries)
        scores: list[float | None] = [None] * len(self._summaries)
        if not cancelled:
            scores = score_servers(self._summaries)
            ranks = {index: rank for rank, index in enumerate(top, start=1)}
            # Las otras IPs de un servicio del podio no tienen puesto propio: se indica de cuál son.
            same_service = {}
            for group in provider_groups(self._summaries, scores):
                if group[0] in ranks:
                    for other in group[1:]:
                        same_service[other] = (f"Otra IP de «{self._summaries[group[0]]['name']}» "
                                               f"({ranks[group[0]]}º)")
            for i, s in enumerate(self._summaries):
                self._summaries[i] = {
                    **s,
                    "score": scores[i],
                    "rank": ranks.get(i),
                    "note": exclusion_reason(s) or same_service.get(i, ""),
                }
                # La ordenación sigue desactivada: la fila coincide con el índice.
                self._fill_row(i, self._summaries[i])
        self.chart.set_data(self._summaries)

        self.results_table.setSortingEnabled(True)
        self.results_table.sortItems(SORT_COLUMN, Qt.AscendingOrder)
        self.results_table.resizeColumnsToContents()

        finalists = sum(1 for s in self._summaries
                        if s["status"] not in (Status.ELIMINATED, Status.DEAD))
        eliminated = sum(1 for s in self._summaries if s["status"] == Status.ELIMINATED)
        info = f"{finalists} {'finalistas' if eliminated else 'servidores'}"
        if eliminated:
            info += f" · {eliminated} descartados"
        self.results_info.setText(info)

        tie = len(top) > 1 and is_tie(scores[top[0]], scores[top[1]])
        if cancelled:
            self.statusBar().showMessage("Prueba detenida")
        elif top:
            self._show_podium(top, scores, tie)
            podium = " · ".join(
                f"{rank}º {server_label(self._summaries[i])}" for rank, i in enumerate(top, start=1)
            )
            message = f"Prueba completada · Recomendados: {podium}"
            if tie:
                message += " · 1º y 2º empatados: la diferencia está dentro del margen de error"
            self.statusBar().showMessage(message)
        elif any(s["cached"]["median"] is not None for s in self._summaries):
            self.statusBar().showMessage(
                "Prueba completada: ningún servidor cumple los requisitos para recomendarlo "
                "(mira la columna «Observaciones» de la tabla)"
            )
        else:
            self.statusBar().showMessage("Prueba completada: ningún servidor respondió")

    def _show_podium(self, top: list[int], scores: list[float | None], tie: bool) -> None:
        """Rellena el podio y la comparación con el DNS que usa ahora el sistema.

        Los puestos son por servicio (ver `recommend`): cada tarjeta muestra la mejor IP y,
        si la hay, la otra IP del mismo servicio, que sirve de DNS secundario.
        """
        groups = provider_groups(self._summaries, scores)
        group_of = {i: group for group in groups for i in group}
        system_groups = [g for g in groups if any(i in self._system_indices for i in g)]
        reference_group = system_groups[0] if system_groups else None
        # Se compara con la IP del sistema, que es la que se está usando de verdad.
        reference = (next(i for i in reference_group if i in self._system_indices)
                     if reference_group else None)

        entries = []
        for rank, i in enumerate(top, start=1):
            s = self._summaries[i]
            group = group_of[i]
            is_system = group is reference_group
            delta = None
            if reference is not None and not is_system:
                delta = (scores[reference] - scores[i]) / scores[reference]
            others = [self._summaries[j]["address"] for j in group if j != i]
            entries.append({
                "rank": rank,
                "name": s["name"],
                "address": s["address"],
                "secondary": others[0] if others else None,
                "score": scores[i],
                "system": is_system,
                "delta": delta,
            })

        footer, tone = "", "muted"
        if reference is not None:
            s = self._summaries[reference]
            if reference_group[0] in top:
                footer, tone = "Tu DNS actual ya está entre los mejores: no hace falta cambiarlo.", "success"
            else:
                footer = (f"Tu DNS actual, {server_label(s)}, queda {groups.index(reference_group) + 1}º "
                          f"de {len(groups)} servicios con {scores[reference]:.1f} ms.")
        elif self._system_indices:
            s = self._summaries[min(self._system_indices)]
            reason = exclusion_reason(s) or "sin datos"
            footer, tone = f"Tu DNS actual ({server_label(s)}) no puede recomendarse: {reason}.", "warning"
        if tie:
            footer += "  1º y 2º están empatados: la diferencia está dentro del margen de error."
        self.podium.set_results(entries, footer.strip(), tone)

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
        reliability = s["reliability"]
        rank = s.get("rank")
        score = s.get("score")
        # Al ordenar por esta columna va primero el podio, después el resto por
        # puntuación y por último los excluidos por latencia cacheada.
        cached_median = s["cached"]["median"]
        eliminated = s["status"] == Status.ELIMINATED
        if rank:
            sort_value = rank
        elif eliminated:
            # Después de todos los que han llegado a la final.
            sort_value = 2e9 + (cached_median or 0.0)
        elif score is not None:
            sort_value = 1e6 + score
        elif cached_median is not None:
            sort_value = 1e9 + cached_median
        else:
            sort_value = None
        # El puesto se dibuja como medalla (ResultsDelegate); la celda no lleva texto.
        rank_item = NumericItem(sort_value, "")
        items = [
            rank_item,
            bold(QTableWidgetItem(s["name"])),
            set_tone(QTableWidgetItem(s["address"]), "muted"),
            set_tone(QTableWidgetItem(s["status"]), STATUS_TONE.get(s["status"])),
            NumericItem(score, fmt_ms(score)),
        ]
        if score is not None:
            bold(items[-1])
        for key in CATEGORIES:
            for stat in ("median", "p90"):
                value = s[key][stat]
                item = NumericItem(value, fmt_ms(value))
                items.append(set_tone(item, "muted") if stat == "p90" else item)
        items.append(NumericItem(s["cdn_ms"], fmt_ms(s["cdn_ms"])))
        items.append(NumericItem(
            -reliability if reliability is not None else None,  # mayor fiabilidad primero
            f"{reliability:.0f} %" if reliability is not None else "—",
        ))
        note = s.get("note") or ("Secuestra NXDOMAIN" if is_hijacking(s) else "")
        items.append(set_tone(QTableWidgetItem(note), "warning" if is_hijacking(s) else "muted"))
        for col, item in enumerate(items):
            item.setData(RANK_ROLE, rank)
            if eliminated and col != 3:
                set_tone(item, "faint")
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
        self._settings.setValue("pre_queries", self.pre_queries_spin.value())
        self._settings.setValue("timeout_ms", self.timeout_spin.value())
        self._settings.setValue("geometry", self.saveGeometry())
        self._settings.setValue("splitter", self.splitter.saveState())
        super().closeEvent(event)


def main() -> None:
    app = QApplication(sys.argv)
    app.setApplicationName("DNS Benchmark")
    theme.ThemeManager(app)
    window = MainWindow()
    window.show()
    sys.exit(app.exec())
