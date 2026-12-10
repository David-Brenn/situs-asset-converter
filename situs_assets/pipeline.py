"""End-to-end conversion of one file into a Situs-ready GLB."""
from __future__ import annotations

import os
import time
import traceback

from .cad_import import CAD_EXTENSIONS, CadImportError, import_cad_to_glb
from .gltf_inspect import GltfParseError, inspect_gltf
from .model import MESH_EXTENSIONS, LoadError, load_mesh_scene
from .dxf_import import DXF_EXTENSIONS, load_dxf
from .report import FAIL, OK, WARN, Check, Report, check_stats, overall
from .settings import UNIT_SCALE, Settings
from . import optimize as opt

SUPPORTED_EXTENSIONS = CAD_EXTENSIONS | MESH_EXTENSIONS | DXF_EXTENSIONS


def default_output_path(inp: str, out_dir: str | None) -> str:
    base = os.path.splitext(os.path.basename(inp))[0]
    d = out_dir or os.path.dirname(os.path.abspath(inp))
    out = os.path.join(d, base + ".glb")
    if os.path.abspath(out) == os.path.abspath(inp):
        out = os.path.join(d, base + "_situs.glb")
    return out


def inspect_file(path: str, settings: Settings | None = None) -> Report:
    settings = settings or Settings()
    rep = Report(input_path=path)
    try:
        st = inspect_gltf(path)
    except (GltfParseError, OSError, ValueError) as e:
        rep.status, rep.error = FAIL, str(e)
        return rep
    rep.after = st.to_dict()
    rep.checks = check_stats(st, settings.limits)
    rep.status = overall(rep.checks)
    return rep


def _mesh_unit_scale(path, settings, model, log):
    ext = os.path.splitext(path)[1].lower()
    if settings.mesh_unit != "auto":
        return UNIT_SCALE[settings.mesh_unit]
    if ext in (".glb", ".gltf"):
        return 1.0
    lo, hi = model.bounds()
    longest = float((hi - lo).max())
    if longest > settings.limits.max_size_m:
        model.notes.append(f"Model is {longest:.0f} units long – assumed millimetres (set unit to override)")
        return 0.001
    return 1.0


