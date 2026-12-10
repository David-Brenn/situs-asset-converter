"""DXF -> 3D parts.

3D surface entities (3DFACE, MESH, POLYFACE, POLYMESH) are read as they are (triangulated, per colour).
3DSOLID / BODY (ACIS) cannot be read.

2D geometry has no volume, so it is interpreted:
  * closed outlines (closed polylines, circles, ellipses, and lines/arcs that join up into a ring)
    are filled and extruded; outlines inside other outlines become holes;
  * open lines/arcs/splines are swept into thin round tubes (curves are flattened to polylines).
Layer / entity colours are kept. The result is a Model in metres, Y-up (drawing plane = floor).
"""
from __future__ import annotations

import math
import os

import numpy as np

from .model import LoadError, Material, Model, Part

DXF_EXTENSIONS = {".dxf"}

DXF_WARNING = "This DXF has 2D geometry: lines are interpreted (closed shapes are extruded, open lines become tubes)"
_SURFACE_TYPES = {"3DFACE", "MESH"}

# $INSUNITS code -> metres per unit
_INSUNITS = {1: 0.0254, 2: 0.3048, 4: 0.001, 5: 0.01, 6: 1.0, 3: 1609.344, 7: 1000.0,
             8: 2.54e-8, 9: 2.54e-5, 10: 0.9144, 13: 1e-6, 14: 0.1}
_SKIP_TYPES = {"TEXT", "MTEXT", "DIMENSION", "HATCH", "POINT", "INSERT_ATTRIB", "ATTDEF", "ATTRIB",
               "VIEWPORT", "IMAGE", "XLINE", "RAY", "LEADER", "MLEADER", "SOLID", "TRACE"}


def _srgb_to_linear(c):
    c = np.asarray(c, float)
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def _entity_rgb(e, doc):
    """sRGB 0..1 for an entity, or None for 'no explicit colour' (white/black = default)."""
    from ezdxf import colors as dc
    if e.dxf.hasattr("true_color"):
        r, g, b = dc.int2rgb(e.dxf.true_color)
        return (r / 255, g / 255, b / 255)
    aci = e.dxf.get("color", 256)
    if aci == 256:  # BYLAYER
        try:
            layer = doc.layers.get(e.dxf.layer)
            if layer.dxf.hasattr("true_color"):
                r, g, b = dc.int2rgb(layer.dxf.true_color)
                return (r / 255, g / 255, b / 255)
            aci = abs(layer.dxf.get("color", 7))
        except Exception:
            aci = 7
    if aci in (0, 7, 256):  # BYBLOCK / white-black
        return None
    r, g, b = dc.aci2rgb(aci)
    return (r / 255, g / 255, b / 255)


def _entity_paths(msp, doc, skipped):
    """Yield (path, rgb, layer) for each drawable entity as an ezdxf Path (curves not yet flattened)."""
    from ezdxf import path as dpath
    for e in msp.query("*"):
        t = e.dxftype()
        if t in _SURFACE_TYPES or _is_surface_polyline(e):
            continue                      # handled by _entity_surfaces
        if t in _SKIP_TYPES:
            skipped[t] = skipped.get(t, 0) + 1
            continue
        try:
            if t == "INSERT":  # blocks: explode virtually, keeping transforms
                for sub in e.virtual_entities():
                    if sub.dxftype() in _SKIP_TYPES:
                        continue
                    for p in dpath.make_path(sub).sub_paths() if _can_path(sub) else []:
                        yield p, _entity_rgb(sub, doc) or _entity_rgb(e, doc), e.dxf.layer
                continue
            if not _can_path(e):
                skipped[t] = skipped.get(t, 0) + 1
                continue
            for p in dpath.make_path(e).sub_paths():
                yield p, _entity_rgb(e, doc), e.dxf.layer
        except Exception:
            skipped[t] = skipped.get(t, 0) + 1


def _can_path(e) -> bool:
    return e.dxftype() in {"LINE", "LWPOLYLINE", "POLYLINE", "CIRCLE", "ARC", "ELLIPSE", "SPLINE"}


def _is_surface_polyline(e) -> bool:
    return e.dxftype() == "POLYLINE" and (e.is_poly_face_mesh or e.is_polygon_mesh)


def _fan(faces) -> list:
    """Triangulate polygons (index tuples) as fans; drops degenerate faces."""
    out = []
    for f in faces:
        f = list(f)
        for i in range(1, len(f) - 1):
            out.append((f[0], f[i], f[i + 1]))
    return out


