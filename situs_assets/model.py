"""Internal model: flat list of world-space parts with simple PBR materials."""
from __future__ import annotations

import hashlib
import os
import struct
import json
import tempfile
from dataclasses import dataclass, field

import numpy as np

MESH_EXTENSIONS = {".glb", ".gltf", ".obj", ".stl", ".ply", ".off", ".3mf"}


class LoadError(RuntimeError):
    pass


@dataclass
class Material:
    name: str = "Material"
    base_color: tuple = (0.8, 0.8, 0.8, 1.0)    # linear RGBA (glTF baseColorFactor)
    metallic: float = 0.0
    roughness: float = 0.6
    emissive: tuple = (0.0, 0.0, 0.0)
    alpha_mode: str = "OPAQUE"                  # OPAQUE | MASK | BLEND
    alpha_cutoff: float = 0.5
    double_sided: bool = False
    base_color_tex: object = None               # PIL images
    mr_tex: object = None
    normal_tex: object = None
    occlusion_tex: object = None
    emissive_tex: object = None

    def has_textures(self) -> bool:
        return any(t is not None for t in self.textures().values())

    def textures(self) -> dict:
        return {"base": self.base_color_tex, "mr": self.mr_tex, "normal": self.normal_tex,
                "occlusion": self.occlusion_tex, "emissive": self.emissive_tex}

    def key(self) -> tuple:
        r = lambda v: tuple(round(float(x), 3) for x in v)
        return (r(self.base_color), round(self.metallic, 3), round(self.roughness, 3), r(self.emissive),
                self.alpha_mode, round(self.alpha_cutoff, 3), self.double_sided,
                tuple(id(t) if t is not None else 0 for t in self.textures().values()))


@dataclass
class Part:
    name: str
    positions: np.ndarray                 # (N,3) float64, metres, Y-up, world space
    faces: np.ndarray                     # (M,3) int64
    material: Material
    normals: np.ndarray | None = None     # (N,3)
    uvs: np.ndarray | None = None         # (N,2) glTF convention (v down)
    colors: np.ndarray | None = None      # (N,4) float 0..1
    closed: bool | None = None            # watertight (CAD solids)

    @property
    def tri_count(self) -> int:
        return int(len(self.faces))


@dataclass
class Model:
    name: str
    parts: list = field(default_factory=list)
    notes: list = field(default_factory=list)
    warnings: list = field(default_factory=list)   # shown as warnings in the report
    source_kind: str = "mesh"           # "cad" | "mesh"

    @property
    def tri_count(self) -> int:
        return sum(p.tri_count for p in self.parts)

    def bounds(self):
        if not self.parts:
            return np.zeros(3), np.zeros(3)
        lo = np.min([p.positions.min(0) for p in self.parts if len(p.positions)], axis=0)
        hi = np.max([p.positions.max(0) for p in self.parts if len(p.positions)], axis=0)
        return lo, hi


# --------------------------------------------------------------------------- loading

def _sanitize_gltf_for_load(path: str, notes: list) -> str:
    """trimesh misses textures that only exist via EXT_texture_webp. Patch the JSON so
    those images are read (PIL decodes WebP; we re-encode to PNG/JPG on export)."""
    from .gltf_inspect import read_gltf
    if not path.lower().endswith(".glb"):
        return path
    js, binchunk = read_gltf(path)
    changed = False
    for t in js.get("textures", []):
        ext = t.get("extensions", {})
        if "source" not in t and "EXT_texture_webp" in ext:
            t["source"] = ext["EXT_texture_webp"]["source"]
            changed = True
    for key in ("extensionsRequired",):
        if "EXT_texture_webp" in js.get(key, []):
            js[key] = [e for e in js[key] if e != "EXT_texture_webp"]
            changed = True
    if not changed:
        return path
    notes.append("Decoded WebP textures (will be re-encoded as PNG/JPG)")
    jb = json.dumps(js, separators=(",", ":")).encode()
    jb += b" " * ((4 - len(jb) % 4) % 4)
    body = struct.pack("<II", len(jb), 0x4E4F534A) + jb
    if binchunk is not None:
        bb = binchunk + b"\0" * ((4 - len(binchunk) % 4) % 4)
        body += struct.pack("<II", len(bb), 0x004E4942) + bb
    fd, tmp = tempfile.mkstemp(suffix=".glb", prefix="situs_san_")
    with os.fdopen(fd, "wb") as f:
        f.write(struct.pack("<4sII", b"glTF", 2, 12 + len(body)) + body)
    return tmp


