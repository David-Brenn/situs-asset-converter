"""Desktop window: drop files, press Convert, see clearly what worked."""
from __future__ import annotations

import os
import sys
import threading

from PySide6.QtCore import QObject, QSettings, Qt, QThread, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFont, QIcon, QPixmap, QPainter, QBrush
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox, QDoubleSpinBox,
                               QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel,
                               QLineEdit, QMainWindow, QMessageBox, QPushButton, QSpinBox, QSplitter,
                               QTableWidget, QTableWidgetItem, QTextBrowser, QVBoxLayout, QWidget)

from . import __version__
from .pipeline import SUPPORTED_EXTENSIONS, default_output_path, inspect_file
from .report import FAIL, OK, WARN, Report
from .settings import PRESETS, Settings

STATUS_STYLE = {
    "waiting":  ("Waiting", "#8a8f98"),
    "running":  ("Converting…", "#2f6fd6"),
    "checking": ("Checking…", "#2f6fd6"),
    OK:         ("✓ Ready", "#1f8a4c"),
    WARN:       ("⚠ Ready – see warnings", "#b7791f"),
    FAIL:       ("✗ Failed", "#c53030"),
}
LEVEL_HTML = {OK: ("✓", "#1f8a4c"), WARN: ("⚠", "#b7791f"), FAIL: ("✗", "#c53030")}
COL_FILE, COL_STATUS, COL_TRIS, COL_DRAW, COL_MATS, COL_OUT = range(6)
FILE_FILTER = ("Models (" + " ".join(f"*{e}" for e in sorted(SUPPORTED_EXTENSIONS)) + ");;"
               "CAD (*.step *.stp *.iges *.igs *.brep);;2D drawing (*.dxf);;glTF (*.glb *.gltf);;All files (*)")


class Worker(QObject):
    log = Signal(int, str)
    started = Signal(int)
    finished_one = Signal(int, dict)
    all_done = Signal()

    def __init__(self, jobs, settings: Settings, check_only=False):
        super().__init__()
        self.jobs, self.settings, self.check_only = jobs, settings, check_only
        self.cancel = threading.Event()

    def run(self):
        from .worker import run_isolated
        for row, inp, out in self.jobs:
            if self.cancel.is_set():
                break
            self.started.emit(row)
            if self.check_only:
                rep = inspect_file(inp, self.settings)
            else:
                rep = run_isolated(inp, out, self.settings, log=lambda m, r=row: self.log.emit(r, m),
                                   cancel_event=self.cancel)
            self.finished_one.emit(row, rep.to_dict())
        self.all_done.emit()


class FileTable(QTableWidget):
    files_dropped = Signal(list)

    def __init__(self):
        super().__init__(0, 6)
        self.setHorizontalHeaderLabels(["File", "Status", "Triangles", "Draw calls", "Materials", "Output"])
        self.setAcceptDrops(True)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.verticalHeader().setVisible(False)
        self.setAlternatingRowColors(True)
        h = self.horizontalHeader()
        h.setSectionResizeMode(COL_FILE, QHeaderView.Stretch)
        for c in (COL_STATUS, COL_TRIS, COL_DRAW, COL_MATS):
            h.setSectionResizeMode(c, QHeaderView.ResizeToContents)
        h.setSectionResizeMode(COL_OUT, QHeaderView.Stretch)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    dragMoveEvent = dragEnterEvent

    def dropEvent(self, e):
        paths = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        self.files_dropped.emit(paths)
        e.acceptProposedAction()

    def paintEvent(self, e):
        super().paintEvent(e)
        if self.rowCount() == 0:
            p = QPainter(self.viewport())
            p.setPen(QColor("#8a8f98"))
            f = p.font(); f.setPointSize(f.pointSize() + 2); p.setFont(f)
            p.drawText(self.viewport().rect(), Qt.AlignCenter,
                       "Drop CAD or 3D files here\n\nSTEP · IGES · BREP · DXF (2D) · GLB · glTF · OBJ · STL · PLY")


