"""Headless GUI smoke test: add files, convert, screenshot."""
import os, sys, time
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, ".")
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication
QSettings.setDefaultFormat(QSettings.IniFormat)
from situs_assets.gui import MainWindow

if __name__ == "__main__":
    app = QApplication(sys.argv)
    w = MainWindow(); w.resize(1280, 800); w.show()
    w.same_dir.setChecked(False); w.out_dir.setText("/tmp/gui_out")
    w.add_paths(sys.argv[1:])
    w.start(False)
    t0 = time.time()
    while w.thread is not None and time.time() - t0 < 300:
        app.processEvents(); time.sleep(0.05)
    w.table.selectRow(0); app.processEvents()
    w.grab().save("/tmp/gui_out/screenshot.png")
    print({w.table.item(r, 0).text(): w.table.item(r, 1).text() for r in range(w.table.rowCount())})
    w.close()
