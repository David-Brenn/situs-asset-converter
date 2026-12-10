"""Command line interface: convert, inspect, watch."""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

from . import __version__
from .pipeline import SUPPORTED_EXTENSIONS, convert_file, default_output_path, inspect_file
from .report import FAIL, OK, WARN
from .settings import PRESETS, Settings

_PRESET_KEYS = {"standard": "Standard", "light": "Light", "hero": "Hero", "tiny": "Tiny"}
_COL = {OK: "\033[32m", WARN: "\033[33m", FAIL: "\033[31m"}
_LABEL = {OK: "OK", WARN: "OK (warnings)", FAIL: "FAILED"}


def _color(s, level, enabled):
    return f"{_COL[level]}{s}\033[0m" if enabled else s


def _add_settings_args(p: argparse.ArgumentParser):
    g = p.add_argument_group("optimisation")
    g.add_argument("--preset", choices=sorted(_PRESET_KEYS), help="standard (250k), light (80k), hero (500k), tiny (20k)")
    g.add_argument("--target-tris", type=int, help="triangle budget (default 250000)")
    g.add_argument("--max-texture", type=int, choices=[256, 512, 1024, 2048, 4096], help="max texture size in px (default 2048)")
    g.add_argument("--no-merge", action="store_true", help="keep parts as separate meshes (more draw calls)")
    g.add_argument("--keep-duplicates", action="store_true", help="don't remove doubled triangles/parts")
    g.add_argument("--no-pivot", action="store_true", help="don't move the pivot to the bottom centre")
    g.add_argument("--fit-size", type=float, metavar="M", help="scale so the longest side is M metres")
    g.add_argument("--colors", choices=["keep", "auto", "mono"], help="CAD colours: keep (palette if none), auto palette per part, mono grey")
    g.add_argument("--crease", type=float, metavar="DEG", help="hard-edge angle for rebuilt normals (default 40)")
    g.add_argument("--report", action="store_true", help="write <name>.report.json next to each GLB")
    c = p.add_argument_group("input")
    c.add_argument("--quality", choices=["coarse", "medium", "fine"], help="CAD tessellation quality (default medium)")
    c.add_argument("--cad-up", choices=["z", "y"], help="CAD up axis (default z)")
    c.add_argument("--mesh-up", choices=["auto", "y", "z"], help="up axis of GLB/OBJ/STL inputs (default auto)")
    c.add_argument("--dxf-height", type=float, metavar="M", help="2D DXF: extrusion height of closed shapes in metres (default auto)")
    c.add_argument("--dxf-line-radius", type=float, metavar="M", help="2D DXF: tube radius of open lines in metres (default auto)")
    c.add_argument("--unit", choices=["auto", "m", "cm", "mm", "in", "ft"], help="unit of GLB/OBJ/STL inputs (default auto)")


def settings_from_args(a) -> Settings:
    s = Settings()
    if a.preset:
        name = next(k for k in PRESETS if k.startswith(_PRESET_KEYS[a.preset]))
        for k, v in PRESETS[name].items():
            setattr(s, k, v)
    if a.target_tris: s.target_triangles = a.target_tris
    if a.max_texture: s.max_texture_size = a.max_texture
    if a.no_merge: s.merge_by_material = False
    if a.keep_duplicates: s.remove_duplicates = False
    if a.no_pivot: s.pivot_bottom_center = False
    if a.fit_size: s.fit_size_m = a.fit_size
    if a.colors: s.color_mode = a.colors
    if a.crease: s.crease_angle_deg = a.crease
    if a.report: s.write_report = True
    if a.quality: s.tessellation = a.quality
    if a.cad_up: s.cad_up_axis = a.cad_up
    if a.mesh_up: s.mesh_up_axis = a.mesh_up
    if a.unit: s.mesh_unit = a.unit
    if a.dxf_height: s.dxf_extrude_m = a.dxf_height
    if a.dxf_line_radius: s.dxf_line_radius_m = a.dxf_line_radius
    return s


def _print_report(rep, color, as_json, verbose=True):
    if as_json:
        print(json.dumps(rep.to_dict()), flush=True)
        return
    name = os.path.basename(rep.input_path)
    print(_color(f"[{_LABEL[rep.status]}] {name}", rep.status, color)
          + (f"  →  {rep.output_path}" if rep.output_path and rep.status != FAIL else "")
          + (f"  ({rep.seconds:.1f} s)" if rep.seconds else ""))
    if verbose:
        for line in rep.summary_lines():
            print("    " + line)
    sys.stdout.flush()


def _expand(paths):
    out = []
    for p in paths:
        if os.path.isdir(p):
            for f in sorted(os.listdir(p)):
                if os.path.splitext(f)[1].lower() in SUPPORTED_EXTENSIONS:
                    out.append(os.path.join(p, f))
        else:
            out.append(p)
    return out


