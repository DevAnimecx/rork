"""Typography overlays rendered with Pillow (transparent RGBA PNGs).

Overlays are generated once per aspect ratio on the local machine (open-source
fonts bundled under assets/fonts) and then composited + animated by
rork/post.py both locally and in Colab.  The Colab bundle therefore never needs
fonts installed.
"""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from .feel import deep_merge
from .util import RorkError, write_json

# key -> (file, variation name for variable fonts)
FONT_FILES: dict[str, tuple[str, str | None]] = {
    "lato-light": ("Lato-Light.ttf", None),
    "lato-regular": ("Lato-Regular.ttf", None),
    "lato-bold": ("Lato-Bold.ttf", None),
    "cormorant-light": ("CormorantGaramond-Variable.ttf", "Light"),
    "cormorant-regular": ("CormorantGaramond-Variable.ttf", "Regular"),
    "cormorant-medium": ("CormorantGaramond-Variable.ttf", "Medium"),
    "cormorant-italic": ("CormorantGaramond-Italic-Variable.ttf", "Light Italic"),
}


class TitleError(RorkError):
    pass


def aspect_size(aspect: str, master_width: int = 1920, master_height: int = 1080) -> tuple[int, int]:
    if aspect == "16x9":
        return int(master_width), int(master_height)
    if aspect == "9x16":
        return int(master_height), int(master_width)
    raise TitleError(f"unsupported aspect '{aspect}'")


def parse_color(value: Any, alpha: float = 1.0) -> tuple[int, int, int, int]:
    if isinstance(value, (list, tuple)):
        r, g, b = [int(round(float(c))) for c in value[:3]]
        a = int(round(float(value[3] if len(value) > 3 else alpha) * 255)) if len(value) > 3 else int(round(alpha * 255))
        return r, g, b, a
    s = str(value or "#ffffff").strip()
    if s.startswith("#"):
        s = s[1:]
    if len(s) == 3:
        s = "".join(c * 2 for c in s)
    if len(s) == 6:
        s += "ff"
    if len(s) != 8:
        raise TitleError(f"bad colour '{value}'")
    r, g, b, a = (int(s[i : i + 2], 16) for i in (0, 2, 4, 6))
    return r, g, b, int(round(a * alpha))


def load_font(fonts_dir: Path, key: str, size: float) -> ImageFont.FreeTypeFont:
    if key not in FONT_FILES:
        raise TitleError(f"unknown font '{key}' (known: {', '.join(FONT_FILES)})")
    filename, variation = FONT_FILES[key]
    path = Path(fonts_dir) / filename
    if not path.exists():
        raise TitleError(f"font file missing: {path}")
    font = ImageFont.truetype(str(path), max(4, int(round(size))))
    if variation:
        try:
            font.set_variation_by_name(variation)
        except Exception:  # static fallback builds of Pillow/FreeType
            pass
    return font


def _ensure_dict(v: Any) -> dict:
    return v if isinstance(v, dict) else {}


def resolve_item(item: dict[str, Any], aspect: str, feel: dict[str, Any], frame_w: int, frame_h: int) -> dict[str, Any]:
    """Apply style defaults from the Feel preset and vertical overrides."""
    base = copy.deepcopy(item)
    style_name = base.pop("style", None)
    typo = feel.get("typography", {}) if isinstance(feel, dict) else {}
    if style_name and style_name in typo:
        base = deep_merge(_ensure_dict(typo[style_name]), base)
    vertical = base.pop("vertical", None)
    if aspect == "9x16" and isinstance(vertical, dict):
        base = deep_merge(base, vertical)
    kind = base.get("type", "text")
    if kind == "text":
        base.setdefault("font", "lato-light")
        base.setdefault("size", round(frame_h * 0.035))
        color = base.get("color", "#f2e9da")
        base["color_hex"] = color
        base["align"] = base.get("align", "center")
        base["x"] = float(base.get("x", 0.5))
        base["y"] = float(base.get("y", 0.5))
        base["size"] = float(base["size"])
        tracking = base.get("tracking")
        if tracking is None:
            tracking = base["size"] * float(base.get("tracking_em", 0.0))
        base["tracking"] = float(tracking)
    else:
        base.setdefault("color", feel.get("typography", {}).get("rule", {}).get("color", "#c9a15e"))
        base["color_hex"] = base["color"]
        base["x"] = float(base.get("x", 0.5))
        base["y"] = float(base.get("y", 0.5))
        base["length"] = float(base.get("length", 0.08))
        base["thickness"] = float(base.get("thickness", 2))
    base["start"] = float(base.get("start", 0.0))
    base["end"] = base.get("end")
    base["fade_in"] = float(base.get("fade_in", 0.5))
    base["fade_out"] = float(base.get("fade_out", 0.0))
    base["rise"] = float(base.get("rise", 0.0))
    return base


def _tracked_width(font: ImageFont.FreeTypeFont, text: str, tracking: float) -> float:
    if not text:
        return 0.0
    total = sum(font.getlength(ch) for ch in text)
    return total + tracking * max(0, len(text) - 1)


