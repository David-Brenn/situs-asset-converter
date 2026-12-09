"""Quick software preview of a GLB (uses vertex normals + base colours) -> PNG."""
import sys, numpy as np, json, struct
import matplotlib; matplotlib.use("Agg")
import matplotlib.pyplot as plt
from mpl_toolkits.mplot3d.art3d import Poly3DCollection
sys.path.insert(0, ".")
from situs_assets.gltf_inspect import read_gltf

def acc(js, bin_, i):
    a = js["accessors"][i]; bv = js["bufferViews"][a["bufferView"]]
    dt = {5126: np.float32, 5123: np.uint16, 5125: np.uint32}[a["componentType"]]
    n = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}[a["type"]]
    o = bv.get("byteOffset", 0) + a.get("byteOffset", 0)
    return np.frombuffer(bin_, dt, a["count"] * n, o).reshape(-1, n) if n > 1 else np.frombuffer(bin_, dt, a["count"], o)

def render(paths, out, titles=None, elev=25, azim=-60):
    fig = plt.figure(figsize=(6 * len(paths), 6))
    for k, path in enumerate(paths):
        js, b = read_gltf(path)
        ax = fig.add_subplot(1, len(paths), k + 1, projection="3d")
        polys, cols = [], []
        L = np.array([0.4, 0.8, 0.45]); L /= np.linalg.norm(L)
        for node in js["nodes"]:
            if "mesh" not in node: continue
            for pr in js["meshes"][node["mesh"]]["primitives"]:
                P = acc(js, b, pr["attributes"]["POSITION"]).astype(float)
                F = acc(js, b, pr["indices"]).reshape(-1, 3)
                mat = js["materials"][pr["material"]] if "material" in pr else {}
                bc = np.array(mat.get("pbrMetallicRoughness", {}).get("baseColorFactor", [0.8]*4))[:3] ** (1/2.2)
                tex = mat.get("pbrMetallicRoughness", {}).get("baseColorTexture")
                fc = None
                if tex is not None and "TEXCOORD_0" in pr["attributes"]:
                    from PIL import Image; import io
                    img = js["images"][js["textures"][tex["index"]]["source"]]
                    bv = js["bufferViews"][img["bufferView"]]
                    im = np.asarray(Image.open(io.BytesIO(b[bv.get("byteOffset",0):bv.get("byteOffset",0)+bv["byteLength"]])).convert("RGB"))/255.0
                    UV = acc(js, b, pr["attributes"]["TEXCOORD_0"]).astype(float)[F].mean(1) % 1.0
                    fc = im[(UV[:,1]*(im.shape[0]-1)).astype(int), (UV[:,0]*(im.shape[1]-1)).astype(int)]
                if "NORMAL" in pr["attributes"]:
                    N = acc(js, b, pr["attributes"]["NORMAL"]).astype(float)
                    fn = N[F].mean(1)
                else:
                    fn = np.cross(P[F[:,1]]-P[F[:,0]], P[F[:,2]]-P[F[:,0]])
                fn /= np.linalg.norm(fn, axis=1, keepdims=True) + 1e-12
                sh = 0.35 + 0.65 * np.clip(fn @ L, 0, 1)
                # glTF Y-up -> matplotlib Z-up
                polys.append(P[F][:, :, [0, 2, 1]] * np.array([1, -1, 1]))
                cols.append(np.clip(sh[:, None] * (fc if fc is not None else bc[None, :]), 0, 1))
        V = np.concatenate(polys); C = np.concatenate(cols)
        ax.add_collection3d(Poly3DCollection(V, facecolors=C, linewidths=0))
        lo, hi = V.reshape(-1, 3).min(0), V.reshape(-1, 3).max(0); c = (lo + hi) / 2; r = (hi - lo).max() / 2
        ax.set_xlim(c[0]-r, c[0]+r); ax.set_ylim(c[1]-r, c[1]+r); ax.set_zlim(c[2]-r, c[2]+r)
        ax.view_init(elev, azim); ax.set_axis_off()
        ax.set_title(titles[k] if titles else f"{path.split('/')[-1]}  ({len(V):,} tris)")
    plt.tight_layout(); plt.savefig(out, dpi=90)

if __name__ == "__main__":
    render(sys.argv[2:], sys.argv[1])
