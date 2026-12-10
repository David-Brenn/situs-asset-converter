# Situs Asset Converter

**DISCLAIMER:** : This tool was written entirely with AI (Claude, Anthropic) using only a single prompt. No guaranty that this works properly for every model. Its just a small tool for the Situs Core Project and was Tested with some Step Models.

Turns CAD files (STEP, IGES, BREP), DXF drawings and existing 3D files (GLB, glTF, OBJ, STL, PLY) into GLBs that
load and run well in **Situs** on the VIVE Focus Vision / Focus 3. It comes as a desktop window (drag and drop) and as a
command-line tool for batch jobs and watch folders.

## Quick start

* **Windows:** double-click `run_windows.bat`.
* **macOS / Linux:** double-click or run `./run_mac_linux.command`.

On the first start a local Python environment is created (Python 3.10+ is needed, which takes a few minutes).
On **Windows** one package (`meshoptimizer`) has no ready-made wheel and is compiled during the first start, so the
*Microsoft C++ Build Tools* must be installed (`winget install Microsoft.VisualStudio.2022.BuildTools --override "--quiet --wait --add Microsoft.VisualStudio.Workload.VCTools --includeRecommended"`).
If Python is missing, `run_windows.bat` says so (`winget install Python.Python.3.12`).
After that the window opens straight away. Drop files in, choose an output folder (for example the folder the Situs host serves) and press **Convert**.
Every file shows **✓ Ready**, **⚠ Ready – see warnings** or **✗ Failed**. Click a row to see the headset check,
what was changed, and the error message if something went wrong.

## What it does

