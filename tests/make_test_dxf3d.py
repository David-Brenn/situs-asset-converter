"""Generate a 3D DXF (metres, Z-up) with the surface entities the importer reads:
3DFACE (quad + triangle), MESH (cube, red), POLYFACE (pyramid, green), POLYMESH (wavy grid, blue).
Usage: python make_test_dxf3d.py out.dxf"""
import math
import sys
import ezdxf


def make(path):
    doc = ezdxf.new("R2010", setup=True)
    doc.header["$INSUNITS"] = 6
    msp = doc.modelspace()
    # 3DFACE: a floor quad and a triangle (4th vertex repeated)
    msp.add_3dface([(0, 0, 0), (4, 0, 0), (4, 3, 0), (0, 3, 0)])
    msp.add_3dface([(5, 0, 0), (6, 0, 0), (5.5, 1, 0), (5.5, 1, 0)])
    # MESH: unit cube with quad faces (red), at x = 0.5 .. 1.5
    cube = msp.add_mesh(dxfattribs={"color": 1})
    with cube.edit_data() as m:
        m.vertices = [(x + .5, y + .5, z) for z in (0, 1) for y in (0, 1) for x in (0, 1)]
        m.faces = [[0, 1, 3, 2], [4, 6, 7, 5], [0, 2, 6, 4], [1, 5, 7, 3], [0, 4, 5, 1], [2, 3, 7, 6]]
    # POLYFACE: pyramid (green)
    pf = msp.add_polyface(dxfattribs={"color": 3})
    a, b, c, d, top = (2.5, .5, 0), (3.5, .5, 0), (3.5, 1.5, 0), (2.5, 1.5, 0), (3, 1, 1.2)
    pf.append_faces([[a, b, c, d], [a, b, top], [b, c, top], [c, d, top], [d, a, top]])
    # POLYMESH: wavy 8 x 8 grid (blue)
    pm = msp.add_polymesh((8, 8), dxfattribs={"color": 5})
    for i in range(8):
        for j in range(8):
            pm.set_mesh_vertex((i, j), (7 + i * .5, j * .5, .3 * math.sin(i) * math.cos(j)))
    doc.saveas(path)


if __name__ == "__main__":
    make(sys.argv[1])
