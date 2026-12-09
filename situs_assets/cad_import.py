"""CAD import: STEP / IGES / BREP -> tessellated GLB (meters, Y-up) via Open CASCADE.

Open CASCADE's XCAF document keeps the assembly tree, part names and colours.
We tessellate with BRepMesh and let OCC's own glTF writer (RWGltf_CafWriter)
write an intermediate GLB, converting units and up-axis on the way.  The
result is then loaded as a trimesh scene and goes through the same
optimisation pipeline as any other GLB.
"""
from __future__ import annotations

import contextlib
import math
import os
import sys
import tempfile
from dataclasses import dataclass

CAD_EXTENSIONS = {".step", ".stp", ".iges", ".igs", ".brep", ".brp"}

# Tessellation presets: linear deflection as a fraction of the model's
# bounding-box diagonal, angular deflection in degrees.
TESSELLATION_PRESETS = {
    "coarse": (0.0020, 30.0),
    "medium": (0.0008, 20.0),
    "fine":   (0.0003, 12.0),
}


class CadImportError(RuntimeError):
    pass


@dataclass
class CadImportInfo:
    source_unit_m: float          # 1 source unit in metres (e.g. 0.001 for mm)
    source_unit_name: str
    root_count: int
    linear_deflection_m: float
    angular_deflection_deg: float
    diagonal_m: float


@contextlib.contextmanager
def _quiet_fd(enabled: bool = True):
    """Silence Open CASCADE's console chatter (it writes straight to fd 1/2)."""
    if not enabled:
        yield
        return
    try:
        sys.stdout.flush(); sys.stderr.flush()
        saved = os.dup(1), os.dup(2)
        devnull = os.open(os.devnull, os.O_WRONLY)
    except OSError:
        yield
        return
    try:
        os.dup2(devnull, 1); os.dup2(devnull, 2)
        yield
    finally:
        os.dup2(saved[0], 1); os.dup2(saved[1], 2)
        os.close(saved[0]); os.close(saved[1]); os.close(devnull)


def _unit_name(scale_m: float) -> str:
    names = {1e-3: "mm", 1e-2: "cm", 1.0: "m", 0.0254: "inch", 0.3048: "ft", 1e-6: "µm"}
    for k, v in names.items():
        if math.isclose(scale_m, k, rel_tol=1e-6):
            return v
    return f"{scale_m:g} m"


def _new_doc():
    from OCP.TDocStd import TDocStd_Document
    from OCP.TCollection import TCollection_ExtendedString
    from OCP.XCAFApp import XCAFApp_Application
    app = XCAFApp_Application.GetApplication_s()
    doc = TDocStd_Document(TCollection_ExtendedString("MDTV-XCAF"))
    app.InitDocument(doc)
    return doc


def _read_into_doc(path: str, doc) -> None:
    ext = os.path.splitext(path)[1].lower()
    from OCP.IFSelect import IFSelect_RetDone
    if ext in (".step", ".stp"):
        from OCP.STEPCAFControl import STEPCAFControl_Reader
        r = STEPCAFControl_Reader()
        r.SetColorMode(True); r.SetNameMode(True); r.SetLayerMode(False)
        r.SetMatMode(True)
        if r.ReadFile(path) != IFSelect_RetDone:
            raise CadImportError("Could not parse the STEP file (is it a valid STEP AP203/AP214/AP242 file?)")
        if not r.Transfer(doc):
            raise CadImportError("STEP file was read but no geometry could be transferred")
    elif ext in (".iges", ".igs"):
        from OCP.IGESCAFControl import IGESCAFControl_Reader
        r = IGESCAFControl_Reader()
        r.SetColorMode(True); r.SetNameMode(True); r.SetLayerMode(False)
        if r.ReadFile(path) != IFSelect_RetDone:
            raise CadImportError("Could not parse the IGES file")
        if not r.Transfer(doc):
            raise CadImportError("IGES file was read but no geometry could be transferred")
    elif ext in (".brep", ".brp"):
        from OCP.BRep import BRep_Builder
        from OCP.BRepTools import BRepTools
        from OCP.TopoDS import TopoDS_Shape
        from OCP.XCAFDoc import XCAFDoc_DocumentTool
        shape = TopoDS_Shape()
        if not BRepTools.Read_s(shape, path, BRep_Builder()):
            raise CadImportError("Could not read the BREP file")
        XCAFDoc_DocumentTool.ShapeTool_s(doc.Main()).AddShape(shape)
    else:
        raise CadImportError(f"Unsupported CAD format: {ext}")


def _doc_unit_m(doc, path: str) -> float:
    from OCP.XCAFDoc import XCAFDoc_DocumentTool
    try:
        res = XCAFDoc_DocumentTool.GetLengthUnit_s(doc)
        if isinstance(res, tuple) and res[0] and res[1] > 0:
            return float(res[1])
        if isinstance(res, float) and res > 0:
            return res
    except Exception:
        pass
    # OCC's STEP/IGES readers convert to millimetres by default; BREP has no unit.
    return 1e-3


