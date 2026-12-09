"""Fast, JSON-level inspection of GLB / glTF files.

Works without decoding geometry, so it also reports on files that Situs could
not load (Draco, meshopt, KTX2, WebP …).
"""
from __future__ import annotations

import base64
import io
import json
import os
import struct
from dataclasses import dataclass, field

import numpy as np

_COMPONENTS = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}


class GltfParseError(RuntimeError):
    pass


def read_gltf(path: str) -> tuple[dict, bytes | None]:
    """Return (json, binary chunk) for .glb or .gltf."""
    with open(path, "rb") as f:
        data = f.read()
    if not data.strip():
        raise GltfParseError("The file is empty")
    if data[:4] == b"glTF":
        if len(data) < 20:
            raise GltfParseError("Truncated GLB file")
        _, version, length = struct.unpack_from("<4sII", data, 0)
        if version != 2:
            raise GltfParseError(f"glTF version {version} is not supported (need 2.0)")
        off = 12
        js, binchunk = None, None
        while off + 8 <= min(length, len(data)):
            clen, ctype = struct.unpack_from("<II", data, off)
            chunk = data[off + 8: off + 8 + clen]
            if ctype == 0x4E4F534A:
                js = json.loads(chunk.decode("utf-8"))
            elif ctype == 0x004E4942:
                binchunk = chunk
            off += 8 + clen
        if js is None:
            raise GltfParseError("GLB has no JSON chunk")
        return js, binchunk
    try:
        return json.loads(data.decode("utf-8")), None
    except Exception as e:
        raise GltfParseError("Not a valid glTF/GLB file") from e