def _surface_of(e):
    """(vertices (N,3), triangles [(a,b,c)...]) for one surface entity, or None."""
    from ezdxf.render import MeshBuilder
    t = e.dxftype()
    if t == "3DFACE":
        v = [tuple(x) for x in e.wcs_vertices(close=False)]
        if len(v) == 4 and v[3] == v[2]:
            v = v[:3]
        if len(v) < 3:
            return None
        return np.array(v, float), _fan([range(len(v))])
    if t == "MESH":
        mb = MeshBuilder.from_mesh(e)
        if not mb.vertices or not mb.faces:
            return None
        return np.array([tuple(x) for x in mb.vertices], float), _fan(mb.faces)
    if t == "POLYLINE" and e.is_poly_face_mesh:
        mb = MeshBuilder.from_polyface(e)
        if not mb.vertices or not mb.faces:
            return None
        return np.array([tuple(x) for x in mb.vertices], float), _fan(mb.faces)
    if t == "POLYLINE" and e.is_polygon_mesh:
        m, n = int(e.dxf.m_count), int(e.dxf.n_count)
        pts = np.array([tuple(v.dxf.location) for v in e.vertices], float)
        if m < 2 or n < 2 or len(pts) != m * n:
            return None
        mi, ni = m if e.is_m_closed else m - 1, n if e.is_n_closed else n - 1
        quads = [(i * n + j, i * n + (j + 1) % n, ((i + 1) % m) * n + (j + 1) % n, ((i + 1) % m) * n + j)
                 for i in range(mi) for j in range(ni)]
        return pts, _fan(quads)
    return None


def _entity_surfaces(msp, doc, depth=0, inherit=None):
    """Yield (vertices, triangles, rgb) for 3DFACE / MESH / POLYFACE / POLYMESH (also inside blocks)."""
    for e in msp.query("3DFACE MESH POLYLINE INSERT") if hasattr(msp, "query") else msp:
        t = e.dxftype()
        try:
            if t == "INSERT":
                if depth < 3:
                    yield from _entity_surfaces(list(e.virtual_entities()), doc, depth + 1,
                                                _entity_rgb(e, doc) or inherit)
                continue
            if t in _SURFACE_TYPES or _is_surface_polyline(e):
                r = _surface_of(e)
                if r is not None and len(r[1]):
                    yield r[0], r[1], _entity_rgb(e, doc) or inherit
        except Exception:
            continue


def _flatten(path, dist):
    pts = [np.array(v)[:2] for v in path.flattening(dist, segments=8)]
    return np.array(pts, float)


def _tube(points: np.ndarray, radius: float, closed: bool = False, sides: int = 8) -> tuple[np.ndarray, np.ndarray]:
    """Round tube along a planar (XY) polyline with mitred joints and flat caps. Returns (verts, faces)."""
    P = np.asarray(points, float)
    # drop repeated points
    keep = np.r_[True, np.linalg.norm(np.diff(P, axis=0), axis=1) > 1e-9]
    P = P[keep]
    if closed and len(P) > 1 and np.linalg.norm(P[0] - P[-1]) < 1e-9:
        P = P[:-1]
    n = len(P)
    if n < 2:
        return np.zeros((0, 3)), np.zeros((0, 3), np.int64)
    seg = np.roll(P, -1, axis=0) - P
    seg_len = np.linalg.norm(seg, axis=1, keepdims=True)
    seg = seg / np.where(seg_len > 0, seg_len, 1)
    if closed:
        t_prev = np.roll(seg, 1, axis=0)
        tang = seg + t_prev
    else:
        seg = seg[:-1]
        tang = np.empty((n, 2))
        tang[0], tang[-1] = seg[0], seg[-1]
        if n > 2:
            tang[1:-1] = seg[:-1] + seg[1:]
    ln = np.linalg.norm(tang, axis=1, keepdims=True)
    tang = tang / np.where(ln > 1e-9, ln, 1)
    side = np.stack([-tang[:, 1], tang[:, 0]], axis=1)           # in-plane normal
    # mitre: stretch the in-plane offset so the tube keeps its width around corners
    base = seg if not closed else seg
    d_in = np.roll(seg, 1, axis=0) if closed else np.vstack([seg[:1], seg])
    cos_half = np.clip((tang * d_in[:n]).sum(1), 0.3, 1.0)
    ang = np.linspace(0, 2 * math.pi, sides, endpoint=False)
    rings = []
    for i in range(n):
        s = side[i] / cos_half[i]
        ring = np.empty((sides, 3))
        ring[:, 0] = P[i, 0] + radius * np.cos(ang) * s[0]
        ring[:, 1] = P[i, 1] + radius * np.cos(ang) * s[1]
        ring[:, 2] = radius * np.sin(ang)
        rings.append(ring)
    V = np.vstack(rings)
    F = []
    last = n if closed else n - 1
    for i in range(last):
        a, b = i * sides, ((i + 1) % n) * sides
        for k in range(sides):
            k2 = (k + 1) % sides
            F.append((a + k, b + k, b + k2))
            F.append((a + k, b + k2, a + k2))
    if not closed:  # flat caps
        for ring_i, flip in ((0, True), (n - 1, False)):
            c = len(V)
            V = np.vstack([V, [[P[ring_i, 0], P[ring_i, 1], 0.0]]])
            o = ring_i * sides
            for k in range(sides):
                k2 = (k + 1) % sides
                F.append((c, o + k2, o + k) if flip else (c, o + k, o + k2))
    return V, np.asarray(F, np.int64)


