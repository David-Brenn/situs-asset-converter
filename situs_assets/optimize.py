"""Optimisation steps: colours, duplicate removal, merge by material, decimation,
normals, pivot, textures."""
from __future__ import annotations

import io
import re

import numpy as np

from .model import Material, Model, Part

# Friendly, distinct colours (sRGB) for CAD files without colour information
PALETTE_SRGB = ["#8FA3B8", "#D9822B", "#4C9A6A", "#C94C4C", "#E3C04B", "#6B6FC4",
                "#3FA7B5", "#A86BB0", "#7D8C55", "#B5835A"]


def _srgb_hex_to_linear(h: str):
    c = np.array([int(h[i:i + 2], 16) for i in (1, 3, 5)]) / 255.0
    lin = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    return tuple(lin.tolist()) + (1.0,)


def _base_name(name: str) -> str:
    n = re.sub(r"(_\d+)+$", "", name)
    return re.sub(r"[\s_\-.]*(\(\d+\)|#\d+|:\d+)$", "", n)


# ------------------------------------------------------------------ colours

def apply_colors(model: Model, mode: str, settings) -> None:
    if mode == "keep":
        if model.source_kind != "cad":
            return
        colors = {m.base_color[:3] for m in (p.material for p in model.parts) if not m.has_textures()}
        if len(colors) > 1 or len(model.parts) == 1:
            return
        model.notes.append("CAD file has no colour information – assigned a colour palette per part")
        mode = "auto"
    if mode == "mono":
        mat = Material(name="CAD_Grey", base_color=_srgb_hex_to_linear("#B4B8BE"),
                       metallic=settings.default_metallic, roughness=settings.default_roughness)
        for p in model.parts:
            if not p.material.has_textures():
                p.material = mat
                p.colors = None
        model.notes.append("All untextured parts set to one grey material")
        return
    if mode == "auto":
        names = []
        for p in model.parts:
            b = _base_name(p.name)
            if b not in names:
                names.append(b)
        mats = {}
        for i, b in enumerate(names):
            idx = i % len(PALETTE_SRGB)
            if idx not in mats:
                mats[idx] = Material(name=f"Palette_{idx + 1}", base_color=_srgb_hex_to_linear(PALETTE_SRGB[idx]),
                                     metallic=settings.default_metallic, roughness=settings.default_roughness)
        for p in model.parts:
            if not p.material.has_textures():
                p.material = mats[names.index(_base_name(p.name)) % len(PALETTE_SRGB)]
                p.colors = None


def fix_cad_sidedness(model: Model) -> None:
    """Closed CAD solids don't need double-sided rendering (saves fill rate);
    open surface bodies keep it so they don't disappear from behind."""
    if model.source_kind != "cad":
        return
    cache = {}
    singled = 0
    for p in model.parts:
        m = p.material
        want_double = p.closed is False
        if m.double_sided == want_double:
            continue
        k = (id(m), want_double)
        if k not in cache:
            nm = Material(**{**m.__dict__, "double_sided": want_double})
            cache[k] = nm
        p.material = cache[k]
        singled += not want_double
    if singled:
        model.notes.append(f"{singled} closed solid part(s) rendered single-sided")


# ------------------------------------------------------------------ cleanup

def remove_degenerate(model: Model) -> int:
    removed = 0
    for p in model.parts:
        f = p.faces
        ok = (f[:, 0] != f[:, 1]) & (f[:, 1] != f[:, 2]) & (f[:, 0] != f[:, 2])
        v = p.positions
        if len(f):
            cr = np.cross(v[f[:, 1]] - v[f[:, 0]], v[f[:, 2]] - v[f[:, 0]])
            ok &= np.einsum("ij,ij->i", cr, cr) > 1e-24
        removed += int((~ok).sum())
        p.faces = f[ok]
    model.parts = [p for p in model.parts if len(p.faces)]
    return removed


def remove_duplicate_triangles(model: Model, tol: float = 1e-5) -> int:
    """Remove triangles that exactly overlap another triangle with the same
    orientation (doubled parts / doubled faces -> z-fighting on the headset)."""
    if not model.parts:
        return 0
    allpos = np.concatenate([p.positions for p in model.parts])
    q = np.round(allpos / tol).astype(np.int64)
    _, gid = np.unique(q, axis=0, return_inverse=True)
    gid = gid.ravel()
    keys, owners = [], []
    off = 0
    for pi, p in enumerate(model.parts):
        t = gid[p.faces + off]
        # rotate so the smallest id is first, keeping orientation
        r = np.argmin(t, axis=1)
        idx = (r[:, None] + np.arange(3)[None, :]) % 3
        keys.append(np.take_along_axis(t, idx, axis=1))
        owners.append(np.stack([np.full(len(t), pi), np.arange(len(t))], 1))
        off += len(p.positions)
    keys = np.concatenate(keys)
    owners = np.concatenate(owners)
    _, first = np.unique(keys, axis=0, return_index=True)
    keep = np.zeros(len(keys), bool)
    keep[first] = True
    removed = int((~keep).sum())
    if removed:
        for pi, p in enumerate(model.parts):
            mask = keep[owners[:, 0] == pi]
            p.faces = p.faces[mask]
        model.parts = [p for p in model.parts if len(p.faces)]
    return removed


