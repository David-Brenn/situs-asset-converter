"""Edge-case inputs: WebP-textured GLB, Draco-flagged GLB, STL in mm, broken STEP."""
import io, json, struct, sys, os
import numpy as np, trimesh
from PIL import Image
sys.path.insert(0, ".")
from situs_assets.gltf_inspect import read_gltf

def write_glb(path, js, b):
    jb = json.dumps(js).encode(); jb += b" " * ((4 - len(jb) % 4) % 4)
    b = bytes(b) + b"\0" * ((4 - len(b) % 4) % 4)
    with open(path, "wb") as f:
        f.write(struct.pack("<4sII", b"glTF", 2, 28 + len(jb) + len(b)))
        f.write(struct.pack("<II", len(jb), 0x4E4F534A) + jb + struct.pack("<II", len(b), 0x004E4942) + b)

def webp_glb(src, dst):
    js, b = read_gltf(src); b = bytearray(b)
    img = js["images"][0]; bv = js["bufferViews"][img["bufferView"]]
    o = bv.get("byteOffset", 0); raw = bytes(b[o:o + bv["byteLength"]])
    buf = io.BytesIO(); Image.open(io.BytesIO(raw)).save(buf, "WEBP", quality=80); data = buf.getvalue()
    while len(b) % 4: b.append(0)
    js["bufferViews"].append({"buffer": 0, "byteOffset": len(b), "byteLength": len(data)}); b += data
    js["images"][0] = {"bufferView": len(js["bufferViews"]) - 1, "mimeType": "image/webp"}
    for t in js["textures"]:
        t.pop("source", None); t["extensions"] = {"EXT_texture_webp": {"source": 0}}
    js["extensionsUsed"] = ["EXT_texture_webp"]; js["extensionsRequired"] = ["EXT_texture_webp"]
    js["buffers"][0]["byteLength"] = len(b)
    write_glb(dst, js, b)

def draco_flag(src, dst):
    js, b = read_gltf(src)
    js["extensionsUsed"] = ["KHR_draco_mesh_compression"]; js["extensionsRequired"] = ["KHR_draco_mesh_compression"]
    write_glb(dst, js, b)

if __name__ == "__main__":
    os.makedirs("samples/edge", exist_ok=True)
    webp_glb("/tmp/out/tex_40k.glb", "samples/edge/webp_textured.glb")
    draco_flag("/tmp/out/tex_5k.glb", "samples/edge/draco_flagged.glb")
    m = trimesh.creation.annulus(r_min=40, r_max=60, height=200, sections=256)  # mm, Z-up
    m.export("samples/edge/pipe_mm.stl")
    open("samples/edge/broken.step", "w").write("ISO-10303-21;\nHEADER;\nthis is not valid\n")
    open("samples/edge/empty.glb", "wb").write(b"")
    print("ok")