def _app_icon():
    pm = QPixmap(64, 64); pm.fill(Qt.transparent)
    p = QPainter(pm); p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(QBrush(QColor("#2f6fd6"))); p.setPen(Qt.NoPen); p.drawRoundedRect(4, 4, 56, 56, 12, 12)
    p.setPen(QColor("white")); f = QFont(); f.setBold(True); f.setPointSize(22); p.setFont(f)
    p.drawText(pm.rect(), Qt.AlignCenter, "S"); p.end()
    return QIcon(pm)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"Situs Asset Converter {__version__}")
        self.setWindowIcon(_app_icon())
        self.resize(1180, 760)
        self.qs = QSettings("Situs", "AssetConverter")
        self.reports: dict[int, Report] = {}
        self.logs: dict[int, list] = {}
        self.thread = None
        self.worker = None

        central = QWidget(); self.setCentralWidget(central)
        root = QVBoxLayout(central)

        title = QLabel("<b style='font-size:16px'>Situs Asset Converter</b>"
                       "<span style='color:#666'>  –  CAD &amp; 3D files → headset-ready GLB</span>")
        root.addWidget(title)

        split = QSplitter(Qt.Horizontal); root.addWidget(split, 1)

        # ---- left: files + details
        left = QWidget(); lv = QVBoxLayout(left); lv.setContentsMargins(0, 0, 0, 0)
        self.table = FileTable()
        self.table.files_dropped.connect(self.add_paths)
        self.table.itemSelectionChanged.connect(self.show_details)
        self.table.cellDoubleClicked.connect(self.open_output_of_row)
        lv.addWidget(self.table, 3)
        row = QHBoxLayout()
        b_add = QPushButton("Add files…"); b_add.clicked.connect(self.pick_files)
        b_rm = QPushButton("Remove"); b_rm.clicked.connect(self.remove_selected)
        b_clear = QPushButton("Clear"); b_clear.clicked.connect(self.clear)
        self.b_check = QPushButton("Check GLBs only"); self.b_check.clicked.connect(lambda: self.start(True))
        self.b_check.setToolTip("Check selected/all GLB files against the headset limits without converting")
        row.addWidget(b_add); row.addWidget(b_rm); row.addWidget(b_clear); row.addStretch(1)
        row.addWidget(self.b_check)
        lv.addLayout(row)
        self.details = QTextBrowser(); self.details.setOpenExternalLinks(False)
        self.details.anchorClicked.connect(lambda u: QDesktopServices.openUrl(u))
        self.details.setOpenLinks(False)
        lv.addWidget(self.details, 2)
        split.addWidget(left)

        # ---- right: settings + actions
        right = QWidget(); rv = QVBoxLayout(right); rv.setContentsMargins(6, 0, 0, 0)
        g = QGroupBox("Optimisation"); f = QFormLayout(g)
        self.preset = QComboBox(); self.preset.addItems(list(PRESETS) + ["Custom"])
        self.preset.currentTextChanged.connect(self.apply_preset)
        self.tris = QSpinBox(); self.tris.setRange(1_000, 2_000_000); self.tris.setSingleStep(10_000)
        self.tris.setGroupSeparatorShown(True)
        self.tris.valueChanged.connect(self.mark_custom)
        self.tex = QComboBox(); self.tex.addItems(["512", "1024", "2048"])
        self.tex.currentTextChanged.connect(self.mark_custom)
        self.merge = QCheckBox("Merge parts by material (fewer draw calls)")
        self.dupes = QCheckBox("Remove doubled surfaces (z-fighting)")
        self.pivot = QCheckBox("Pivot at bottom centre")
        self.fit = QDoubleSpinBox(); self.fit.setRange(0, 100); self.fit.setDecimals(2); self.fit.setSuffix(" m")
        self.fit.setSpecialValueText("off (keep real size)")
        f.addRow("Preset", self.preset)
        f.addRow("Triangle budget", self.tris)
        f.addRow("Max texture (px)", self.tex)
        f.addRow(self.merge); f.addRow(self.dupes); f.addRow(self.pivot)
        f.addRow("Fit longest side", self.fit)
        rv.addWidget(g)

        g2 = QGroupBox("CAD import (STEP / IGES)"); f2 = QFormLayout(g2)
        self.quality = QComboBox(); self.quality.addItems(["coarse", "medium", "fine"])
        self.cad_up = QComboBox(); self.cad_up.addItems(["Z-up (most CAD)", "Y-up"])
        self.colors = QComboBox()
        self.colors.addItems(["Keep CAD colours (palette if none)", "Colour palette per part", "Single grey"])
        f2.addRow("Tessellation", self.quality)
        f2.addRow("Up axis", self.cad_up)
        f2.addRow("Colours", self.colors)
        rv.addWidget(g2)

        g3 = QGroupBox("Mesh import (GLB / OBJ / STL)"); f3 = QFormLayout(g3)
        self.unit = QComboBox(); self.unit.addItems(["auto", "m", "cm", "mm", "in"])
        self.mesh_up = QComboBox(); self.mesh_up.addItems(["auto", "y", "z"])
        f3.addRow("Units", self.unit); f3.addRow("Up axis", self.mesh_up)
        rv.addWidget(g3)

        g5 = QGroupBox("2D DXF (extrude / sweep)"); f5 = QFormLayout(g5)
        self.dxf_h = QDoubleSpinBox(); self.dxf_h.setRange(0, 100); self.dxf_h.setDecimals(3); self.dxf_h.setSuffix(" m")
        self.dxf_h.setSpecialValueText("auto")
        self.dxf_h.setToolTip("Extrusion height of closed shapes")
        self.dxf_r = QDoubleSpinBox(); self.dxf_r.setRange(0, 10); self.dxf_r.setDecimals(4); self.dxf_r.setSuffix(" m")
        self.dxf_r.setSpecialValueText("auto")
        self.dxf_r.setToolTip("Tube radius of open lines")
        f5.addRow("Extrusion height", self.dxf_h); f5.addRow("Line tube radius", self.dxf_r)
        rv.addWidget(g5)

        g4 = QGroupBox("Output"); v4 = QVBoxLayout(g4)
        self.same_dir = QCheckBox("Next to the input file")
        self.same_dir.toggled.connect(lambda on: (self.out_dir.setEnabled(not on), self.b_out.setEnabled(not on)))
        orow = QHBoxLayout()
        self.out_dir = QLineEdit(); self.out_dir.setPlaceholderText("e.g. the folder the Situs host serves")
        self.b_out = QPushButton("…"); self.b_out.setFixedWidth(32); self.b_out.clicked.connect(self.pick_out_dir)
        orow.addWidget(self.out_dir); orow.addWidget(self.b_out)
        self.write_report = QCheckBox("Also write a .report.json")
        v4.addWidget(self.same_dir); v4.addLayout(orow); v4.addWidget(self.write_report)
        b_open = QPushButton("Open output folder"); b_open.clicked.connect(self.open_out_dir)
        v4.addWidget(b_open)
        rv.addWidget(g4)

        rv.addStretch(1)
        self.b_go = QPushButton("Convert")
        self.b_go.setMinimumHeight(42)
        self.b_go.setStyleSheet("QPushButton{background:#2f6fd6;color:white;font-weight:bold;font-size:14px;"
                                "border-radius:6px} QPushButton:disabled{background:#9db8e8}")
        self.b_go.clicked.connect(lambda: self.start(False))
        self.b_cancel = QPushButton("Cancel"); self.b_cancel.setEnabled(False)
        self.b_cancel.clicked.connect(self.cancel)
        rv.addWidget(self.b_go); rv.addWidget(self.b_cancel)
        split.addWidget(right)
        split.setSizes([800, 380])

        self.statusBar().showMessage("Drop files to begin")
        self.load_settings()
        self.show_details()

    # ------------------------------------------------------------ settings
    def load_settings(self):
        d = Settings()
        qs = self.qs
        self.tris.setValue(int(qs.value("target_triangles", d.target_triangles)))
        self.tex.setCurrentText(str(qs.value("max_texture_size", d.max_texture_size)))
        self.merge.setChecked(qs.value("merge", True, type=bool))
        self.dupes.setChecked(qs.value("dupes", True, type=bool))
        self.pivot.setChecked(qs.value("pivot", True, type=bool))
        self.fit.setValue(float(qs.value("fit", 0.0)))
        self.quality.setCurrentText(qs.value("quality", d.tessellation))
        self.cad_up.setCurrentIndex(int(qs.value("cad_up", 0)))
        self.colors.setCurrentIndex(int(qs.value("colors", 0)))
        self.unit.setCurrentText(qs.value("unit", "auto"))
        self.mesh_up.setCurrentText(qs.value("mesh_up", "auto"))
        self.dxf_h.setValue(float(qs.value("dxf_h", 0.0))); self.dxf_r.setValue(float(qs.value("dxf_r", 0.0)))
        self.same_dir.setChecked(qs.value("same_dir", True, type=bool))
        self.out_dir.setText(qs.value("out_dir", ""))
        self.out_dir.setEnabled(not self.same_dir.isChecked()); self.b_out.setEnabled(not self.same_dir.isChecked())
        self.write_report.setChecked(qs.value("write_report", False, type=bool))
        self.preset.blockSignals(True)
        self.preset.setCurrentText(qs.value("preset", list(PRESETS)[0]))
        self.preset.blockSignals(False)

    def save_settings(self):
        s = self.current_settings()
        qs = self.qs
        qs.setValue("target_triangles", s.target_triangles); qs.setValue("max_texture_size", s.max_texture_size)
        qs.setValue("merge", s.merge_by_material); qs.setValue("dupes", s.remove_duplicates)
        qs.setValue("pivot", s.pivot_bottom_center); qs.setValue("fit", s.fit_size_m)
        qs.setValue("quality", s.tessellation); qs.setValue("cad_up", self.cad_up.currentIndex())
        qs.setValue("colors", self.colors.currentIndex()); qs.setValue("unit", s.mesh_unit)
        qs.setValue("mesh_up", s.mesh_up_axis); qs.setValue("dxf_h", s.dxf_extrude_m)
        qs.setValue("dxf_r", s.dxf_line_radius_m); qs.setValue("same_dir", self.same_dir.isChecked())
        qs.setValue("out_dir", self.out_dir.text()); qs.setValue("write_report", s.write_report)
        qs.setValue("preset", self.preset.currentText())

    def current_settings(self) -> Settings:
        s = Settings()
        s.target_triangles = self.tris.value()
        s.max_texture_size = int(self.tex.currentText())
        s.merge_by_material = self.merge.isChecked()
        s.remove_duplicates = self.dupes.isChecked()
        s.pivot_bottom_center = self.pivot.isChecked()
        s.fit_size_m = self.fit.value()
        s.tessellation = self.quality.currentText()
        s.cad_up_axis = "z" if self.cad_up.currentIndex() == 0 else "y"
        s.color_mode = ["keep", "auto", "mono"][self.colors.currentIndex()]
        s.mesh_unit = self.unit.currentText()
        s.mesh_up_axis = self.mesh_up.currentText()
        s.dxf_extrude_m = self.dxf_h.value()
        s.dxf_line_radius_m = self.dxf_r.value()
        s.write_report = self.write_report.isChecked()
        return s

    def apply_preset(self, name):
        if name in PRESETS:
            p = PRESETS[name]
            for w in (self.tris, self.tex):
                w.blockSignals(True)
            self.tris.setValue(p["target_triangles"]); self.tex.setCurrentText(str(p["max_texture_size"]))
            for w in (self.tris, self.tex):
                w.blockSignals(False)

    def mark_custom(self, *_):
        name = self.preset.currentText()
        if name in PRESETS:
            p = PRESETS[name]
            if self.tris.value() != p["target_triangles"] or self.tex.currentText() != str(p["max_texture_size"]):
                self.preset.blockSignals(True); self.preset.setCurrentText("Custom"); self.preset.blockSignals(False)

    # ------------------------------------------------------------ file list
    def pick_files(self):
        start = self.qs.value("last_in_dir", os.path.expanduser("~"))
        paths, _ = QFileDialog.getOpenFileNames(self, "Add models", start, FILE_FILTER)
        if paths:
            self.qs.setValue("last_in_dir", os.path.dirname(paths[0]))
            self.add_paths(paths)

    def pick_out_dir(self):
        d = QFileDialog.getExistingDirectory(self, "Output folder", self.out_dir.text() or os.path.expanduser("~"))
        if d:
            self.out_dir.setText(d)

    def add_paths(self, paths):
        existing = {self.table.item(r, COL_FILE).data(Qt.UserRole) for r in range(self.table.rowCount())}
        skipped = []
        for p in paths:
            if os.path.isdir(p):
                self.add_paths([os.path.join(p, f) for f in sorted(os.listdir(p))])
                continue
            if os.path.splitext(p)[1].lower() not in SUPPORTED_EXTENSIONS:
                skipped.append(os.path.basename(p)); continue
            if p in existing:
                continue
            r = self.table.rowCount(); self.table.insertRow(r)
            it = QTableWidgetItem(os.path.basename(p)); it.setData(Qt.UserRole, p); it.setToolTip(p)
            self.table.setItem(r, COL_FILE, it)
            for c in range(1, 6):
                self.table.setItem(r, c, QTableWidgetItem(""))
            self.set_status(r, "waiting")
        if skipped:
            self.statusBar().showMessage("Skipped unsupported: " + ", ".join(skipped[:5]), 8000)
        self.table.viewport().update()

    def remove_selected(self):
        if self.thread:
            return
        for r in sorted({i.row() for i in self.table.selectedIndexes()}, reverse=True):
            self.table.removeRow(r)
        self.reports.clear(); self.logs.clear()
        for r in range(self.table.rowCount()):
            self.set_status(r, "waiting")
        self.show_details()

    def clear(self):
        if self.thread:
            return
        self.table.setRowCount(0); self.reports.clear(); self.logs.clear(); self.show_details()

    def set_status(self, row, key):
        text, color = STATUS_STYLE[key]
        it = self.table.item(row, COL_STATUS)
        it.setText(text); it.setForeground(QColor(color))
        f = it.font(); f.setBold(key in (OK, WARN, FAIL)); it.setFont(f)

    # ------------------------------------------------------------ running
    def output_for(self, inp):
        if self.same_dir.isChecked() or not self.out_dir.text().strip():
            return default_output_path(inp, None)
        return default_output_path(inp, self.out_dir.text().strip())

    def start(self, check_only):
        if self.thread:
            return
        rows = sorted({i.row() for i in self.table.selectedIndexes()}) or list(range(self.table.rowCount()))
        if not rows:
            self.pick_files(); return
        if not check_only and not self.same_dir.isChecked():
            d = self.out_dir.text().strip()
            if not d:
                QMessageBox.warning(self, "Output folder", "Choose an output folder or tick 'Next to the input file'.")
                return
            try:
                os.makedirs(d, exist_ok=True)
            except OSError as e:
                QMessageBox.critical(self, "Output folder", f"Cannot create the output folder:\n{e}"); return
        jobs = []
        for r in rows:
            inp = self.table.item(r, COL_FILE).data(Qt.UserRole)
            if check_only and not inp.lower().endswith((".glb", ".gltf")):
                continue
            jobs.append((r, inp, self.output_for(inp)))
            self.set_status(r, "waiting"); self.logs[r] = []; self.reports.pop(r, None)
        if not jobs:
            self.statusBar().showMessage("'Check' works on GLB/glTF files – select some or use Convert.", 6000)
            return
        self.save_settings()
        self.thread = QThread(self)
        self.worker = Worker(jobs, self.current_settings(), check_only)
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self.worker.started.connect(lambda r: self.set_status(r, "checking" if check_only else "running"))
        self.worker.log.connect(self.on_log)
        self.worker.finished_one.connect(self.on_result)
        self.worker.all_done.connect(self.on_all_done)
        self.b_go.setEnabled(False); self.b_check.setEnabled(False); self.b_cancel.setEnabled(True)
        self.statusBar().showMessage(f"Processing {len(jobs)} file(s)…")
        self.thread.start()

    def cancel(self):
        if self.worker:
            self.worker.cancel.set()
            self.statusBar().showMessage("Cancelling…")

    def on_log(self, row, msg):
        self.logs.setdefault(row, []).append(msg)
        self.statusBar().showMessage(f"{self.table.item(row, COL_FILE).text()}: {msg.strip()}")
        if row in self.selected_rows():
            self.show_details()

    def on_result(self, row, d):
        rep = Report.from_dict(d)
        self.reports[row] = rep
        self.set_status(row, rep.status if not rep.error else FAIL)
        a = rep.after or {}
        b = rep.before or {}
        def fmt(key):
            if key not in a:
                return ""
            if b and key in b and b[key] != a[key] and rep.output_path:
                return f"{b[key]:,} → {a[key]:,}"
            return f"{a[key]:,}"
        self.table.item(row, COL_TRIS).setText(fmt("triangles"))
        self.table.item(row, COL_DRAW).setText(fmt("draw_calls"))
        self.table.item(row, COL_MATS).setText(fmt("materials"))
        out = rep.output_path if (rep.output_path and not rep.error) else ""
        self.table.item(row, COL_OUT).setText(out)
        self.table.item(row, COL_OUT).setToolTip(out)
        if not self.selected_rows():
            self.table.selectRow(row)
        self.show_details()

    def on_all_done(self):
        self.thread.quit(); self.thread.wait()
        self.thread = None; self.worker = None
        self.b_go.setEnabled(True); self.b_check.setEnabled(True); self.b_cancel.setEnabled(False)
        n = len(self.reports)
        fails = sum(1 for r in self.reports.values() if r.status == FAIL)
        warns = sum(1 for r in self.reports.values() if r.status == WARN)
        msg = f"Done: {n - fails} of {n} ready" + (f", {warns} with warnings" if warns else "") \
              + (f", {fails} failed" if fails else "")
        self.statusBar().showMessage(msg)

    # ------------------------------------------------------------ details
    def selected_rows(self):
        return sorted({i.row() for i in self.table.selectedIndexes()})

    def show_details(self):
        rows = self.selected_rows()
        if not rows:
            self.details.setHtml(
                "<p style='color:#666'>Select a file to see what happened.</p>"
                "<p style='color:#666'><b>What the converter does:</b> tessellates CAD, converts to metres / Y-up, "
                "removes doubled surfaces, merges parts by material, simplifies to the triangle budget, "
                "downsizes textures to PNG/JPG and writes a clean GLB without extensions – then checks the "
                "result against what the VIVE Focus headsets can handle.</p>")
            return
        r = rows[0]
        name = self.table.item(r, COL_FILE).text()
        rep = self.reports.get(r)
        h = [f"<h3 style='margin:2px'>{name}</h3>"]
        if rep:
            text, color = STATUS_STYLE[rep.status]
            h.append(f"<p style='color:{color};font-weight:bold;font-size:14px'>{text}"
                     f"<span style='color:#666;font-weight:normal'>  ({rep.seconds:.1f} s)</span></p>")
            if rep.error:
                h.append(f"<p style='color:#c53030'><b>Error:</b> {rep.error}</p>")
            if rep.output_path and not rep.error:
                url = QUrl.fromLocalFile(os.path.dirname(rep.output_path)).toString()
                h.append(f"<p>Output: <a href='{url}'>{rep.output_path}</a></p>")
            if rep.checks:
                h.append("<p><b>Headset check</b></p><table cellspacing=2>")
                for c in rep.checks:
                    sym, col = LEVEL_HTML[c.level]
                    h.append(f"<tr><td style='color:{col};font-weight:bold'>{sym}</td><td>{c.message}</td></tr>")
                h.append("</table>")
            notes = [n for n in rep.notes if "Traceback" not in n]
            if notes:
                h.append("<p><b>What was done</b></p><ul style='margin-top:0'>")
                h += [f"<li>{n}</li>" for n in notes]
                h.append("</ul>")
            tb = [n for n in rep.notes if "Traceback" in n]
            if tb:
                h.append("<details><pre style='font-size:10px'>" + tb[0] + "</pre></details>")
        log = self.logs.get(r)
        if log:
            h.append("<p><b>Log</b></p><pre style='color:#555;font-size:11px'>" + "\n".join(log) + "</pre>")
        if not rep and not log:
            h.append("<p style='color:#666'>Not processed yet. Press <b>Convert</b>.</p>")
        self.details.setHtml("".join(h))

    def open_output_of_row(self, row, col):
        rep = self.reports.get(row)
        if rep and rep.output_path and os.path.exists(rep.output_path):
            QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(rep.output_path)))

    def open_out_dir(self):
        d = self.out_dir.text().strip()
        if self.same_dir.isChecked() or not d:
            rows = self.selected_rows() or list(range(self.table.rowCount()))
            if rows:
                d = os.path.dirname(self.table.item(rows[0], COL_FILE).data(Qt.UserRole))
        if d and os.path.isdir(d):
            QDesktopServices.openUrl(QUrl.fromLocalFile(d))

    def closeEvent(self, e):
        if self.worker:
            self.worker.cancel.set()
        if self.thread:
            self.thread.quit(); self.thread.wait(3000)
        self.save_settings()
        super().closeEvent(e)


def main():
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName("Situs Asset Converter")
    app.setStyle("Fusion")
    w = MainWindow()
    files = [a for a in sys.argv[1:] if os.path.isfile(a)]
    if files:
        w.add_paths(files)
    w.show()
    return app.exec()
