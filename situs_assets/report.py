"""Result reports and Situs compatibility checks."""
from __future__ import annotations

import json
from dataclasses import dataclass, field

from .gltf_inspect import GltfStats
from .settings import SitusLimits

OK, WARN, FAIL = "ok", "warning", "error"
_RANK = {OK: 0, WARN: 1, FAIL: 2}


@dataclass
class Check:
    level: str
    message: str

    def to_dict(self):
        return {"level": self.level, "message": self.message}


def check_stats(st: GltfStats, lim: SitusLimits) -> list[Check]:
    """Compare a GLB's stats with what runs well on the headsets."""
    out: list[Check] = []

    def add(level, msg):
        out.append(Check(level, msg))

    # Triangles
    if st.triangles > lim.max_triangles:
        add(FAIL, f"{st.triangles:,} triangles – above the {lim.max_triangles:,} per-model budget")
    elif st.triangles > lim.warn_triangles:
        add(WARN, f"{st.triangles:,} triangles – OK alone, but leaves little room in a 0.5–1M scene")
    else:
        add(OK, f"{st.triangles:,} triangles")

    # Draw calls
    if st.draw_calls > lim.max_draw_calls:
        add(FAIL, f"{st.draw_calls} meshes/primitives – too many draw calls (CPU bottleneck)")
    elif st.draw_calls > lim.warn_draw_calls:
        add(WARN, f"{st.draw_calls} meshes/primitives – consider merging by material")
    else:
        add(OK, f"{st.draw_calls} mesh primitive(s)")

    # Materials
    if st.materials > lim.max_materials:
        add(FAIL, f"{st.materials} materials – too many")
    elif st.materials > lim.warn_materials:
        add(WARN, f"{st.materials} materials – fewer is better")
    else:
        add(OK, f"{st.materials} material(s)")

    # Textures
    fmts = {i["format"] for i in st.images}
    bad_fmts = fmts - {"PNG", "JPEG"}
    if bad_fmts:
        add(FAIL, f"Unsupported texture format(s): {', '.join(sorted(bad_fmts))} (only PNG/JPG load)")
    if st.max_texture_px > lim.max_texture_px:
        add(WARN, f"Texture up to {st.max_texture_px} px – above {lim.max_texture_px} px")
    if st.texture_mem_mb > lim.max_texture_mem_mb:
        add(FAIL, f"~{st.texture_mem_mb:.0f} MB texture memory – too much for the headset")
    elif st.texture_mem_mb > lim.warn_texture_mem_mb:
        add(WARN, f"~{st.texture_mem_mb:.0f} MB texture memory")
    elif st.images:
        add(OK, f"{len(st.images)} texture(s), ~{st.texture_mem_mb:.0f} MB GPU memory")
    else:
        add(OK, "No textures")

    # Extensions
    breaking = [e for e in st.extensions_used + st.extensions_required if e in lim.breaking_extensions]
    if breaking:
        add(FAIL, f"Needs {', '.join(sorted(set(breaking)))} – Situs cannot load this")
    ignored = [e for e in st.extensions_used
               if e not in lim.breaking_extensions and e not in lim.supported_extensions]
    if "KHR_materials_transmission" in ignored:
        add(WARN, "Uses transmission (glass) – only partly supported")
        ignored.remove("KHR_materials_transmission")
    if ignored:
        add(WARN, f"Extensions that will be ignored: {', '.join(sorted(set(ignored)))}")
    if st.non_triangle_primitives:
        add(WARN, f"{st.non_triangle_primitives} line/point primitive(s) – not shown as surfaces")

    # Scale
    if st.size_m:
        longest = max(st.size_m)
        dims = " × ".join(f"{d:.3f}" for d in st.size_m)
        if longest < lim.min_size_m:
            add(WARN, f"Size {dims} m – very small, check units")
        elif longest > lim.max_size_m:
            add(WARN, f"Size {dims} m – very large, units may be mm/cm instead of m")
        else:
            add(OK, f"Size {dims} m (W × H × D)")
    return out


def overall(checks: list[Check]) -> str:
    level = OK
    for c in checks:
        if _RANK[c.level] > _RANK[level]:
            level = c.level
    return level


@dataclass
class Report:
    input_path: str
    output_path: str | None = None
    status: str = OK                       # ok | warning | error
    error: str | None = None
    before: dict | None = None
    after: dict | None = None
    checks: list = field(default_factory=list)   # list[Check]
    notes: list = field(default_factory=list)    # what the pipeline did
    seconds: float = 0.0

    def to_dict(self):
        return {
            "input": self.input_path, "output": self.output_path, "status": self.status,
            "error": self.error, "before": self.before, "after": self.after,
            "checks": [c.to_dict() for c in self.checks], "notes": self.notes,
            "seconds": round(self.seconds, 2),
        }

    @classmethod
    def from_dict(cls, d):
        r = cls(input_path=d["input"], output_path=d.get("output"), status=d.get("status", OK),
                error=d.get("error"), before=d.get("before"), after=d.get("after"),
                notes=d.get("notes", []), seconds=d.get("seconds", 0.0))
        r.checks = [Check(c["level"], c["message"]) for c in d.get("checks", [])]
        return r

    def to_json(self):
        return json.dumps(self.to_dict(), indent=2)

    def summary_lines(self) -> list[str]:
        sym = {OK: "✓", WARN: "!", FAIL: "✗"}
        lines = []
        if self.error:
            lines.append(f"✗ ERROR: {self.error}")
        if self.before and self.after:
            b, a = self.before, self.after
            lines.append(f"Triangles  {b['triangles']:>10,} → {a['triangles']:,}")
            lines.append(f"Draw calls {b['draw_calls']:>10,} → {a['draw_calls']:,}")
            lines.append(f"Materials  {b['materials']:>10,} → {a['materials']:,}")
        for c in self.checks:
            lines.append(f"{sym[c.level]} {c.message}")
        for n in self.notes:
            lines.append(f"  · {n}")
        return lines
