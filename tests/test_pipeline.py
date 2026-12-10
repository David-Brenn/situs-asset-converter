"""pytest: end-to-end checks on generated inputs (run from the repo root: python -m pytest tests)."""
import os, sys, subprocess
import numpy as np
import pytest
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from situs_assets.pipeline import convert_file, inspect_file
from situs_assets.settings import Settings
from situs_assets.gltf_inspect import inspect_gltf, read_gltf

HERE = os.path.dirname(__file__)


@pytest.fixture(scope="session")
def step_file(tmp_path_factory):
    d = tmp_path_factory.mktemp("in")
    p = str(d / "asm.step")
    subprocess.run([sys.executable, os.path.join(HERE, "make_test_step.py"), p, "200"], check=True,
                   capture_output=True)
    return p


@pytest.fixture(scope="session")
def glb_file(tmp_path_factory):
    d = tmp_path_factory.mktemp("in")
    p = str(d / "heavy.glb")
    subprocess.run([sys.executable, os.path.join(HERE, "make_test_glb.py"), p], check=True,
                   capture_output=True)
    return p


def test_step_units_axis_merge(step_file, tmp_path):
    r = convert_file(step_file, str(tmp_path / "a.glb"), Settings(), log=lambda m: None)
    assert r.status == "ok", r.error
    st = inspect_gltf(r.output_path)
    assert st.draw_calls <= 6                       # 200+ parts -> one mesh per material
    w, h, d = st.size_m
    assert abs(w - 0.4) < 1e-3 and abs(h - 0.41) < 1e-3   # mm -> m, Z-up -> Y-up (Y is height)
    assert abs(st.bounds_min[1]) < 1e-6               # pivot at bottom
    assert not st.extensions_used
    assert any("duplicated" in n for n in r.notes)    # doubled base plate removed


def test_step_budget(step_file, tmp_path):
    r = convert_file(step_file, str(tmp_path / "b.glb"),
                     Settings(target_triangles=5000, tessellation="fine"), log=lambda m: None)
    assert r.status == "ok", r.error
    assert r.after["triangles"] <= 5000


def test_glb_textures_and_budget(glb_file, tmp_path):
    before = inspect_file(glb_file)
    assert before.status == "error"
    r = convert_file(glb_file, str(tmp_path / "c.glb"), Settings(target_triangles=100_000,
                     max_texture_size=1024), log=lambda m: None)
    assert r.status == "ok", r.error
    assert r.after["triangles"] <= 100_000
    assert r.after["draw_calls"] == 2
    assert r.after["max_texture_px"] <= 1024
    assert {i["format"] for i in r.after["images"]} <= {"PNG", "JPEG"}
    # the 300 small boxes must survive the decimation
    assert r.after["size_m"][1] > 1.1


def test_broken_input(tmp_path):
    bad = tmp_path / "bad.step"
    bad.write_text("not a step file")
    r = convert_file(str(bad), str(tmp_path / "bad.glb"), log=lambda m: None)
    assert r.status == "error" and r.error
    assert not (tmp_path / "bad.glb").exists()


def test_dxf_2d_extrude_and_sweep(tmp_path):
    p = str(tmp_path / "plan.dxf")
    subprocess.run([sys.executable, os.path.join(HERE, "make_test_dxf.py"), p], check=True, capture_output=True)
    r = convert_file(p, str(tmp_path / "plan.glb"), Settings(), log=lambda m: None)
    assert r.status == "warning", r.error                          # always warns: 2D drawing is interpreted
    assert any("2D geometry" in c.message for c in r.checks)
    st = inspect_gltf(r.output_path)
    assert st.draw_calls == 3                                      # grey solids, red solids+..., blue tubes
    w, h, d = st.size_m
    assert abs(w - 0.7) < 0.02 and h < 0.1                         # mm -> m, drawing plane = floor
    assert abs(st.bounds_min[1]) < 1e-6
    r2 = convert_file(p, str(tmp_path / "plan2.glb"), Settings(dxf_extrude_m=0.2), log=lambda m: None)
    assert abs(inspect_gltf(r2.output_path).size_m[1] - 0.2) < 0.01  # explicit extrusion height