def _node_matrix(node: dict) -> np.ndarray:
    if "matrix" in node:
        return np.array(node["matrix"], dtype=float).reshape(4, 4).T
    m = np.eye(4)
    t = node.get("translation", [0, 0, 0])
    r = node.get("rotation", [0, 0, 0, 1])
    s = node.get("scale", [1, 1, 1])
    x, y, z, w = r
    rot = np.array([
        [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
        [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
        [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
    ])
    m[:3, :3] = rot * np.array(s)[None, :]
    m[:3, 3] = t
    return m


def _image_bytes(js, binchunk, img, base_dir):
    if "bufferView" in img:
        bv = js["bufferViews"][img["bufferView"]]
        buf = js["buffers"][bv.get("buffer", 0)]
        if binchunk is not None and "uri" not in buf:
            o = bv.get("byteOffset", 0)
            return binchunk[o:o + bv["byteLength"]]
        if "uri" in buf and base_dir:
            raw = _uri_bytes(buf["uri"], base_dir)
            o = bv.get("byteOffset", 0)
            return raw[o:o + bv["byteLength"]] if raw else None
        return None
    if "uri" in img:
        return _uri_bytes(img["uri"], base_dir)
    return None


def _uri_bytes(uri, base_dir):
    if uri.startswith("data:"):
        try:
            return base64.b64decode(uri.split(",", 1)[1])
        except Exception:
            return None
    p = os.path.join(base_dir or "", uri)
    if os.path.isfile(p):
        with open(p, "rb") as f:
            return f.read()
    return None


def _sniff_image(raw: bytes | None, mime: str | None):
    fmt = (mime or "").split("/")[-1].upper() or "?"
    if raw:
        if raw[:8] == b"\x89PNG\r\n\x1a\n":
            fmt = "PNG"
        elif raw[:3] == b"\xff\xd8\xff":
            fmt = "JPEG"
        elif raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
            fmt = "WEBP"
        elif raw[:12] == b"\xabKTX 20\xbb\r\n\x1a\n":
            fmt = "KTX2"
        try:
            from PIL import Image
            with Image.open(io.BytesIO(raw)) as im:
                return fmt, im.size
        except Exception:
            return fmt, None
    return fmt, None


@dataclass
class GltfStats:
    triangles: int = 0
    vertices: int = 0
    draw_calls: int = 0           # primitive instances
    mesh_nodes: int = 0
    meshes: int = 0
    materials: int = 0
    images: list = field(default_factory=list)   # dicts: name, format, size
    texture_mem_mb: float = 0.0
    max_texture_px: int = 0
    extensions_used: list = field(default_factory=list)
    extensions_required: list = field(default_factory=list)
    material_extensions: dict = field(default_factory=dict)  # ext -> count
    blend_materials: int = 0
    bounds_min: list | None = None
    bounds_max: list | None = None
    size_m: list | None = None
    non_triangle_primitives: int = 0
    file_size_mb: float = 0.0

    def to_dict(self):
        return dict(self.__dict__)


def inspect_gltf(path: str) -> GltfStats:
    js, binchunk = read_gltf(path)
    base_dir = os.path.dirname(os.path.abspath(path))
    st = GltfStats()
    st.file_size_mb = os.path.getsize(path) / 1e6
    st.extensions_used = list(js.get("extensionsUsed", []))
    st.extensions_required = list(js.get("extensionsRequired", []))
    accessors = js.get("accessors", [])
    meshes = js.get("meshes", [])
    nodes = js.get("nodes", [])
    st.meshes = len(meshes)

    # --- walk the default scene
    scenes = js.get("scenes", [])
    scene_idx = js.get("scene", 0)
    roots = scenes[scene_idx]["nodes"] if scenes and scene_idx < len(scenes) else \
        [i for i in range(len(nodes)) if not any(i in n.get("children", []) for n in nodes)]
    used_materials = set()
    lo = np.full(3, np.inf)
    hi = np.full(3, -np.inf)
    stack = [(r, np.eye(4)) for r in roots]
    seen = 0
    while stack:
        ni, parent = stack.pop()
        seen += 1
        if seen > 1_000_000 or ni >= len(nodes):
            break
        node = nodes[ni]
        world = parent @ _node_matrix(node)
        if "mesh" in node and node["mesh"] < len(meshes):
            st.mesh_nodes += 1
            for prim in meshes[node["mesh"]].get("primitives", []):
                mode = prim.get("mode", 4)
                st.draw_calls += 1
                used_materials.add(prim.get("material", -1))  # -1 = glTF default material
                pos = prim.get("attributes", {}).get("POSITION")
                if pos is None or pos >= len(accessors):
                    continue
                pacc = accessors[pos]
                st.vertices += pacc.get("count", 0)
                n = accessors[prim["indices"]]["count"] if "indices" in prim else pacc.get("count", 0)
                if mode == 4:
                    st.triangles += n // 3
                elif mode in (5, 6):
                    st.triangles += max(n - 2, 0)
                else:
                    st.non_triangle_primitives += 1
                if "min" in pacc and "max" in pacc:
                    mn, mx = np.array(pacc["min"][:3], float), np.array(pacc["max"][:3], float)
                    corners = np.array([[x, y, z, 1] for x in (mn[0], mx[0])
                                        for y in (mn[1], mx[1]) for z in (mn[2], mx[2])])
                    wc = (world @ corners.T).T[:, :3]
                    lo = np.minimum(lo, wc.min(0)); hi = np.maximum(hi, wc.max(0))
        for c in node.get("children", []):
            stack.append((c, world))
    if np.all(np.isfinite(lo)):
        st.bounds_min, st.bounds_max = lo.tolist(), hi.tolist()
        st.size_m = (hi - lo).tolist()

    mats = js.get("materials", [])
    st.materials = len(used_materials)
    for mi in used_materials:
        if mi < 0 or mi >= len(mats):
            continue
        m = mats[mi]
        if m.get("alphaMode") == "BLEND":
            st.blend_materials += 1
        for ext in m.get("extensions", {}):
            st.material_extensions[ext] = st.material_extensions.get(ext, 0) + 1

    # --- textures / images
    textures = js.get("textures", [])
    images = js.get("images", [])
    used_images = set()
    for t in textures:
        src = t.get("source")
        ext = t.get("extensions", {})
        for k in ("EXT_texture_webp", "KHR_texture_basisu", "MSFT_texture_dds"):
            if k in ext and "source" in ext[k]:
                src = ext[k]["source"] if src is None else src
                used_images.add(ext[k]["source"])
        if src is not None:
            used_images.add(src)
    mem = 0.0
    for ii in sorted(used_images):
        if ii >= len(images):
            continue
        img = images[ii]
        raw = _image_bytes(js, binchunk, img, base_dir)
        fmt, size = _sniff_image(raw, img.get("mimeType"))
        st.images.append({"name": img.get("name") or f"image_{ii}", "format": fmt,
                          "size": list(size) if size else None})
        if size:
            st.max_texture_px = max(st.max_texture_px, max(size))
            mem += size[0] * size[1] * 4 * 4 / 3
    st.texture_mem_mb = mem / 1e6
    return st