| Step | Why (Situs headset findings) |
|---|---|
| Tessellates CAD with Open CASCADE (coarse/medium/fine, relative to model size) | CAD has no triangles |
| Reads CAD colours, part names and the assembly structure; if the CAD file has no colours, gives each part a colour from a palette | CAD often has no textures |
| Converts the source unit to **metres** and **Z-up → Y-up** (from the file's own unit; STL/OBJ: auto-detect or set by hand) | Co-located objects must have real-world scale |
| Removes doubled triangles and doubled parts | Overlapping coplanar surfaces flicker (z-fighting) |
| **Merges parts by material**, giving one mesh per material | Draw calls are the CPU bottleneck |
| **Simplifies to a triangle budget** (default 250k). One shared geometric error is used for the whole model, so dense curved surfaces lose triangles first and simple shapes keep theirs. Hard edges are rebuilt from a crease angle. Textured meshes keep their UV seams | ≤ 500k per model, 0.5–1M per scene |
| Downscales textures (≤ 2048/1024/512 px) and re-encodes WebP and others as **JPG/PNG** | glTFast cannot load WebP; texture memory matters |
| Writes plain glTF 2.0 PBR (metallic-roughness): no Draco, meshopt, KTX2 or other extensions. Glass (transmission) becomes simple alpha blending | Extensions are ignored or break loading |
| Closed CAD solids become single-sided; open surface bodies stay double-sided | Less fill rate |
| Moves the pivot to the bottom centre (optional) and fits to a target size (optional) | Same thing Situs does on load |
| Writes atomically (`.name.glb.part` → `name.glb`) | The host's folder watcher never sees half-written files |
| **Checks the result**: triangles, draw calls, materials, texture formats/size/memory, extensions, plausible size | You can see right away if a file is headset-ready |

## DXF

* **3D surfaces** are read as they are: `3DFACE`, `MESH`, `POLYFACE` and `POLYMESH` (also inside blocks). Quads and
  polygons are triangulated, layer/entity colours are kept (one mesh per colour), Z-up becomes Y-up. Open surfaces are
  rendered double-sided. They go through the normal pipeline (clean-up, budget, headset check).
* **3D solids** (`3DSOLID` / `BODY`, ACIS data) cannot be read. Export STEP from your CAD program instead.
* **2D geometry** has no volume, so it is interpreted, and the tool always reports a warning when it does that:
  * closed shapes (closed polylines, circles, ellipses, and separate lines/arcs that join up into a ring) are filled and
    **extruded**; a shape inside another one becomes a hole (a circle in a plate gives a drilled hole);
  * open lines, arcs and splines are flattened to polylines and **swept into thin round tubes** (mitred corners).
  * Extrusion height and tube radius are automatic (1 % / 0.1 % of the drawing size) or set with `--dxf-height M` and
    `--dxf-line-radius M` (metres), or in the window under *DXF*. Dense lines and large drawings automatically get
    fewer tube sides to fit the triangle budget.
* The unit comes from the DXF header (`$INSUNITS`); without one, `--unit` is used, otherwise it is guessed like for meshes.
* Ignored: text, hatches, dimensions, images, points.

```bash
python -m situs_assets convert model3d.dxf
python -m situs_assets convert plan.dxf --dxf-height 2.5 --dxf-line-radius 0.01
```

## Command line

```bash
python -m situs_assets                                   # opens the window
python -m situs_assets convert part.step -o out/         # one file
python -m situs_assets convert cad_folder/ -o out/ --preset light
python -m situs_assets convert scan.glb --target-tris 150000 --max-texture 1024
python -m situs_assets inspect some_model.glb            # check only, no changes
python -m situs_assets watch inbox/ -o /path/to/situs/assets   # converts new/changed files
```

Useful options: `--preset standard|light|hero|tiny`, `--target-tris N`, `--max-texture 512|1024|2048`,
`--quality coarse|medium|fine` (CAD), `--cad-up z|y`, `--unit auto|m|cm|mm|in` and `--mesh-up auto|y|z` (mesh inputs),
`--colors keep|auto|mono`, `--no-merge` (keep parts separate), `--fit-size 1.5`, `--no-pivot`, `--report`
(writes `name.report.json`), `--json` (machine-readable output), `--isolated` (one process per file).

Exit code: `0` when everything converted (warnings are allowed), `1` when a file failed. For `inspect`, `1` means a
file breaks a hard limit.

**Watch mode** waits until a file stops changing, converts it in its own process (so a damaged file cannot stop the
watcher), and does it again when the file changes. The output folder must be different from the watched folder.

## Presets

| Preset | Triangle budget | Max texture |
|---|---|---|
| Standard (default) | 250,000 | 2048 px |
| Light | 80,000 | 1024 px |
| Hero (one main object in the scene) | 500,000 | 2048 px |
| Tiny prop | 20,000 | 512 px |

The limits used by the headset check are in `situs_assets/settings.py` (`SitusLimits`). If new performance tests give
different numbers, change them there.

## Limitations

* Only **exact** duplicate surfaces are removed. Two different solids that touch over a large coplanar area with
  different tessellations are not detected, so fix those in CAD.
* GLBs compressed with Draco, meshopt or KTX2 cannot be read. Decompress them first:
  `npx @gltf-transform/cli copy in.glb out.glb`. WebP textures are fine; they get converted.
* DXF `3DSOLID` / `BODY` objects (ACIS data) cannot be read; export STEP instead. 2D DXF content is interpreted (extruded / swept), see *DXF*.
* FBX is not supported (export GLB or OBJ from Blender).
* Merging by material removes the part hierarchy. Use `--no-merge` (or untick it in the window) when parts must stay
  separate objects, at the cost of more draw calls.
* Very large assemblies (millions of triangles after tessellation) need a lot of RAM. Use the *coarse* tessellation for those.

## Project layout

```
situs_assets/
  dxf_import.py    DXF → 3D faces/meshes as they are; 2D shapes extruded, lines swept (ezdxf, shapely)
  cad_import.py    STEP/IGES/BREP → tessellated GLB (Open CASCADE XCAF + RWGltf writer, unit/axis conversion)
  model.py         loads meshes into world-space parts with simple PBR materials (via trimesh)
  optimize.py      colours, clean-up, merge by material, budget decimation, normals, textures
  _meshopt.py      typed ctypes binding to the meshoptimizer C library
  glb_writer.py    minimal clean GLB writer (core glTF 2.0 only)
  gltf_inspect.py  JSON-level GLB statistics (also works on files Situs cannot load)
  report.py        headset checks + reports
  pipeline.py      the whole conversion for one file
  worker.py        runs a conversion in a separate process
  cli.py / gui.py  command line / desktop window
tests/             test-file generators, pytest suite, preview renderer, GUI smoke test
```

Run the tests with `python -m pytest tests`. To give colleagues a stand-alone app without Python, see `build_app.md`.