# ------------------------------------------------------------------ merging

def _compact(part: Part) -> Part:
    used = np.unique(part.faces)
    if len(used) == len(part.positions):
        return part
    remap = np.full(len(part.positions), -1, np.int64)
    remap[used] = np.arange(len(used))
    pick = lambda a: a[used] if a is not None else None
    return Part(part.name, part.positions[used], remap[part.faces], part.material,
                pick(part.normals), pick(part.uvs), pick(part.colors), part.closed)


def merge_parts(parts: list[Part], name: str) -> Part:
    if len(parts) == 1:
        p = parts[0]
        return Part(name, p.positions, p.faces, p.material, p.normals, p.uvs, p.colors, p.closed)
    mat = parts[0].material
    need_uv = mat.has_textures() and all(p.uvs is not None for p in parts)
    need_col = any(p.colors is not None for p in parts)
    pos, fac, nor, uvs, col = [], [], [], [], []
    off = 0
    for p in parts:
        pos.append(p.positions)
        fac.append(p.faces + off)
        nor.append(p.normals if p.normals is not None else _crease_normals_unwelded(p))
        if need_uv:
            uvs.append(p.uvs)
        if need_col:
            col.append(p.colors if p.colors is not None else np.ones((len(p.positions), 4)))
        off += len(p.positions)
    return Part(name, np.concatenate(pos), np.concatenate(fac), mat, np.concatenate(nor),
                np.concatenate(uvs) if need_uv else None, np.concatenate(col) if need_col else None,
                all(p.closed for p in parts) if all(p.closed is not None for p in parts) else None)


def group_by_material(model: Model, merge: bool) -> list[Part]:
    if not merge:
        out = []
        for p in model.parts:
            if p.normals is None:
                p.normals = _crease_normals_unwelded(p)
            out.append(p)
        return out
    groups: dict = {}
    for p in model.parts:
        groups.setdefault(p.material.key(), []).append(p)
    out = []
    for i, (_, ps) in enumerate(groups.items()):
        nm = ps[0].material.name or f"Material_{i}"
        out.append(merge_parts(ps, f"{_safe(nm)}_mesh"))
    return out


def _safe(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9_\-]+", "_", s).strip("_") or "mesh"


# ------------------------------------------------------------------ normals

def _face_normals(v, f):
    n = np.cross(v[f[:, 1]] - v[f[:, 0]], v[f[:, 2]] - v[f[:, 0]])  # length = 2*area
    return n


def _crease_normals_unwelded(p: Part) -> np.ndarray:
    """Smooth vertex normals on the part's existing vertices (no splitting)."""
    fn = _face_normals(p.positions, p.faces)
    vn = np.zeros_like(p.positions)
    for k in range(3):
        np.add.at(vn, p.faces[:, k], fn)
    ln = np.linalg.norm(vn, axis=1, keepdims=True)
    return vn / np.where(ln > 0, ln, 1)


def weld(positions, faces, tol=1e-6):
    q = np.round(positions / tol).astype(np.int64)
    _, first, inv = np.unique(q, axis=0, return_index=True, return_inverse=True)
    inv = inv.ravel()
    nf = inv[faces]
    ok = (nf[:, 0] != nf[:, 1]) & (nf[:, 1] != nf[:, 2]) & (nf[:, 0] != nf[:, 2])
    return positions[first], nf[ok]