def render_text_png(item: dict[str, Any], feel: dict[str, Any], fonts_dir: Path, width: int, height: int, out_path: Path) -> Path:
    resolved = resolve_item(item, "16x9" if width >= height else "9x16", feel, width, height)
    backdrop = resolved.get("backdrop")
    if isinstance(backdrop, dict):
        import numpy as np

        edge = backdrop.get("edge", "bottom")
        extent = max(0.02, min(1.0, float(backdrop.get("extent", 0.32))))
        max_a = max(0.0, min(1.0, float(backdrop.get("alpha", 0.55))))
        bg = parse_color(backdrop.get("color", "#000000"))
        y = (np.arange(height, dtype=np.float32) + 0.5) / height
        if edge == "top":
            amt = np.clip((extent - y) / extent, 0.0, 1.0)
        else:
            amt = np.clip((y - (1.0 - extent)) / extent, 0.0, 1.0)
        amt = amt * amt * (3.0 - 2.0 * amt)
        grad = np.zeros((height, width, 4), dtype=np.uint8)
        grad[..., 0] = bg[0]
        grad[..., 1] = bg[1]
        grad[..., 2] = bg[2]
        grad[..., 3] = np.clip(amt * max_a * 255.0 + 0.5, 0, 255).astype(np.uint8)[:, None]
        img = Image.fromarray(grad, "RGBA")
    else:
        img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    font = load_font(fonts_dir, resolved["font"], resolved["size"])
    size = resolved["size"]
    tracking = resolved["tracking"]
    color = parse_color(resolved.get("color_hex", resolved.get("color", "#ffffff")))
    lines = str(resolved["text"]).split("\n")
    line_height = size * float(resolved.get("line_height", 1.22))
    anchor_x = resolved["x"] * width
    top_y = resolved["y"] * height
    align = resolved["align"]
    for li, line in enumerate(lines):
        line_w = _tracked_width(font, line, tracking)
        if align == "center":
            x = anchor_x - line_w / 2.0
        elif align == "right":
            x = anchor_x - line_w
        else:
            x = anchor_x
        y = top_y + li * line_height
        for ch in line:
            draw.text((x, y), ch, font=font, fill=color, anchor="la")
            x += font.getlength(ch) + tracking
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path, "PNG")
    return out_path


def render_line_png(item: dict[str, Any], feel: dict[str, Any], fonts_dir: Path, width: int, height: int, out_path: Path) -> Path:
    resolved = resolve_item(item, "16x9" if width >= height else "9x16", feel, width, height)
    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    color = parse_color(resolved.get("color_hex", resolved.get("color", "#c9a15e")), alpha=float(resolved.get("opacity", 0.9)))
    length_px = resolved["length"] * width
    thickness = resolved["thickness"]
    cx = resolved["x"] * width
    cy = resolved["y"] * height
    x0, x1 = cx - length_px / 2.0, cx + length_px / 2.0
    y0, y1 = cy - thickness / 2.0, cy + thickness / 2.0
    radius = max(0.0, thickness / 2.0)
    draw.rounded_rectangle([x0, y0, x1, y1], radius=radius, fill=color)
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path, "PNG")
    return out_path


def build_titles(project, out_dir: Path | None = None) -> dict[str, Any]:
    """Render overlays for every aspect/shot/title and return the manifest.

    Output layout::

        <out_dir>/<aspect>/<shot>__<title_id>.png
        <out_dir>/manifest.json
    """
    out_root = Path(out_dir) if out_dir else (project.build_dir / "titles")
    fonts_dir = project.config.fonts_dir
    manifest: dict[str, Any] = {"version": 1, "fps": project.fps, "aspects": {}}
    for aspect in project.aspects:
        width, height = aspect_size(aspect, project.width, project.height)
        shots_manifest: dict[str, list[dict[str, Any]]] = {}
        for shot in project.shots:
            sid = shot["id"]
            entries: list[dict[str, Any]] = []
            shot_duration = int(shot["frames"]) / project.fps
            for item in shot.get("titles", []) or []:
                resolved = resolve_item(item, aspect, project.feel, width, height)
                if resolved.get("visible") is False:
                    continue
                kind = resolved.get("type", "text")
                rel = f"{aspect}/{sid}__{resolved['id']}.png"
                out_path = out_root / rel
                if kind == "text":
                    render_text_png(resolved, project.feel, fonts_dir, width, height, out_path)
                else:
                    render_line_png(resolved, project.feel, fonts_dir, width, height, out_path)
                entries.append(
                    {
                        "id": resolved["id"],
                        "file": rel,
                        "type": kind,
                        "start": round(resolved["start"], 4),
                        "end": round(float(resolved["end"]) if resolved.get("end") is not None else shot_duration, 4),
                        "fade_in": round(resolved["fade_in"], 4),
                        "fade_out": round(resolved["fade_out"], 4),
                        "rise": round(resolved["rise"], 2),
                    }
                )
            shots_manifest[sid] = entries
        manifest["aspects"][aspect] = {"width": width, "height": height, "shots": shots_manifest}
    write_json(out_root / "manifest.json", manifest)
    return manifest
