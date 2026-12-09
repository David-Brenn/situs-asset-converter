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