def cmd_convert(a):
    s = settings_from_args(a)
    color = sys.stdout.isatty() and not a.json
    files = _expand(a.files)
    if not files:
        print("No input files.", file=sys.stderr)
        return 2
    worst = OK
    for f in files:
        out = a.output if (a.output and a.output.lower().endswith(".glb") and len(files) == 1) \
            else default_output_path(f, a.output)
        log = (lambda m: None) if (a.quiet or a.json) else (lambda m: print("  " + m, flush=True))
        if a.isolated:
            from .worker import run_isolated
            rep = run_isolated(f, out, s, log=log)
        else:
            rep = convert_file(f, out, s, log=log)
        _print_report(rep, color, a.json, verbose=not a.quiet)
        if rep.status == FAIL or (rep.status == WARN and worst == OK):
            worst = rep.status
    return 1 if worst == FAIL else 0


def cmd_inspect(a):
    color = sys.stdout.isatty() and not a.json
    worst = OK
    for f in _expand(a.files):
        rep = inspect_file(f)
        if rep.after and not a.json:
            st = rep.after
            print(f"{os.path.basename(f)}: {st['triangles']:,} tris · {st['draw_calls']} draw calls · "
                  f"{st['materials']} materials · {len(st['images'])} textures · {st['file_size_mb']:.1f} MB")
        _print_report(rep, color, a.json)
        if rep.status == FAIL or (rep.status == WARN and worst == OK):
            worst = rep.status
    return 1 if worst == FAIL else 0


def cmd_watch(a):
    s = settings_from_args(a)
    indir, outdir = os.path.abspath(a.input_dir), os.path.abspath(a.output)
    if indir == outdir:
        print("The output folder must differ from the watched folder.", file=sys.stderr)
        return 2
    os.makedirs(outdir, exist_ok=True)
    color = sys.stdout.isatty()
    from .worker import run_isolated
    seen: dict[str, tuple] = {}     # path -> (mtime, size) that was processed
    pending: dict[str, tuple] = {}  # path -> last observed (mtime, size)
    print(f"Watching {indir} → {outdir}  (Ctrl+C to stop)", flush=True)
    try:
        while True:
            for f in sorted(os.listdir(indir)):
                path = os.path.join(indir, f)
                if f.startswith(".") or os.path.splitext(f)[1].lower() not in SUPPORTED_EXTENSIONS \
                        or not os.path.isfile(path):
                    continue
                try:
                    sig = (os.path.getmtime(path), os.path.getsize(path))
                except OSError:
                    continue
                if seen.get(path) == sig:
                    continue
                out = default_output_path(path, outdir)
                if path not in seen and os.path.exists(out) and os.path.getmtime(out) >= sig[0]:
                    seen[path] = sig  # already converted earlier
                    continue
                if pending.get(path) != sig:     # wait until the file stops changing
                    pending[path] = sig
                    continue
                pending.pop(path, None)
                print(f"New/changed: {f}", flush=True)
                rep = run_isolated(path, out, s, log=(lambda m: None) if a.quiet else (lambda m: print("  " + m, flush=True)))
                _print_report(rep, color, False, verbose=not a.quiet)
                seen[path] = sig
            if a.once and not pending:
                return 0
            time.sleep(a.interval)
    except KeyboardInterrupt:
        return 0


def build_parser():
    p = argparse.ArgumentParser(prog="situs-assets",
                                description="Convert CAD/mesh files into GLBs that run well in Situs (VIVE Focus).")
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="cmd")

    c = sub.add_parser("convert", help="convert/optimise files (STEP, IGES, BREP, GLB, glTF, OBJ, STL, PLY)")
    c.add_argument("files", nargs="+", help="files or folders")
    c.add_argument("-o", "--output", help="output folder (or .glb path for a single file); default: next to input")
    c.add_argument("-q", "--quiet", action="store_true")
    c.add_argument("--json", action="store_true", help="print one JSON report per file")
    c.add_argument("--isolated", action="store_true", help="run each file in its own process")
    _add_settings_args(c)
    c.set_defaults(func=cmd_convert)

    i = sub.add_parser("inspect", help="check GLBs against the Situs limits without changing them")
    i.add_argument("files", nargs="+")
    i.add_argument("--json", action="store_true")
    i.set_defaults(func=cmd_inspect)

    w = sub.add_parser("watch", help="convert every new/changed file in a folder (e.g. into the host's asset folder)")
    w.add_argument("input_dir")
    w.add_argument("-o", "--output", required=True, help="output folder (e.g. the folder the Situs host serves)")
    w.add_argument("--interval", type=float, default=2.0, help="poll interval in seconds")
    w.add_argument("--once", action="store_true", help="process what is there and exit")
    w.add_argument("-q", "--quiet", action="store_true")
    _add_settings_args(w)
    w.set_defaults(func=cmd_watch)

    g = sub.add_parser("gui", help="open the desktop window (default without arguments)")
    g.set_defaults(func=lambda a: _gui())
    return p


def _gui():
    from .gui import main
    return main()


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if not argv:
        return _gui()
    a = build_parser().parse_args(argv)
    if not getattr(a, "func", None):
        build_parser().print_help()
        return 2
    return a.func(a)