def test_dxf_without_geometry_fails(tmp_path):
    import ezdxf
    doc = ezdxf.new(); doc.modelspace().add_text("only text"); p = str(tmp_path / "t.dxf"); doc.saveas(p)
    r = convert_file(p, str(tmp_path / "t.glb"), Settings(), log=lambda m: None)
    assert r.status == "error" and "no usable geometry" in r.error


def test_dxf_self_intersecting_and_many_shapes(tmp_path):
    """Real-world DXFs: bow-tie (self-intersecting) outlines must not crash; thousands of shapes must stay fast."""
    import time
    import ezdxf
    doc = ezdxf.new(); doc.header["$INSUNITS"] = 6; msp = doc.modelspace()
    msp.add_lwpolyline([(0, 0), (2, 2), (2, 0), (0, 2)], close=True)          # bow-tie -> two triangles
    msp.add_lwpolyline([(5, 0), (9, 0), (9, 4), (5, 4)], close=True)          # plate ...
    msp.add_lwpolyline([(6, 1), (8, 1), (8, 3), (6, 3)], close=True)          # ... with a hole
    for i in range(3000):                                                     # many small squares
        x, y = 12 + (i % 60) * 0.5, (i // 60) * 0.5
        msp.add_lwpolyline([(x, y), (x + .3, y), (x + .3, y + .3), (x, y + .3)], close=True)
    p = str(tmp_path / "bad.dxf"); doc.saveas(p)
    t0 = time.time()
    r = convert_file(p, str(tmp_path / "bad.glb"), Settings(), log=lambda m: None)
    assert r.status == "warning", r.error
    assert time.time() - t0 < 60


def test_dxf_single_open_line_and_pieces(tmp_path):
    """Regression: shapely's linemerge rejects a single LineString (a drawing with one open line)."""
    import ezdxf
    doc = ezdxf.new(); doc.header["$INSUNITS"] = 6
    doc.modelspace().add_line((0, 0), (1, 0.01))
    p = str(tmp_path / "one.dxf"); doc.saveas(p)
    r = convert_file(p, str(tmp_path / "one.glb"), Settings(), log=lambda m: None)
    assert r.status == "warning", r.error
    doc = ezdxf.new(); doc.header["$INSUNITS"] = 6; m = doc.modelspace()
    m.add_line((0, 0), (1, 0)); m.add_line((1, 0), (1, 1)); m.add_line((5, 5), (6, 5))   # chain + loose line
    p = str(tmp_path / "two.dxf"); doc.saveas(p)
    r = convert_file(p, str(tmp_path / "two.glb"), Settings(), log=lambda m: None)
    assert r.status == "warning", r.error


def test_dxf_3d_surfaces(tmp_path):
    """3DFACE, MESH, POLYFACE and POLYMESH are read as surfaces; no 2D warning for a pure 3D file."""
    p = str(tmp_path / "surf.dxf")
    subprocess.run([sys.executable, os.path.join(HERE, "make_test_dxf3d.py"), p], check=True, capture_output=True)
    r = convert_file(p, str(tmp_path / "surf.glb"), Settings(), log=lambda m: None)
    assert r.status == "ok", (r.error, [c.message for c in r.checks])
    assert not any("2D geometry" in c.message for c in r.checks)
    st = inspect_gltf(r.output_path)
    assert st.draw_calls == 4                      # grey faces, red mesh, green polyface, blue polymesh
    # quad 2 + triangle 1 + cube 12 + pyramid 6 + 7x7 grid 98 triangles
    assert st.triangles == 2 + 1 + 12 + 6 + 98
    w, h, d = st.size_m
    assert abs(w - 10.5) < 0.05 and abs(d - 3.5) < 0.05 and abs(st.bounds_min[1]) < 1e-6   # Z-up -> Y-up, pivot bottom