def _free_shapes(doc):
    from OCP.collections import Sequence_TDF_Label as TDF_LabelSequence
    from OCP.XCAFDoc import XCAFDoc_DocumentTool
    st = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
    labels = TDF_LabelSequence()
    st.GetFreeShapes(labels)
    return st, [labels.Value(i) for i in range(1, labels.Length() + 1)]


def _compound_of_roots(st, labels):
    from OCP.BRep import BRep_Builder
    from OCP.TopoDS import TopoDS_Compound
    from OCP.XCAFDoc import XCAFDoc_ShapeTool
    b = BRep_Builder(); comp = TopoDS_Compound(); b.MakeCompound(comp)
    for lab in labels:
        b.Add(comp, XCAFDoc_ShapeTool.GetShape_s(lab))
    return comp


def import_cad_to_glb(path: str, out_glb: str | None = None, *, quality: str = "medium",
                      up_axis: str = "z", unit_override_m: float | None = None,
                      log=print, quiet: bool = True) -> tuple[str, CadImportInfo]:
    """Tessellate a CAD file and write a raw (unoptimised) GLB in metres, Y-up."""
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.Message import Message_ProgressRange
    from OCP.RWGltf import RWGltf_CafWriter
    from OCP.RWMesh import (RWMesh_CoordinateSystem_Zup, RWMesh_CoordinateSystem_Yup,
                            RWMesh_CoordinateSystem_glTF)
    from OCP.TCollection import TCollection_AsciiString
    from OCP.collections import IndexedDataMap_TCollection_AsciiString_TCollection_AsciiString as _InfoMap

    if not os.path.isfile(path):
        raise CadImportError(f"File not found: {path}")
    if quality not in TESSELLATION_PRESETS:
        raise CadImportError(f"Unknown tessellation quality '{quality}'")

    doc = _new_doc()
    log(f"Reading {os.path.basename(path)} …")
    with _quiet_fd(quiet):
        _read_into_doc(path, doc)
    st, roots = _free_shapes(doc)
    if not roots:
        raise CadImportError("The file contains no shapes")

    unit_m = unit_override_m or _doc_unit_m(doc, path)
    comp = _compound_of_roots(st, roots)
    box = Bnd_Box()
    BRepBndLib.Add_s(comp, box, True)
    if box.IsVoid():
        raise CadImportError("The file contains no solid/surface geometry")
    pmin, pmax = box.CornerMin(), box.CornerMax()
    xmin, ymin, zmin = pmin.X(), pmin.Y(), pmin.Z()
    xmax, ymax, zmax = pmax.X(), pmax.Y(), pmax.Z()
    diag = math.dist((xmin, ymin, zmin), (xmax, ymax, zmax))
    if diag <= 0:
        raise CadImportError("Geometry has zero size")

    lin_frac, ang_deg = TESSELLATION_PRESETS[quality]
    lin = diag * lin_frac
    log(f"Source unit: {_unit_name(unit_m)} · size {diag * unit_m:.3f} m diagonal · "
        f"tessellating ({quality}) …")
    with _quiet_fd(quiet):
        mesher = BRepMesh_IncrementalMesh(comp, lin, False, math.radians(ang_deg), True)
        mesher.Perform()
    if not mesher.IsDone():
        raise CadImportError("Tessellation failed")

    if out_glb is None:
        fd, out_glb = tempfile.mkstemp(suffix=".glb", prefix="situs_cad_")
        os.close(fd)

    writer = RWGltf_CafWriter(TCollection_AsciiString(out_glb), True)
    conv = writer.ChangeCoordinateSystemConverter()
    conv.SetInputLengthUnit(unit_m)
    conv.SetInputCoordinateSystem(RWMesh_CoordinateSystem_Zup if up_axis.lower() == "z"
                                  else RWMesh_CoordinateSystem_Yup)
    conv.SetOutputLengthUnit(1.0)
    conv.SetOutputCoordinateSystem(RWMesh_CoordinateSystem_glTF)
    writer.SetMergeFaces(True)
    writer.SetParallel(True)
    info = _InfoMap()
    with _quiet_fd(quiet):
        ok = writer.Perform(doc, info, Message_ProgressRange())
    if not ok or not os.path.isfile(out_glb) or os.path.getsize(out_glb) == 0:
        raise CadImportError("Writing the tessellated mesh failed")

    return out_glb, CadImportInfo(
        source_unit_m=unit_m, source_unit_name=_unit_name(unit_m), root_count=len(roots),
        linear_deflection_m=lin * unit_m, angular_deflection_deg=ang_deg, diagonal_m=diag * unit_m)