def _merge_lines(lines, linemerge, unary_union) -> list:
    """Join lines that meet end-to-end into chains. linemerge() only accepts multi-part input,
    so a single line (or a collection with stray points) must be handled separately."""
    import shapely.geometry as sg
    noded = unary_union(lines)
    if isinstance(noded, sg.LineString):
        return [noded]
    parts = [g for g in getattr(noded, "geoms", []) if isinstance(g, sg.LineString)]
    if not parts:
        return []
    if len(parts) == 1:
        return parts
    merged = linemerge(sg.MultiLineString(parts))
    return [merged] if isinstance(merged, sg.LineString) else list(merged.geoms)


def _valid_polygons(poly) -> list:
    """Repair a (possibly self-intersecting) polygon; returns a list of valid Polygons (may be several)."""
    import shapely.geometry as sg
    if not poly.is_valid:
        poly = poly.buffer(0)
    if isinstance(poly, sg.Polygon):
        parts = [poly]
    else:   # MultiPolygon / GeometryCollection after repair
        parts = [g for g in getattr(poly, "geoms", []) if isinstance(g, sg.Polygon)]
    return [g for g in parts if not g.is_empty and g.area > 0]


def _fix_orientation(V, F):
    """Make triangle winding point outwards (positive volume)."""
    v0, v1, v2 = V[F[:, 0]], V[F[:, 1]], V[F[:, 2]]
    vol = np.einsum("ij,ij->i", v0, np.cross(v1, v2)).sum() / 6.0
    return F[:, ::-1] if vol < 0 else F


