"""Minimal, clean GLB writer: core glTF 2.0 only, no extensions, PNG/JPG textures."""
from __future__ import annotations

import json
import struct

import numpy as np

from . import __version__

FLOAT, U16, U32 = 5126, 5123, 5125
ARRAY_BUFFER, ELEMENT_ARRAY_BUFFER = 34962, 34963


class _Builder:
    def __init__(self):
        self.bin = bytearray()
        self.views, self.accessors = [], []

    def _align(self):
        while len(self.bin) % 4:
            self.bin.append(0)

    def view(self, data: bytes, target=None) -> int:
        self._align()
        v = {"buffer": 0, "byteOffset": len(self.bin), "byteLength": len(data)}
        if target:
            v["target"] = target
        self.bin += data
        self.views.append(v)
        return len(self.views) - 1

    def accessor(self, arr: np.ndarray, kind: str, comp: int, target, minmax=False) -> int:
        bv = self.view(arr.tobytes(), target)
        a = {"bufferView": bv, "componentType": comp, "count": int(arr.shape[0]), "type": kind}
        if minmax:
            a["min"] = arr.min(0).astype(float).tolist()
            a["max"] = arr.max(0).astype(float).tolist()
        self.accessors.append(a)
        return len(self.accessors) - 1


def write_glb(path: str, parts, name: str, encoded_textures: dict) -> None:
    b = _Builder()
    materials, mat_index = [], {}
    images, textures, tex_index = [], [], {}

    def tex(img):
        if img is None:
            return None
        k = id(img)
        if k not in tex_index:
            data, mime, _ = encoded_textures[k]
            images.append({"bufferView": b.view(data), "mimeType": mime})
            textures.append({"sampler": 0, "source": len(images) - 1})
            tex_index[k] = len(textures) - 1
        return tex_index[k]

    def material(m):
        k = id(m)
        if k in mat_index:
            return mat_index[k]
        pbr = {"baseColorFactor": [float(np.clip(c, 0, 1)) for c in m.base_color],
               "metallicFactor": float(np.clip(m.metallic, 0, 1)),
               "roughnessFactor": float(np.clip(m.roughness, 0, 1))}
        out = {"name": m.name, "pbrMetallicRoughness": pbr}
        t = tex(m.base_color_tex)
        if t is not None:
            pbr["baseColorTexture"] = {"index": t}
        t = tex(m.mr_tex)
        if t is not None:
            pbr["metallicRoughnessTexture"] = {"index": t}
        t = tex(m.normal_tex)
        if t is not None:
            out["normalTexture"] = {"index": t}
        t = tex(m.occlusion_tex)
        if t is not None:
            out["occlusionTexture"] = {"index": t}
        t = tex(m.emissive_tex)
        if t is not None:
            out["emissiveTexture"] = {"index": t}
        if any(e > 0 for e in m.emissive):
            out["emissiveFactor"] = [float(np.clip(e, 0, 1)) for e in m.emissive]
        if m.alpha_mode in ("MASK", "BLEND"):
            out["alphaMode"] = m.alpha_mode
            if m.alpha_mode == "MASK":
                out["alphaCutoff"] = float(m.alpha_cutoff)
        if m.double_sided:
            out["doubleSided"] = True
        materials.append(out)
        mat_index[k] = len(materials) - 1
        return mat_index[k]

    meshes, nodes = [], [{"name": name, "children": []}]
    for p in parts:
        attrs = {"POSITION": b.accessor(np.ascontiguousarray(p.positions, np.float32), "VEC3", FLOAT,
                                        ARRAY_BUFFER, minmax=True)}
        if p.normals is not None:
            n = np.asarray(p.normals, np.float32)
            ln = np.linalg.norm(n, axis=1, keepdims=True)
            n = np.where(ln > 1e-12, n / np.where(ln > 0, ln, 1), np.array([0, 1, 0], np.float32))
            attrs["NORMAL"] = b.accessor(np.ascontiguousarray(n, np.float32), "VEC3", FLOAT, ARRAY_BUFFER)
        if p.uvs is not None:
            attrs["TEXCOORD_0"] = b.accessor(np.ascontiguousarray(p.uvs, np.float32), "VEC2", FLOAT,
                                             ARRAY_BUFFER)
        if p.colors is not None:
            attrs["COLOR_0"] = b.accessor(np.ascontiguousarray(np.clip(p.colors, 0, 1), np.float32),
                                          "VEC4", FLOAT, ARRAY_BUFFER)
        idx = p.faces.ravel()
        if len(p.positions) < 65535:
            ia = b.accessor(np.ascontiguousarray(idx, np.uint16), "SCALAR", U16, ELEMENT_ARRAY_BUFFER)
        else:
            ia = b.accessor(np.ascontiguousarray(idx, np.uint32), "SCALAR", U32, ELEMENT_ARRAY_BUFFER)
        prim = {"attributes": attrs, "indices": ia, "material": material(p.material), "mode": 4}
        meshes.append({"name": p.name, "primitives": [prim]})
        nodes.append({"name": p.name, "mesh": len(meshes) - 1})
        nodes[0]["children"].append(len(nodes) - 1)

    b._align()
    js = {
        "asset": {"version": "2.0", "generator": f"Situs Asset Tool {__version__}"},
        "scene": 0,
        "scenes": [{"name": name, "nodes": [0]}],
        "nodes": nodes, "meshes": meshes, "materials": materials,
        "accessors": b.accessors, "bufferViews": b.views,
        "buffers": [{"byteLength": len(b.bin)}],
    }
    if textures:
        js["textures"] = textures
        js["images"] = images
        js["samplers"] = [{"magFilter": 9729, "minFilter": 9987, "wrapS": 10497, "wrapT": 10497}]
    jb = json.dumps(js, separators=(",", ":")).encode("utf-8")
    jb += b" " * ((4 - len(jb) % 4) % 4)
    total = 12 + 8 + len(jb) + 8 + len(b.bin)
    with open(path, "wb") as f:
        f.write(struct.pack("<4sII", b"glTF", 2, total))
        f.write(struct.pack("<II", len(jb), 0x4E4F534A)); f.write(jb)
        f.write(struct.pack("<II", len(b.bin), 0x004E4942)); f.write(bytes(b.bin))