def crease_split_normals(positions, faces, angle_deg):
    """Split vertices along edges sharper than angle_deg and return
    (positions, faces, normals) with smooth normals inside each smooth region."""
    import trimesh
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    m = trimesh.Trimesh(positions, faces, process=False, validate=False)
    adj = m.face_adjacency
    ang = m.face_adjacency_angles
    smooth = adj[ang < np.radians(angle_deg)]
    nf = len(faces)
    g = coo_matrix((np.ones(len(smooth)), (smooth[:, 0], smooth[:, 1])), shape=(nf, nf))
    ncomp, comp = connected_components(g, directed=False)
    corner_v = faces.ravel()
    corner_c = np.repeat(comp, 3)
    key = corner_v.astype(np.int64) * int(ncomp) + corner_c
    uniq, inv = np.unique(key, return_inverse=True)
    inv = inv.ravel()
    new_faces = inv.reshape(-1, 3)
    new_pos = positions[uniq // ncomp]
    fn = _face_normals(positions, faces)
    vn = np.zeros((len(uniq), 3))
    np.add.at(vn, inv, np.repeat(fn, 3, axis=0))
    ln = np.linalg.norm(vn, axis=1, keepdims=True)
    vn = vn / np.where(ln > 0, ln, 1)
    return new_pos, new_faces, vn


# ------------------------------------------------------------------ decimation

def _fast_simplify(v, f, target_tris):
    """Quadric decimation fallback (fast-simplification) for untextured meshes."""
    import fast_simplification
    red = 1.0 - target_tris / max(len(f), 1)
    if red <= 0:
        return v, f
    pv, pf = fast_simplification.simplify(np.ascontiguousarray(v, np.float32),
                                          np.ascontiguousarray(f, np.int32), target_reduction=red)
    return np.asarray(pv, np.float64), np.asarray(pf, np.int64)


class _Prepared:
    """A mesh ready for repeated simplification at different error levels."""
    def __init__(self, p: Part):
        self.part = p
        self.textured = p.uvs is not None or p.colors is not None
        if self.textured:
            self.pos, self.faces = p.positions, p.faces
            attrs, w = [], []
            if p.normals is not None:
                attrs.append(p.normals); w += [0.5] * 3
            if p.uvs is not None:
                attrs.append(p.uvs); w += [1.0] * 2
            if p.colors is not None:
                attrs.append(p.colors); w += [0.5] * 4
            self.attrs, self.weights = np.concatenate(attrs, axis=1), w
        else:
            self.pos, self.faces = weld(p.positions, p.faces)
        self.idx = self.faces.ravel()

    def run(self, error: float, target_tris: int = 0) -> np.ndarray:
        from . import _meshopt as mo
        opts = mo.SIMPLIFY_PRUNE | mo.SIMPLIFY_ERROR_ABSOLUTE
        if self.textured:
            return mo.simplify_with_attributes(self.idx, self.pos, self.attrs, self.weights,
                                               target_tris * 3, error, opts)
        return mo.simplify(self.idx, self.pos, target_tris * 3, error, opts)

    def build(self, idx: np.ndarray, crease_deg: float) -> Part:
        p = self.part
        nf = idx.reshape(-1, 3).astype(np.int64)
        if self.textured:
            return _compact(Part(p.name, p.positions, nf, p.material, p.normals, p.uvs, p.colors, p.closed))
        tmp = _compact(Part(p.name, self.pos, nf, p.material))
        npos, nfac, nnor = crease_split_normals(tmp.positions, tmp.faces, crease_deg)
        return Part(p.name, npos, nfac, p.material, nnor, None, None, p.closed)


def decimate_to_budget(parts: list[Part], budget: int, crease_deg: float, log=None):
    """Simplify all meshes with ONE common geometric error (in metres), chosen by
    bisection so the total triangle count fits the budget. Dense, smooth
    surfaces lose many triangles; already simple shapes (boxes, plates) keep
    theirs - unlike a proportional split."""
    total = sum(p.tri_count for p in parts)
    if total <= budget:
        return parts, total, 0.0, False
    preps = [_Prepared(p) for p in parts]
    lo_b = np.min([p.positions.min(0) for p in parts], axis=0)
    hi_b = np.max([p.positions.max(0) for p in parts], axis=0)
    diag = float(np.linalg.norm(hi_b - lo_b)) or 1.0

    def count(err):
        res = [pr.run(err) for pr in preps]
        return res, sum(len(r) // 3 for r in res)

    lo, hi = diag * 1e-7, diag * 0.25
    best = None
    res_hi, n_hi = count(hi)
    if n_hi > budget:
        best = None  # even a huge error does not fit -> fallback below
    else:
        best = (hi, res_hi, n_hi)
        for _ in range(16):
            mid = (lo * hi) ** 0.5
            res, n = count(mid)
            if n <= budget:
                hi, best = mid, (mid, res, n)
                if n >= budget * 0.93:
                    break
            else:
                lo = mid
    fallback = False
    if best is None:
        # Seams/locked borders prevent reaching the target: proportional + quadric fallback
        fallback = True
        out = []
        for pr in preps:
            share = max(int(budget * pr.part.tri_count / total), 12)
            idx = pr.run(diag, share)
            part = pr.build(idx, crease_deg)
            if part.tri_count > share * 1.2 and not pr.textured:
                v, f = _fast_simplify(pr.pos, pr.faces, share)
                tmp = _compact(Part(part.name, v, f, part.material))
                npos, nfac, nnor = crease_split_normals(tmp.positions, tmp.faces, crease_deg)
                part = Part(part.name, npos, nfac, part.material, nnor, None, None, part.closed)
            out.append(part)
        err = diag
    else:
        err, res, _ = best
        out = [pr.build(idx, crease_deg) for pr, idx in zip(preps, res)]
    out = [p for p in out if p.tri_count]
    if log:
        for a, b in zip(parts, out):
            log(f"  {a.name}: {a.tri_count:,} → {b.tri_count:,}")
    return out, sum(p.tri_count for p in out), err, fallback


def optimize_vertex_order(p: Part) -> Part:
    """Vertex cache + fetch optimisation (meshoptimizer) for faster GPU rendering."""
    from . import _meshopt as mo
    p = _compact(p)
    dest = mo.optimize_vertex_cache(p.faces.ravel(), len(p.positions))
    # fetch order: renumber vertices by first use
    _, first = np.unique(dest, return_index=True)
    order = dest[np.sort(first)]
    remap = np.empty(len(p.positions), np.int64)
    remap[order] = np.arange(len(order))
    pick = lambda a: a[order] if a is not None else None
    return Part(p.name, p.positions[order], remap[dest.astype(np.int64)].reshape(-1, 3), p.material,
                pick(p.normals), pick(p.uvs), pick(p.colors), p.closed)


def dedupe_vertices(p: Part) -> Part:
    """Merge vertices with identical position + attributes (OCC writes many)."""
    cols = [np.round(p.positions / 1e-7)]
    if p.normals is not None:
        cols.append(np.round(p.normals * 1e4))
    if p.uvs is not None:
        cols.append(np.round(p.uvs * 1e6))
    if p.colors is not None:
        cols.append(np.round(p.colors * 1e4))
    key = np.concatenate(cols, axis=1).astype(np.int64)
    _, first, inv = np.unique(key, axis=0, return_index=True, return_inverse=True)
    if len(first) == len(p.positions):
        return p
    inv = inv.ravel()
    pick = lambda a: a[first] if a is not None else None
    return Part(p.name, p.positions[first], inv[p.faces], p.material,
                pick(p.normals), pick(p.uvs), pick(p.colors), p.closed)


# ------------------------------------------------------------------ placement

def place(parts: list[Part], pivot_bottom_center: bool, fit_size_m: float) -> tuple[np.ndarray, float]:
    lo = np.min([p.positions.min(0) for p in parts], axis=0)
    hi = np.max([p.positions.max(0) for p in parts], axis=0)
    scale = 1.0
    if fit_size_m and fit_size_m > 0:
        longest = float((hi - lo).max())
        if longest > 0:
            scale = fit_size_m / longest
    shift = np.zeros(3)
    if pivot_bottom_center:
        c = (lo + hi) / 2
        shift = -np.array([c[0], lo[1], c[2]])
    for p in parts:
        p.positions = (p.positions + shift) * scale
    return (hi - lo) * scale, scale


# ------------------------------------------------------------------ textures

def _has_alpha(img) -> bool:
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        a = img.convert("RGBA").getchannel("A")
        return a.getextrema()[0] < 255
    return False


def encode_textures(parts: list[Part], max_px: int, jpeg_quality: int):
    """Resize and encode every unique texture. Returns {id(img): (bytes, mime, size)}."""
    from PIL import Image
    encoded = {}
    resized = 0
    for p in parts:
        for slot, img in p.material.textures().items():
            if img is None or id(img) in encoded:
                continue
            im = img
            if max(im.size) > max_px:
                s = max_px / max(im.size)
                im = im.resize((max(1, round(im.width * s)), max(1, round(im.height * s))), Image.LANCZOS)
                resized += 1
            alpha = slot == "base" and _has_alpha(im)
            buf = io.BytesIO()
            if alpha or slot in ("normal", "mr"):
                im = im.convert("RGBA" if alpha else "RGB")
                im.save(buf, format="PNG", optimize=False, compress_level=6)
                mime = "image/png"
            else:
                im.convert("RGB").save(buf, format="JPEG", quality=jpeg_quality, subsampling=0
                                       if slot != "base" else 2)
                mime = "image/jpeg"
            encoded[id(img)] = (buf.getvalue(), mime, im.size)
    return encoded, resized
