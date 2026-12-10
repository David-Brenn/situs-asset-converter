"""Generate a small 2D DXF (mm): a plate from 4 separate LINEs with a round hole, a coloured closed
polyline, and open arc / spline / polyline curves.  Usage: python make_test_dxf.py out.dxf"""
import sys
import ezdxf


def make(path):
    doc = ezdxf.new("R2010", setup=True)
    doc.header["$INSUNITS"] = 4          # millimetres
    msp = doc.modelspace()
    # plate: 4 separate lines (must be joined into one closed outline) + round hole
    for a, b in [((0, 0), (400, 0)), ((400, 0), (400, 300)), ((400, 300), (0, 300)), ((0, 300), (0, 0))]:
        msp.add_line(a, b)
    msp.add_circle((200, 150), 50)                                    # hole (inside the plate)
    # coloured closed polyline (red) next to it
    msp.add_lwpolyline([(500, 0), (700, 0), (700, 200), (600, 260), (500, 200)], close=True,
                       dxfattribs={"color": 1})
    # open curves (blue): arc, spline, polyline
    msp.add_arc((200, 450), 150, 0, 180, dxfattribs={"color": 5})
    msp.add_spline([(450, 400), (520, 520), (600, 380), (700, 500)], dxfattribs={"color": 5})
    msp.add_lwpolyline([(0, 600), (150, 650), (300, 600)], dxfattribs={"color": 5})
    doc.saveas(path)


if __name__ == "__main__":
    make(sys.argv[1])
