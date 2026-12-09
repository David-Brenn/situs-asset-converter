"""Generate a heavy textured GLB (600k+ tris, 4096 px texture, 300 separate meshes)."""
import sys, numpy as np, trimesh
from PIL import Image, ImageDraw

def checker(n=4096, alpha=False):
    img = Image.new("RGBA" if alpha else "RGB", (n, n), (230, 230, 230))
    d = ImageDraw.Draw(img)
    s = n // 16
    for i in range(16):
        for j in range(16):
            if (i + j) % 2:
                d.rectangle([i * s, j * s, (i + 1) * s, (j + 1) * s], fill=(40, 90, 200))
    return img

def build(path):
    sc = trimesh.Scene()
    sph = trimesh.creation.uv_sphere(radius=0.5, count=[400, 800])   # ~640k tris
    uv = np.c_[(np.arctan2(sph.vertices[:, 1], sph.vertices[:, 0]) / (2 * np.pi)) + 0.5,
               np.arccos(np.clip(sph.vertices[:, 2] / 0.5, -1, 1)) / np.pi]
    mat = trimesh.visual.material.PBRMaterial(name="Checker", baseColorTexture=checker(),
                                              metallicFactor=0.0, roughnessFactor=0.5)
    sph.visual = trimesh.visual.TextureVisuals(uv=uv, material=mat)
    sph.apply_translation([0, 0, 1.0])
    sc.add_geometry(sph, geom_name="Globe")
    boxmat = trimesh.visual.material.PBRMaterial(name="Steel", baseColorFactor=[150, 150, 160, 255],
                                                 metallicFactor=0.8, roughnessFactor=0.3)
    for i in range(300):
        b = trimesh.creation.box([0.05, 0.05, 0.05])
        b.visual = trimesh.visual.TextureVisuals(material=boxmat)
        b.apply_translation([(i % 20) * 0.08 - 0.8, (i // 20) * 0.08 - 0.6, 0.0])
        sc.add_geometry(b, geom_name=f"Box_{i}")
    sc.export(path)
    print("wrote", path)

if __name__ == "__main__":
    build(sys.argv[1] if len(sys.argv) > 1 else "samples/heavy_textured.glb")
