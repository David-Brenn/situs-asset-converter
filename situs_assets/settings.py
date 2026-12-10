"""Conversion settings and the Situs headset limits they are checked against."""
from __future__ import annotations

from dataclasses import dataclass, asdict, field, fields


@dataclass
class SitusLimits:
    """Limits measured on the VIVE Focus Vision / Focus 3 (see README)."""
    max_triangles: int = 500_000          # per model; 1.9M was 82 % over frame budget
    warn_triangles: int = 300_000         # leave room for the rest of the scene (0.5–1M total)
    max_draw_calls: int = 64              # meshes x materials after load
    warn_draw_calls: int = 16
    max_materials: int = 32
    warn_materials: int = 8
    max_texture_px: int = 2048
    warn_texture_mem_mb: float = 64.0     # estimated GPU memory incl. mipmaps
    max_texture_mem_mb: float = 160.0
    min_size_m: float = 0.01              # smaller -> probably wrong units
    max_size_m: float = 50.0              # larger  -> probably mm read as m
    # Extensions that glTFast in Situs loads without extra packages
    supported_extensions: tuple = ("KHR_materials_emissive_strength", "KHR_texture_transform",
                                   "KHR_materials_unlit", "KHR_mesh_quantization")
    # Extensions that make the file fail to load (missing packages / unsupported)
    breaking_extensions: tuple = ("EXT_texture_webp", "KHR_texture_basisu", "KHR_draco_mesh_compression",
                                  "EXT_meshopt_compression")


@dataclass
class Settings:
    target_triangles: int = 250_000       # decimate to this if above
    max_texture_size: int = 2048          # textures are downscaled to this (px, longest side)
    jpeg_quality: int = 90                # opaque textures -> JPEG, alpha -> PNG
    tessellation: str = "medium"          # CAD: coarse | medium | fine
    cad_up_axis: str = "z"                # CAD up axis: z (most CAD) or y
    mesh_up_axis: str = "auto"            # GLB/OBJ/STL up axis: auto (STL/PLY/3MF z, others y) | y | z
    mesh_unit: str = "auto"               # GLB/OBJ/STL unit: auto | m | cm | mm | in
    merge_by_material: bool = True        # one mesh per material
    remove_duplicates: bool = True        # drop doubled triangles / parts (z-fighting)
    pivot_bottom_center: bool = True      # bake pivot to bottom centre (like Situs does)
    fit_size_m: float = 0.0               # >0: scale so the longest side has this size
    color_mode: str = "keep"              # keep | auto (palette per part) | mono
    crease_angle_deg: float = 40.0        # hard edges above this angle after re-meshing
    dxf_extrude_m: float = 0.0            # 2D DXF: extrusion height of closed shapes in m (0 = auto)
    dxf_line_radius_m: float = 0.0        # 2D DXF: tube radius of open lines in m (0 = auto)
    default_roughness: float = 0.6
    default_metallic: float = 0.0
    write_report: bool = False            # write <name>.report.json next to the GLB
    limits: SitusLimits = field(default_factory=SitusLimits)

    def to_dict(self) -> dict:
        d = asdict(self)
        d.pop("limits", None)
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Settings":
        names = {f.name for f in fields(cls)} - {"limits"}
        return cls(**{k: v for k, v in d.items() if k in names})


PRESETS = {
    # name: (target triangles, max texture)
    "Standard (250k tris, 2048 px)": dict(target_triangles=250_000, max_texture_size=2048),
    "Light (80k tris, 1024 px)":     dict(target_triangles=80_000, max_texture_size=1024),
    "Hero (500k tris, 2048 px)":     dict(target_triangles=500_000, max_texture_size=2048),
    "Tiny prop (20k tris, 512 px)":  dict(target_triangles=20_000, max_texture_size=512),
}

UNIT_SCALE = {"m": 1.0, "cm": 0.01, "mm": 0.001, "in": 0.0254, "ft": 0.3048}
