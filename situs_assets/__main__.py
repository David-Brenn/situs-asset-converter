import multiprocessing
import sys

if __name__ == "__main__":
    multiprocessing.freeze_support()   # needed for frozen (PyInstaller) builds
    from situs_assets.cli import main
    sys.exit(main() or 0)
