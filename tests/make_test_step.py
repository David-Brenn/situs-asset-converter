"""Generate test STEP files (colored assembly, mm units, Z-up) using OCP/XCAF."""
import sys
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder, BRepPrimAPI_MakeSphere, BRepPrimAPI_MakeTorus
from OCP.TDocStd import TDocStd_Document
from OCP.TCollection import TCollection_ExtendedString
from OCP.XCAFDoc import XCAFDoc_DocumentTool, XCAFDoc_ColorType
from OCP.XCAFApp import XCAFApp_Application
from OCP.Quantity import Quantity_Color, Quantity_TOC_RGB
from OCP.STEPCAFControl import STEPCAFControl_Writer
from OCP.STEPControl import STEPControl_AsIs
from OCP.TDataStd import TDataStd_Name
from OCP.TopLoc import TopLoc_Location
from OCP.gp import gp_Trsf, gp_Vec, gp_Pnt, gp_Ax2, gp_Dir
from OCP.IFSelect import IFSelect_RetDone
from OCP.Interface import Interface_Static


def new_doc():
    app = XCAFApp_Application.GetApplication_s()
    doc = TDocStd_Document(TCollection_ExtendedString("MDTV-XCAF"))
    app.InitDocument(doc)
    return doc


def color(r, g, b):
    return Quantity_Color(r, g, b, Quantity_TOC_RGB)


def loc(x, y, z):
    t = gp_Trsf(); t.SetTranslation(gp_Vec(x, y, z)); return TopLoc_Location(t)


def name(label, s):
    TDataStd_Name.Set_s(label, TCollection_ExtendedString(s))


def build(path, n_bolts=60, fine=False):
    doc = new_doc()
    st = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
    ct = XCAFDoc_DocumentTool.ColorTool_s(doc.Main())
    asm = st.NewShape(); name(asm, "TestAssembly")

    plate = st.AddShape(BRepPrimAPI_MakeBox(400.0, 300.0, 20.0).Shape(), False)
    name(plate, "BasePlate"); ct.SetColor(plate, color(0.6, 0.6, 0.62), XCAFDoc_ColorType.XCAFDoc_ColorSurf)
    st.AddComponent(asm, plate, loc(0, 0, 0))

    # Same plate again exactly on top of itself -> coplanar overlap (z-fighting)
    dup = st.AddShape(BRepPrimAPI_MakeBox(400.0, 300.0, 20.0).Shape(), False)
    name(dup, "BasePlate_Duplicate"); ct.SetColor(dup, color(0.6, 0.6, 0.62), XCAFDoc_ColorType.XCAFDoc_ColorSurf)
    st.AddComponent(asm, dup, loc(0, 0, 0))

    bolt_shape = BRepPrimAPI_MakeCylinder(5.0, 30.0).Shape()
    bolt = st.AddShape(bolt_shape, False); name(bolt, "Bolt_M10")
    ct.SetColor(bolt, color(0.8, 0.1, 0.1), XCAFDoc_ColorType.XCAFDoc_ColorSurf)
    cols = 10
    for i in range(n_bolts):
        st.AddComponent(asm, bolt, loc(20 + (i % cols) * 36, 20 + (i // cols) * 40, 20))

    tower = st.AddShape(BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(200, 150, 20), gp_Dir(0, 0, 1)), 60.0, 250.0).Shape(), False)
    name(tower, "Tower"); ct.SetColor(tower, color(0.1, 0.3, 0.85), XCAFDoc_ColorType.XCAFDoc_ColorSurf)
    st.AddComponent(asm, tower, loc(0, 0, 0))

    ball = st.AddShape(BRepPrimAPI_MakeSphere(gp_Pnt(200, 150, 330), 80.0).Shape(), False)
    name(ball, "Dome"); ct.SetColor(ball, color(0.95, 0.75, 0.1), XCAFDoc_ColorType.XCAFDoc_ColorSurf)
    st.AddComponent(asm, ball, loc(0, 0, 0))

    ring = st.AddShape(BRepPrimAPI_MakeTorus(gp_Ax2(gp_Pnt(200, 150, 150), gp_Dir(0, 0, 1)), 90.0, 12.0).Shape(), False)
    name(ring, "Ring")  # no color -> default
    st.AddComponent(asm, ring, loc(0, 0, 0))

    st.UpdateAssemblies()
    Interface_Static.SetCVal_s("write.step.unit", "MM")
    w = STEPCAFControl_Writer(); w.SetColorMode(True); w.SetNameMode(True)
    w.Transfer(doc, STEPControl_AsIs)
    assert w.Write(path) == IFSelect_RetDone
    print("wrote", path)


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else "test_assembly.step"
    build(out, n_bolts=int(sys.argv[2]) if len(sys.argv) > 2 else 60)