def convert_file(inp: str, out: str | None = None, settings: Settings | None = None,
                 log=print) -> Report:
    settings = settings or Settings()
    t0 = time.time()
    out = out or default_output_path(inp, None)
    rep = Report(input_path=inp, output_path=out)
    tmp_raw = None
    try:
        ext = os.path.splitext(inp)[1].lower()
        if ext not in SUPPORTED_EXTENSIONS:
            raise LoadError(f"Unsupported file type '{ext}'. Supported: "
                            + ", ".join(sorted(SUPPORTED_EXTENSIONS)))
        if not os.path.isfile(inp):
            raise LoadError("File not found")

        # ---- 1. load
        if ext in CAD_EXTENSIONS:
            tmp_raw, info = import_cad_to_glb(inp, None, quality=settings.tessellation,
                                              up_axis=settings.cad_up_axis, log=log)
            rep.before = inspect_gltf(tmp_raw).to_dict()
            log(f"Tessellated: {rep.before['triangles']:,} triangles in {rep.before['draw_calls']} meshes")
            model = load_mesh_scene(tmp_raw, settings, cad=True,
                                    name=os.path.splitext(os.path.basename(inp))[0])
            model.notes.insert(0, f"CAD units: {info.source_unit_name} → m; "
                                  f"{'Z' if settings.cad_up_axis == 'z' else 'Y'}-up → Y-up")
        elif ext in DXF_EXTENSIONS:
            log(f"Reading {os.path.basename(inp)} (3D faces as they are; 2D shapes extruded / swept) …")
            model = load_dxf(inp, settings)
            rep.before = {"triangles": model.tri_count, "draw_calls": len(model.parts),
                          "materials": len({id(p.material) for p in model.parts})}
        else:
            if ext in (".glb", ".gltf"):
                st = inspect_gltf(inp)
                rep.before = st.to_dict()
                hard = [e for e in st.extensions_required
                        if e in ("KHR_draco_mesh_compression", "EXT_meshopt_compression", "KHR_texture_basisu")]
                if hard:
                    raise LoadError(
                        f"The GLB is compressed with {', '.join(hard)}, which this tool cannot decode. "
                        "Decompress it first, e.g.: npx @gltf-transform/cli copy in.glb out.glb")
            log(f"Reading {os.path.basename(inp)} …")
            up = settings.mesh_up_axis
            if up == "auto":
                up = "z" if ext in (".stl", ".ply", ".3mf") else "y"
            model = load_mesh_scene(inp, settings, cad=False, z_up=(up == "z"))
            scale = _mesh_unit_scale(inp, settings, model, log)
            if scale != 1.0:
                for p in model.parts:
                    p.positions = p.positions * scale
            if up == "z":
                model.notes.append("Z-up → Y-up")
            if rep.before is None:
                rep.before = {"triangles": model.tri_count, "draw_calls": len(model.parts),
                              "materials": len({id(p.material) for p in model.parts})}
        notes = model.notes

        # ---- 2. materials / colours
        opt.apply_colors(model, settings.color_mode, settings)
        opt.fix_cad_sidedness(model)

        # ---- 3. clean-up
        n = opt.remove_degenerate(model)
        if n:
            notes.append(f"Removed {n:,} degenerate triangle(s)")
        if settings.remove_duplicates:
            log("Removing overlapping duplicate surfaces …")
            n = opt.remove_duplicate_triangles(model)
            if n:
                notes.append(f"Removed {n:,} duplicated triangle(s) (doubled parts/faces → z-fighting)")
        if not model.parts:
            raise LoadError("Nothing left after clean-up (all triangles degenerate?)")

        # ---- 4. merge by material
        n_parts = len(model.parts)
        parts = opt.group_by_material(model, settings.merge_by_material)
        if settings.merge_by_material and len(parts) < n_parts:
            notes.append(f"Merged {n_parts:,} parts into {len(parts)} mesh(es), one per material")
        parts = [opt.dedupe_vertices(p) for p in parts]

        # ---- 5. decimate
        total = sum(p.tri_count for p in parts)
        if total > settings.target_triangles:
            log(f"Simplifying {total:,} → {settings.target_triangles:,} triangles …")
            parts, new_total, err, fallback = opt.decimate_to_budget(parts, settings.target_triangles,
                                                                     settings.crease_angle_deg, log)
            notes.append(f"Simplified {total:,} → {new_total:,} triangles "
                         f"(max. deviation ≈ {err * 1000:.2f} mm)"
                         + (" – fallback mode, check the look" if fallback else ""))
        parts = [opt.optimize_vertex_order(p) for p in parts if p.tri_count]

        # ---- 6. placement
        size, scale = opt.place(parts, settings.pivot_bottom_center, settings.fit_size_m)
        if settings.fit_size_m:
            notes.append(f"Scaled ×{scale:.4g} so the longest side is {settings.fit_size_m} m")
        if settings.pivot_bottom_center:
            notes.append("Pivot moved to bottom centre")

        # ---- 7. textures
        encoded, resized = opt.encode_textures(parts, settings.max_texture_size, settings.jpeg_quality)
        if resized:
            notes.append(f"Downscaled {resized} texture(s) to ≤ {settings.max_texture_size} px")

        # ---- 8. write (atomically – the Situs host watches the folder)
        from .glb_writer import write_glb
        os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
        tmp_out = os.path.join(os.path.dirname(os.path.abspath(out)),
                               "." + os.path.basename(out) + ".part")
        log("Writing GLB …")
        write_glb(tmp_out, parts, model.name, encoded)
        os.replace(tmp_out, out)

        # ---- 9. verify the result
        st = inspect_gltf(out)
        rep.after = st.to_dict()
        rep.checks = [Check(WARN, w) for w in model.warnings] + check_stats(st, settings.limits)
        rep.notes = notes
        rep.status = overall(rep.checks)
        if settings.write_report:
            with open(os.path.splitext(out)[0] + ".report.json", "w", encoding="utf-8") as f:
                f.write(rep.to_json())
    except (LoadError, CadImportError, GltfParseError) as e:
        rep.status, rep.error = FAIL, str(e)
    except MemoryError:
        rep.status, rep.error = FAIL, "Out of memory – try a coarser tessellation or split the model"
    except Exception as e:  # unexpected – keep details for bug reports
        rep.status = FAIL
        rep.error = f"Unexpected error: {e.__class__.__name__}: {e}"
        rep.notes.append(traceback.format_exc(limit=6))
    finally:
        if tmp_raw and os.path.exists(tmp_raw):
            try:
                os.remove(tmp_raw)
            except OSError:
                pass
    rep.seconds = time.time() - t0
    return rep