def load_dxf(path: str, settings, name: str | None = None) -> Model:
    try:
        import ezdxf
        import shapely.geometry as sg
        from shapely import STRtree
        from shapely.ops import linemerge, unary_union
        import trimesh
    except ImportError as e:
        raise LoadError(f"DXF support needs extra packages (pip install ezdxf shapely mapbox-earcut): {e}") from e

    try:
        doc = ezdxf.readfile(path)
    except Exception as e:
        raise LoadError(f"Could not read DXF file: {e}") from e

    model = Model(name=name or os.path.splitext(os.path.basename(path))[0], source_kind="mesh")

    # ---- unit
    if settings.mesh_unit != "auto":
        from .settings import UNIT_SCALE
        unit_scale, unit_src = UNIT_SCALE[settings.mesh_unit], settings.mesh_unit
    else:
        code = int(doc.header.get("$INSUNITS", 0) or 0)
        unit_scale = _INSUNITS.get(code)
        unit_src = "file header" if unit_scale else None

    msp = doc.modelspace()
    skipped: dict = {}
    raw = list(_entity_paths(msp, doc, skipped))
    surfaces = list(_entity_surfaces(msp, doc))
    if skipped:
        model.notes.append("Ignored DXF entities: " + ", ".join(f"{k} ×{v}" for k, v in sorted(skipped.items())))
    if not raw and not surfaces:
        n_solid = skipped.get("3DSOLID", 0) + skipped.get("BODY", 0)
        if n_solid:
            raise LoadError(f"The DXF only contains {n_solid} 3D solid(s) (ACIS data), which cannot be read. "
                            "Export STEP from your CAD program instead, or export meshes / 3D faces to DXF")
        raise LoadError("The DXF contains no usable geometry (3D faces, meshes, lines, polylines, arcs, "
                        "circles, splines)")
    if raw:
        model.warnings.append(DXF_WARNING)

    # ---- sizes: drawing extent (stray far-away entities must not drive the automatic sizes)
    def _robust(pts3):
        full = float(np.ptp(pts3, axis=0).max()) or 1.0
        if len(pts3) > 100:
            lo_p, hi_p = np.percentile(pts3, [1, 99], axis=0)
            return full, (float(np.ptp(np.vstack([lo_p, hi_p]), axis=0).max()) or full)
        return full, full

    extent = extent_main = 1.0
    if raw:
        allpts = np.vstack([np.array([np.array(v)[:2] for v in (p.control_vertices() if len(p) else [])] or [[0, 0]])
                            for p, _, _ in raw])
        extent, extent_main = _robust(allpts)
    if surfaces:
        sv = np.vstack([v for v, _, _ in surfaces])
        e3, m3 = _robust(sv)
        extent, extent_main = max(extent, e3) if raw else e3, max(extent_main, m3) if raw else m3
    flat_dist = extent / 2000.0

    # group by colour (None = default grey)
    by_color: dict = {}
    for p, rgb, layer in raw:
        pts = _flatten(p, flat_dist)
        if len(pts) < 2:
            continue
        by_color.setdefault(rgb, []).append((pts, bool(p.is_closed) or np.linalg.norm(pts[0] - pts[-1]) < flat_dist * 0.01))
    if raw and not by_color and not surfaces:
        raise LoadError("The DXF contains no usable 2D geometry")

    # ---- unit fallback (no header, no setting): guess from size like for meshes
    if unit_scale is None:
        if extent > settings.limits.max_size_m:
            unit_scale, unit_src = 0.001, "guessed (drawing is large)"
            model.notes.append(f"DXF has no unit; drawing is {extent:.0f} units long – assumed millimetres (set unit to override)")
        else:
            unit_scale, unit_src = 1.0, "assumed metres"
            model.notes.append("DXF has no unit – assumed metres (set unit to override)")
    else:
        model.notes.append(f"DXF unit: ×{unit_scale:g} to metres ({unit_src})")

    extent_m = extent_main * unit_scale
    height_m = settings.dxf_extrude_m or float(np.clip(extent_m * 0.01, 0.01, 1.0))
    radius_m = settings.dxf_line_radius_m or float(np.clip(extent_m * 0.001, 0.003, 0.03))
    height, radius = height_m / unit_scale, radius_m / unit_scale   # in drawing units
    if by_color:
        model.notes.append(f"Closed shapes extruded {height_m * 1000:.0f} mm; open lines swept as tubes of "
                           f"{radius_m * 2000:.1f} mm diameter"
                           + ("" if settings.dxf_extrude_m else " (automatic, set in options)"))

    # thin out dense polylines (survey / spline data) and pick the tube cross-section so the tube
    # geometry fits the triangle budget: 8 -> 6 -> 4 sides (thin lines look the same)
    tol = max(flat_dist, radius * 0.5)
    n_seg = 0
    for rgb, items in by_color.items():
        for k, (pts, is_closed) in enumerate(items):
            if not is_closed and len(pts) > 2:
                simp = np.asarray(sg.LineString(pts).simplify(tol).coords, float)
                items[k] = (simp, is_closed)
                n_seg += len(simp) - 1
            else:
                n_seg += len(pts) - 1
    tube_sides = 8
    for cand in (8, 6, 4):
        tube_sides = cand
        if n_seg * 2 * cand <= settings.target_triangles * 1.5:
            break
    if tube_sides < 8:
        model.notes.append(f"Lines use {tube_sides}-sided tubes to stay within the triangle budget")

    n_ext = n_tube = n_failed = 0
    for rgb, items in by_color.items():
        if rgb is None:
            mat = Material(name="DXF_Default", base_color=(*_srgb_to_linear((0.72, 0.74, 0.77)), 1.0),
                           metallic=settings.default_metallic, roughness=settings.default_roughness)
        else:
            mat = Material(name="DXF_%02X%02X%02X" % tuple(int(round(c * 255)) for c in rgb),
                           base_color=(*_srgb_to_linear(rgb), 1.0),
                           metallic=settings.default_metallic, roughness=settings.default_roughness)

        closed_polys, open_lines = [], []
        for pts, is_closed in items:
            if is_closed and len(pts) >= 4:
                polys = _valid_polygons(sg.Polygon(pts))
                if polys:
                    closed_polys.extend(polys)
                    continue
            open_lines.append(sg.LineString(pts))
        # open pieces that meet end-to-end (e.g. separate LINEs of a rectangle) -> merge, rings become shapes
        chains = []
        if open_lines:
            chains = _merge_lines(open_lines, linemerge, unary_union)
        lines = []
        for ch in chains:
            if ch.is_ring and len(ch.coords) >= 4:
                polys = _valid_polygons(sg.Polygon(ch.coords))
                if polys:
                    closed_polys.extend(polys)
                    continue
            lines.append(np.asarray(ch.coords, float))

        # nesting: a shape inside another (odd depth) becomes a hole
        closed_polys.sort(key=lambda g: -g.area)
        entries = []    # [polygon, depth, parent entry index]
        tree = STRtree(closed_polys) if closed_polys else None
        for i, g in enumerate(closed_polys):
            pt = g.representative_point()
            # all shapes containing this one's point; the smallest (= latest in area order) is the parent
            cand = [j for j in tree.query(pt, predicate="within") if j < i]
            parent = max(cand) if cand else None
            depth = 0 if parent is None else entries[parent][1] + 1
            entries.append([g, depth, parent])
        solids = []     # [shell, [holes]] ; even depth = shell, odd depth = hole of its parent shell
        shell_of = {}
        for i, (g, depth, parent) in enumerate(entries):
            if depth % 2 == 0:
                shell_of[i] = len(solids)
                solids.append([g, []])
            else:
                solids[shell_of[parent]][1].append(g)
        solid_meshes = []
        for shell, holes in solids:
            poly = sg.Polygon(shell.exterior.coords, [h.exterior.coords for h in holes])
            if not poly.is_valid:
                poly = shell        # holes that touch/cross the outline: keep the outline only
            try:
                m = trimesh.creation.extrude_polygon(poly, height)
            except Exception:
                n_failed += 1
                continue
            if len(m.faces):
                solid_meshes.append(m)
                n_ext += 1
        if solid_meshes:
            m = trimesh.util.concatenate(solid_meshes)
            F = _fix_orientation(np.asarray(m.vertices), np.asarray(m.faces))
            model.parts.append(Part(name=f"extruded_{mat.name}", positions=np.asarray(m.vertices, float),
                                    faces=F, material=mat, closed=True))
        tv, tf, off = [], [], 0
        for pts in lines:
            V, F = _tube(pts, radius, sides=tube_sides)
            if len(F):
                tv.append(V); tf.append(F + off); off += len(V); n_tube += 1
        if tv:
            V, F = np.vstack(tv), np.vstack(tf)
            model.parts.append(Part(name=f"lines_{mat.name}", positions=V, faces=F, material=mat, closed=True))
    if by_color:
        model.notes.append(f"Built {n_ext} extruded shape(s) and {n_tube} tube(s)")

    # ---- 3D surfaces: used as they are, one part per colour (open surfaces -> double-sided)
    if surfaces:
        groups: dict = {}
        for v, f, rgb in surfaces:
            groups.setdefault(rgb, []).append((v, np.asarray(f, np.int64)))
        n_tri = 0
        for rgb, items in groups.items():
            if rgb is None:
                mat = Material(name="DXF_Surface", base_color=(*_srgb_to_linear((0.72, 0.74, 0.77)), 1.0),
                               metallic=settings.default_metallic, roughness=settings.default_roughness,
                               double_sided=True)
            else:
                mat = Material(name="DXF_Surface_%02X%02X%02X" % tuple(int(round(c * 255)) for c in rgb),
                               base_color=(*_srgb_to_linear(rgb), 1.0), metallic=settings.default_metallic,
                               roughness=settings.default_roughness, double_sided=True)
            off, vs, fs = 0, [], []
            for v, f in items:
                vs.append(v); fs.append(f + off); off += len(v)
            F = np.vstack(fs)
            n_tri += len(F)
            model.parts.append(Part(name=f"surface_{mat.name}", positions=np.vstack(vs), faces=F, material=mat))
        model.notes.append(f"Read {n_tri:,} triangle(s) from {len(surfaces)} 3D face/mesh entit"
                           + ("y" if len(surfaces) == 1 else "ies"))
    if not model.parts:
        raise LoadError("Nothing could be built from the DXF geometry")
    if n_failed:
        model.notes.append(f"{n_failed} shape(s) could not be triangulated and were skipped")

    # drawing plane (XY, Z up) -> glTF (Y up), then units -> metres
    for p in model.parts:
        pos = p.positions[:, [0, 2, 1]] * np.array([1, 1, -1])
        p.positions = pos * unit_scale     # (x, z, -y) keeps handedness (det = +1): winding stays valid
    return model