def _raw_material_info(path: str) -> dict:
    """name -> dict with raw glTF flags trimesh does not expose."""
    out = {}
    if not path.lower().endswith((".glb", ".gltf")):
        return out
    try:
        from .gltf_inspect import read_gltf
        js, _ = read_gltf(path)
    except Exception:
        return out
    for i, m in enumerate(js.get("materials", [])):
        pbr = m.get("pbrMetallicRoughness", {})
        ext = m.get("extensions", {})
        out[m.get("name", f"material_{i}")] = {
            "has_metallic": "metallicFactor" in pbr,
            "has_roughness": "roughnessFactor" in pbr,
            "transmission": ext.get("KHR_materials_transmission", {}).get("transmissionFactor", 0.0),
            "extensions": list(ext.keys()),
        }
    return out


def _image_hash(img) -> str:
    h = hashlib.md5()
    h.update(f"{img.mode}{img.size}".encode())
    h.update(img.tobytes())
    return h.hexdigest()


class _ImageCache:
    """Deduplicate identical PIL images so equal textures share one material key."""
    def __init__(self):
        self.by_id, self.by_hash = {}, {}

    def get(self, img):
        if img is None:
            return None
        if id(img) in self.by_id:
            return self.by_id[id(img)]
        try:
            img.load()
            hsh = _image_hash(img)
        except Exception:
            return None
        canon = self.by_hash.setdefault(hsh, img)
        self.by_id[id(img)] = canon
        return canon


def _material_from_trimesh(mat, raw: dict, images: _ImageCache, cad: bool, defaults) -> Material:
    from trimesh.visual.material import SimpleMaterial, PBRMaterial
    if isinstance(mat, SimpleMaterial):
        mat = mat.to_pbr()
    if not isinstance(mat, PBRMaterial):
        return Material(name="Default", base_color=(0.7, 0.7, 0.72, 1.0),
                        metallic=defaults.default_metallic, roughness=defaults.default_roughness)
    info = raw.get(mat.name or "", {})
    bc = mat.baseColorFactor
    base = tuple((np.asarray(bc, float) / 255.0).tolist()) if bc is not None else (1.0, 1.0, 1.0, 1.0)
    if len(base) == 3:
        base = base + (1.0,)
    if cad:
        metallic = mat.metallicFactor if info.get("has_metallic") else defaults.default_metallic
        rough = mat.roughnessFactor if info.get("has_roughness") else defaults.default_roughness
    else:  # glTF defaults are 1.0 when absent
        metallic = mat.metallicFactor if mat.metallicFactor is not None else 1.0
        rough = mat.roughnessFactor if mat.roughnessFactor is not None else 1.0
    em = mat.emissiveFactor
    emissive = tuple(np.asarray(em, float).tolist())[:3] if em is not None else (0.0, 0.0, 0.0)
    m = Material(
        name=mat.name or "Material", base_color=base, metallic=float(metallic), roughness=float(rough),
        emissive=emissive, alpha_mode=(mat.alphaMode or "OPAQUE").upper(),
        alpha_cutoff=float(mat.alphaCutoff) if mat.alphaCutoff is not None else 0.5,
        double_sided=bool(mat.doubleSided),
        base_color_tex=images.get(mat.baseColorTexture), mr_tex=images.get(mat.metallicRoughnessTexture),
        normal_tex=images.get(mat.normalTexture), occlusion_tex=images.get(mat.occlusionTexture),
        emissive_tex=images.get(mat.emissiveTexture))
    t = info.get("transmission", 0.0) or 0.0
    if t > 0:
        # Transmission only partly works on the headset -> plain alpha blending
        m.alpha_mode = "BLEND"
        m.base_color = m.base_color[:3] + (max(0.15, 1.0 - 0.8 * t) * m.base_color[3],)
        m.metallic, m.roughness = 0.0, min(m.roughness, 0.2)
    return m


