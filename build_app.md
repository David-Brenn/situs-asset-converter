# Building a standalone app (optional)

Colleagues without Python can get a single folder app built with PyInstaller.
Build on the target OS (Windows builds on Windows, macOS on macOS):

```bash
python -m venv .venv && . .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt pyinstaller
pyinstaller --name "Situs Asset Converter" --windowed --noconfirm \
  --collect-all OCP --collect-all meshoptimizer --collect-all fast_simplification \
  --collect-all shapely --collect-all mapbox_earcut --collect-all ezdxf \
  --collect-data trimesh situs_assets/__main__.py
```

The result is in `dist/Situs Asset Converter/`. Open Cascade makes the bundle large (≈ 400–600 MB).
The same executable also accepts the CLI commands, e.g. `"Situs Asset Converter.exe" convert part.step -o out`.