def load_mesh_scene(path: str, settings, *, cad: bool = False, unit_scale: float = 1.0,
                    z_up: bool = False, name: str | None = None) -> Model:
    import trimesh
    from .settings import UNIT_SCALE

    model = Model(name=name or os.path.splitext(os.path.basename(path))[0],
                  source_kind="cad" if cad else "mesh")
    load_path = _sanitize_gltf_for_load(path, model.notes)
    raw = _raw_material_info(load_path)
    if any(v["transmission"] > 0 for v in raw.values()):
        model.notes.append("Glass/transmission materials converted to simple alpha blending")
    try:
        scene = trimesh.load(load_path, force="scene", process=False)
    except Exception as e:
        msg = str(e) or e.__class__.__name__
        raise LoadError(f"Could not read mesh file: {msg}") from e
    finally:
        if load_path != path:
            try:
                os.remove(load_path)
            except OSError:
                pass

    images = _ImageCache()
    mat_cache = {}
    skipped = 0
    for node_name in scene.graph.nodes_geometry:
        transform, geom_name = scene.graph[node_name]
        geom = scene.geometry.get(geom_name)
        if not isinstance(geom, trimesh.Trimesh):
            skipped += 1
            continue
        if len(geom.faces) == 0:
            continue
        v = np.asarray(geom.vertices, dtype=np.float64)
        f = np.asarray(geom.faces, dtype=np.int64)
        T = np.asarray(transform, dtype=np.float64)
        pos = v @ T[:3, :3].T + T[:3, 3]
        normals = None
        cached = geom._cache.cache.get("vertex_normals")
        if cached is not None and len(cached) == len(v):
            nm = np.linalg.inv(T[:3, :3]).T
            normals = np.asarray(cached, float) @ nm.T
            ln = np.linalg.norm(normals, axis=1, keepdims=True)
            normals = normals / np.where(ln > 0, ln, 1)
        if np.linalg.det(T[:3, :3]) < 0:
            f = f[:, ::-1]

        uvs, colors = None, None
        vis = geom.visual
        mat = None
        if vis.kind == "texture" or isinstance(vis, trimesh.visual.TextureVisuals):
            mat = getattr(vis, "material", None)
            if getattr(vis, "uv", None) is not None and len(vis.uv) == len(v):
                uvs = np.asarray(vis.uv, float).copy()
                uvs[:, 1] = 1.0 - uvs[:, 1]  # trimesh flips V on load; back to glTF
            vc = getattr(vis, "vertex_attributes", {}).get("color") if hasattr(vis, "vertex_attributes") else None
            if vc is not None and len(vc) == len(v):
                colors = np.asarray(vc, float) / (255.0 if np.asarray(vc).dtype == np.uint8 else 1.0)
        elif vis.kind == "vertex":
            vc = np.asarray(vis.vertex_colors, float) / 255.0
            if np.ptp(vc, axis=0).max() > 1e-3:
                colors = vc
            else:
                mat = trimesh.visual.material.PBRMaterial(
                    name=f"Color_{geom_name}", baseColorFactor=(vc[0] * 255).astype(np.uint8),
                    metallicFactor=settings.default_metallic, roughnessFactor=settings.default_roughness)
        elif vis.kind == "face":
            fc = np.asarray(vis.face_colors, np.uint8)
            vals, counts = np.unique(fc, axis=0, return_counts=True)
            main = vals[counts.argmax()]
            mat = trimesh.visual.material.PBRMaterial(
                name=f"Color_{geom_name}", baseColorFactor=main,
                metallicFactor=settings.default_metallic, roughnessFactor=settings.default_roughness)

        mkey = id(mat)
        if mkey not in mat_cache:
            mat_cache[mkey] = _material_from_trimesh(mat, raw, images, cad, settings)
        material = mat_cache[mkey]
        if uvs is not None and not material.has_textures():
            uvs = None

        closed = None
        if cad:
            try:
                closed = bool(trimesh.Trimesh(pos, f, process=True, validate=False).is_watertight)
            except Exception:
                closed = None
        model.parts.append(Part(name=str(node_name), positions=pos, faces=f, material=material,
                                normals=normals, uvs=uvs, colors=colors, closed=closed))
    if skipped:
        model.notes.append(f"Skipped {skipped} non-surface object(s) (lines/points)")
    if not model.parts:
        raise LoadError("The file contains no triangle geometry")

    # Units / up axis for non-glTF meshes
    if z_up:
        for p in model.parts:
            p.positions = p.positions[:, [0, 2, 1]] * np.array([1, 1, -1])
            if p.normals is not None:
                p.normals = p.normals[:, [0, 2, 1]] * np.array([1, 1, -1])
    if unit_scale != 1.0:
        for p in model.parts:
            p.positions = p.positions * unit_scale
    return model
