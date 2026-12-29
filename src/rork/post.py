"""Finishing / post-processing for Rork renders (NumPy + Pillow).

Takes clean Blender Cycles plates and produces graded frames:

    plate -> (9:16 centre crop + upscale) -> split-tone grade -> bloom
          -> vignette -> bottom scrim -> film grain -> fades -> titles

The module is imported both by the local pipeline and by the Colab job runner,
so it must only depend on stdlib + numpy + Pillow.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Callable, Iterable

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

LUMA = (0.2126, 0.7152, 0.0722)


# --------------------------------------------------------------------------- #
# math helpers
# --------------------------------------------------------------------------- #
def _smoothstep(x: Any) -> Any:
    x = min(1.0, max(0.0, float(x))) if isinstance(x, (int, float)) else np.clip(x, 0.0, 1.0)
    if isinstance(x, float):
        return x * x * (3.0 - 2.0 * x)
    return x * x * (3.0 - 2.0 * x)


def _ease_out_cubic(x: float) -> float:
    x = min(1.0, max(0.0, x))
    return 1.0 - (1.0 - x) ** 3


def _blur_float(arr: np.ndarray, radius: float) -> np.ndarray:
    """Gaussian blur a float RGB array in [0,1] via Pillow (fast, 8-bit path)."""
    if radius <= 0.05:
        return arr
    u8 = np.clip(arr * 255.0 + 0.5, 0, 255).astype(np.uint8)
    img = Image.fromarray(u8, "RGB").filter(ImageFilter.GaussianBlur(radius=float(radius)))
    return np.asarray(img, dtype=np.float32) / 255.0


def _resize_long(arr: np.ndarray, target_h: int, target_w: int) -> np.ndarray:
    if arr.shape[0] == target_h and arr.shape[1] == target_w:
        return arr
    u8 = np.clip(arr * 255.0 + 0.5, 0, 255).astype(np.uint8)
    img = Image.fromarray(u8, "RGB").resize((target_w, target_h), Image.Resampling.BICUBIC)
    return np.asarray(img, dtype=np.float32) / 255.0


class _Masks:
    """Cached vignette / scrim masks per (h, w)."""

    def __init__(self) -> None:
        self._vignette: dict[tuple[int, int, float, float], np.ndarray] = {}
        self._scrim: dict[tuple[int, int, float, float], np.ndarray] = {}

    def vignette(self, h: int, w: int, strength: float, start: float) -> np.ndarray:
        key = (h, w, round(strength, 4), round(start, 4))
        if key not in self._vignette:
            y, x = np.mgrid[0:h, 0:w].astype(np.float32)
            nx = (x + 0.5) / w * 2.0 - 1.0
            ny = (y + 0.5) / h * 2.0 - 1.0
            r = np.sqrt(nx * nx + ny * ny) / math.sqrt(2.0)
            t = np.clip((r - start) / max(1e-5, 1.0 - start), 0.0, 1.0)
            mask = 1.0 - strength * (t * t * (3.0 - 2.0 * t))
            self._vignette[key] = mask.astype(np.float32)[..., None]
        return self._vignette[key]

    def bottom_scrim(self, h: int, w: int, strength: float = 0.30, start: float = 0.72) -> np.ndarray:
        key = (h, w, round(strength, 4), round(start, 4))
        if key not in self._scrim:
            y = (np.arange(h, dtype=np.float32) + 0.5) / h
            t = np.clip((y - start) / max(1e-5, 1.0 - start), 0.0, 1.0)
            g = 1.0 - strength * (t * t * (3.0 - 2.0 * t))
            self._scrim[key] = g[:, None, None].astype(np.float32)
        return self._scrim[key]


_MASKS = _Masks()


# --------------------------------------------------------------------------- #
# grading
# --------------------------------------------------------------------------- #
def _as3(v: Any, default: tuple[float, float, float]) -> np.ndarray:
    if isinstance(v, (list, tuple)) and len(v) >= 3:
        return np.array([float(v[0]), float(v[1]), float(v[2])], dtype=np.float32)
    return np.array(default, dtype=np.float32)


def grade_array(rgb: np.ndarray, grade: dict[str, Any]) -> np.ndarray:
    """Apply split-tone colour grade to a float RGB array [0,1]."""
    out = rgb.astype(np.float32, copy=True)
    # --- split toning -----------------------------------------------------
    lum = out @ np.array(LUMA, dtype=np.float32)
    sh = _smoothstep(np.clip(1.0 - lum / 0.42, 0.0, 1.0))[..., None]
    hi = _smoothstep(np.clip((lum - 0.55) / 0.45, 0.0, 1.0))[..., None]
    sh_tint = _as3(grade.get("shadows_tint"), (1.0, 1.0, 1.0))
    hi_tint = _as3(grade.get("highlights_tint"), (1.0, 1.0, 1.0))
    out = out * (1.0 + sh * (sh_tint - 1.0) + hi * (hi_tint - 1.0))
    # --- saturation ---------------------------------------------------------
    sat = float(grade.get("saturation", 1.0))
    if abs(sat - 1.0) > 1e-4:
        lum = (out @ np.array(LUMA, dtype=np.float32))[..., None]
        out = lum + (out - lum) * sat
    # --- contrast around pivot ---------------------------------------------
    contrast = float(grade.get("contrast", 1.0))
    pivot = float(grade.get("pivot", 0.42))
    if abs(contrast - 1.0) > 1e-4:
        out = pivot + (out - pivot) * contrast
    # --- lift ---------------------------------------------------------------
    lift = _as3(grade.get("lift"), (0.0, 0.0, 0.0))
    out = out + lift * (1.0 - 0.65 * np.clip(out, 0.0, 1.0))
    return np.clip(out, 0.0, 1.0)


def apply_bloom(rgb: np.ndarray, grade: dict[str, Any], scale: float = 1.0) -> np.ndarray:
    bloom = grade.get("bloom") or {}
    strength = float(bloom.get("strength", 0.0))
    if strength <= 0.0:
        return rgb
    threshold = float(bloom.get("threshold", 0.72))
    radius = float(bloom.get("radius", 20.0)) * scale
    lum = rgb @ np.array(LUMA, dtype=np.float32)
    mask = np.clip((lum - threshold) / max(1e-4, 1.0 - threshold), 0.0, 1.0)
    # soft knee on highlight extraction
    bright = rgb * (mask * mask * (3.0 - 2.0 * mask))[..., None]
    blurred = _blur_float(bright, radius)
    out = 1.0 - (1.0 - rgb) * (1.0 - np.clip(blurred * strength, 0.0, 1.0))
    return out


class _GrainBank:
    """Pre-generated half-resolution gaussian noise tiles, deterministic per frame."""

    def __init__(self, cache_size: int = 4) -> None:
        self._tiles: dict[tuple[int, int, int, int], np.ndarray] = {}
        self._order: list[tuple[int, int, int, int]] = []
        self.cache_size = cache_size

    def noise(self, h: int, w: int, strength: float, seed: int) -> np.ndarray:
        key = (h, w, seed & 0x3FFFFFFF, id(self))  # keyed by seed; strength applied later
        if key not in self._tiles:
            rng = np.random.default_rng(seed)
            hh, ww = (h + 1) // 2, (w + 1) // 2
            tile = rng.standard_normal((hh, ww, 1), dtype=np.float32)
            tile = np.repeat(np.repeat(tile, 2, axis=0), 2, axis=1)[:h, :w]
            # soften the 2x blocky pattern slightly with a 0.6px blur
            self._tiles[key] = tile
            self._order.append(key)
            if len(self._order) > self.cache_size:
                old = self._order.pop(0)
                self._tiles.pop(old, None)
        return self._tiles[key]


_GRAIN = _GrainBank()


def add_grain(rgb: np.ndarray, strength: float, seed: int) -> np.ndarray:
    if strength <= 0:
        return rgb
    h, w = rgb.shape[:2]
    noise = _GRAIN.noise(h, w, strength, seed)
    lum = (rgb @ np.array(LUMA, dtype=np.float32))[..., None]
    # slightly stronger in midtones/shadows, calmer in bright highlights
    mod = 0.55 + 0.65 * (1.0 - np.clip(lum, 0.0, 1.0)) ** 1.4
    # tiny chroma component for a filmic feel
    rng = np.random.default_rng(seed ^ 0x9E3779B9)
    chroma = rng.standard_normal((1, 1, 3), dtype=np.float32) * 0.16
    return np.clip(rgb + noise * mod * (strength + chroma * strength), 0.0, 1.0)


# --------------------------------------------------------------------------- #
# plate preparation
# --------------------------------------------------------------------------- #
def crop_vertical(plate: Image.Image, out_w: int, out_h: int, focus: float = 0.5) -> Image.Image:
    """Crop a 16:9 plate to 9:16 and upscale to the vertical master size.

    *focus* slides the crop window horizontally (0.0 = left edge, 0.5 = centre,
    1.0 = right edge) so a shot's hero detail can be kept in frame.
    """
    pw, ph = plate.size
    crop_w = int(round(ph * 9.0 / 16.0))
    crop_w = min(pw, max(1, crop_w))
    f = min(1.0, max(0.0, float(focus)))
    left = int(round((pw - crop_w) * f))
    cropped = plate.crop((left, 0, left + crop_w, ph))
    return cropped.resize((out_w, out_h), Image.Resampling.LANCZOS)


def aspect_dims(aspect: str, master_w: int, master_h: int) -> tuple[int, int]:
    if aspect == "16x9":
        return int(master_w), int(master_h)
    if aspect == "9x16":
        return int(master_h), int(master_w)
    raise ValueError(f"unsupported aspect {aspect}")


# --------------------------------------------------------------------------- #
# overlays
# --------------------------------------------------------------------------- #
def overlay_alpha(ov: dict[str, Any], local_t: float) -> tuple[float, int]:
    """Return (alpha, y_offset_px) for an overlay at shot-local time *local_t*."""
    start = float(ov.get("start", 0.0))
    end = float(ov.get("end", 1e9))
    t_in = local_t - start
    t_out = end - local_t
    if t_in < 0.0 or t_out < 0.0:
        return 0.0, 0
    fade_in = max(0.0, float(ov.get("fade_in", 0.5)))
    fade_out = max(0.0, float(ov.get("fade_out", 0.0)))
    a_in = 1.0 if fade_in <= 1e-6 else _smoothstep(min(1.0, t_in / fade_in))
    a_out = 1.0 if fade_out <= 1e-6 else _smoothstep(min(1.0, t_out / fade_out))
    alpha = a_in * a_out
    rise = float(ov.get("rise", 0.0))
    if rise and fade_in > 1e-6:
        p = _ease_out_cubic(min(1.0, t_in / fade_in))
        dy = int(round(rise * (1.0 - p)))
    else:
        dy = 0
    return alpha, dy


def composite_overlays(
    rgb_u8: np.ndarray,
    local_t: float,
    overlays: Iterable[dict[str, Any]],
    titles_base: Path,
    cache: dict[str, Image.Image],
) -> np.ndarray:
    active = []
    for ov in overlays:
        alpha, dy = overlay_alpha(ov, local_t)
        if alpha > 0.002:
            active.append((ov, alpha, dy))
    if not active:
        return rgb_u8
    canvas = Image.fromarray(rgb_u8, "RGB").convert("RGBA")
    for ov, alpha, dy in active:
        rel = ov["file"]
        img = cache.get(rel)
        if img is None:
            img = Image.open(Path(titles_base) / rel).convert("RGBA")
            cache[rel] = img
        layer = img
        scale = 1.0
        if img.size != canvas.size:
            # Overlay PNGs are authored at the project format (e.g. 1920x1080) but the
            # animatic/Colab master may be smaller (960x540) — scale to the canvas and
            # keep the rise proportional.
            scale = canvas.size[1] / float(img.size[1])
            layer = img.resize(canvas.size, Image.Resampling.LANCZOS)
        if alpha < 0.999:
            layer = layer.copy()
            a = layer.getchannel("A").point(lambda p, k=alpha: int(p * k + 0.5))
            layer.putalpha(a)
        if dy:
            sdy = int(round(dy * scale))
            if sdy:
                shifted = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
                shifted.paste(layer, (0, sdy))
                layer = shifted
        canvas = Image.alpha_composite(canvas, layer)
    return np.asarray(canvas.convert("RGB"), dtype=np.uint8)


# --------------------------------------------------------------------------- #
# single frame pipeline
# --------------------------------------------------------------------------- #
def process_plate(
    plate: Image.Image,
    *,
    aspect: str,
    grade: dict[str, Any],
    global_t: float,
    local_t: float,
    seed: int,
    overlays: Iterable[dict[str, Any]] = (),
    titles_base: Path | None = None,
    overlay_cache: dict[str, Image.Image] | None = None,
    shot_start_s: float = 0.0,
    shot_duration_s: float | None = None,
    total_duration: float | None = None,
    is_first: bool = False,
    is_last: bool = False,
    scrim: float = 0.30,
    master_w: int = 1920,
    master_h: int = 1080,
    crop_focus: float = 0.5,
) -> Image.Image:
    """Process one plate image at absolute film time *global_t* (seconds)."""
    out_w, out_h = aspect_dims(aspect, master_w, master_h)
    if aspect == "9x16":
        img = crop_vertical(plate, out_w, out_h, focus=crop_focus)
    else:
        img = plate.convert("RGB")
        if img.size != (out_w, out_h):
            img = img.resize((out_w, out_h), Image.Resampling.LANCZOS)
    rgb = np.asarray(img.convert("RGB"), dtype=np.float32) / 255.0
    scale = out_h / 1080.0
    rgb = grade_array(rgb, grade)
    rgb = apply_bloom(rgb, grade, scale=scale)
    vig = grade.get("vignette") or {}
    if float(vig.get("strength", 0.0)) > 0:
        rgb = rgb * _MASKS.vignette(out_h, out_w, float(vig.get("strength", 0.3)), float(vig.get("start", 0.42)))
    if scrim > 0:
        rgb = rgb * _MASKS.bottom_scrim(out_h, out_w, strength=float(scrim), start=0.74)
    grain = grade.get("grain") or {}
    rgb = add_grain(rgb, float(grain.get("strength", 0.0)), seed)
    # global fades
    fade = 1.0
    if is_first:
        fin = float(grade.get("fade_in_s", 0.0))
        if fin > 0:
            fade *= _smoothstep(min(1.0, max(0.0, global_t / fin)))
    if is_last and total_duration:
        fout = float(grade.get("fade_out_s", 0.0))
        if fout > 0:
            remaining = max(0.0, total_duration - global_t)
            fade *= _smoothstep(min(1.0, remaining / fout))
    # per-shot optional fades (for dissolves / dips) if provided
    if not is_first:
        fin = float(grade.get("shot_fade_in_s", 0.0) or 0.0)
        if fin > 0:
            fade *= _smoothstep(min(1.0, max(0.0, local_t / fin)))
    if not is_last:
        fout = float(grade.get("shot_fade_out_s", 0.0) or 0.0)
        if fout > 0:
            end_s = shot_start_s + (shot_duration_s if shot_duration_s is not None else 0.0)
            remaining = max(0.0, end_s - global_t)
            fade *= _smoothstep(min(1.0, remaining / fout))
    if fade < 0.999:
        rgb = rgb * max(0.0, fade)
    u8 = np.clip(rgb * 255.0 + 0.5, 0, 255).astype(np.uint8)
    if overlays and titles_base is not None:
        u8 = composite_overlays(u8, local_t, overlays, Path(titles_base), overlay_cache if overlay_cache is not None else {})
    return Image.fromarray(u8, "RGB")


# --------------------------------------------------------------------------- #
# batch helpers (used locally and in Colab)
# --------------------------------------------------------------------------- #
def process_shot(
    *,
    aspect: str,
    raw_dir: Path,
    out_dir: Path,
    frame_count: int,
    start_frame: int,
    fps: int,
    duration: float,
    grade: dict[str, Any],
    overlays: list[dict[str, Any]],
    titles_base: Path | None,
    master_w: int,
    master_h: int,
    is_first: bool = False,
    is_last: bool = False,
    prefix: str = "f_",
    force: bool = False,
    log: Callable[[str], None] | None = None,
    scrim: float = 0.30,
    crop_focus: float = 0.5,
) -> dict[str, Any]:
    """Post-process every raw frame of one shot into the continuous global sequence."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    cache: dict[str, Image.Image] = {}
    written = 0
    skipped = 0
    for i in range(frame_count):
        g = start_frame + i
        out_path = out_dir / f"f_{g:04d}.png"
        if (not force) and out_path.exists() and out_path.stat().st_size > 4096:
            skipped += 1
            continue
        plate_path = Path(raw_dir) / f"{prefix}{i:04d}.png"
        if not plate_path.exists():
            raise FileNotFoundError(f"raw plate missing: {plate_path}")
        with Image.open(plate_path) as plate:
            local_t = i / float(fps)
            global_t = (start_frame + i) / float(fps)
            img = process_plate(
                plate.convert("RGB"),
                aspect=aspect,
                grade=grade,
                global_t=global_t,
                local_t=local_t,
                seed=10007 + g * 7919,
                overlays=overlays,
                titles_base=titles_base,
                overlay_cache=cache,
                shot_start_s=start_frame / float(fps),
                shot_duration_s=frame_count / float(fps),
                total_duration=duration,
                is_first=is_first,
                is_last=is_last,
                scrim=scrim,
                master_w=master_w,
                master_h=master_h,
                crop_focus=crop_focus,
            )
        tmp = out_path.with_name(out_path.name + ".tmp.png")
        img.save(tmp, "PNG", compress_level=4)
        tmp.replace(out_path)
        written += 1
        if log and (written % 10 == 0 or i == frame_count - 1):
            log(f"post {aspect} shot {raw_dir.name} {i + 1}/{frame_count}")
    return {"aspect": aspect, "shot": Path(raw_dir).name, "written": written, "skipped": skipped, "out_dir": str(out_dir)}


def render_still(
    *,
    plate_path: Path,
    out_path: Path,
    aspect: str,
    grade: dict[str, Any],
    local_t: float,
    shot_start_s: float,
    total_duration: float,
    shot_duration_s: float | None = None,
    overlays: list[dict[str, Any]] | tuple[()] = (),
    titles_base: Path | None = None,
    master_w: int = 1920,
    master_h: int = 1080,
    is_first: bool = False,
    is_last: bool = False,
    seed: int = 424242,
    scrim: float = 0.30,
    crop_focus: float = 0.5,
) -> Path:
    """Post-process a single validation plate at shot-local time *local_t*."""
    with Image.open(plate_path) as plate:
        img = process_plate(
            plate.convert("RGB"),
            aspect=aspect,
            grade=grade,
            global_t=shot_start_s + local_t,
            local_t=local_t,
            seed=seed,
            overlays=overlays,
            titles_base=titles_base,
            overlay_cache={},
            shot_start_s=shot_start_s,
            shot_duration_s=shot_duration_s,
            total_duration=total_duration,
            is_first=is_first,
            is_last=is_last,
            scrim=scrim,
            master_w=master_w,
            master_h=master_h,
            crop_focus=crop_focus,
        )
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path, "PNG")
    return out_path


def contact_sheet(
    items: list[tuple[Path, str]],
    out_path: Path,
    cols: int = 4,
    thumb_w: int = 640,
    padding: int = 16,
    bg: str = "#07080b",
    label_color: str = "#d8c9b0",
) -> Path:
    """Compose a labelled contact sheet from (image_path, label) pairs."""
    if not items:
        raise ValueError("contact_sheet needs at least one image")
    thumbs = []
    for path, label in items:
        with Image.open(path) as im:
            im = im.convert("RGB")
            ratio = im.height / im.width
            tw = thumb_w
            th = int(round(tw * ratio))
            thumbs.append((im.resize((tw, th), Image.Resampling.LANCZOS), label))
    th = max(t.height for t, _ in thumbs)
    rows = math.ceil(len(thumbs) / cols)
    label_h = 30
    W = cols * thumb_w + (cols + 1) * padding
    H = rows * (th + label_h) + (rows + 1) * padding
    sheet = Image.new("RGB", (W, H), bg)
    draw = ImageDraw.Draw(sheet)
    for i, (thumb, label) in enumerate(thumbs):
        r, c = divmod(i, cols)
        x = padding + c * (thumb_w + padding)
        y = padding + r * (th + label_h + padding)
        sheet.paste(thumb, (x, y))
        if label:
            # tiny bitmap-free label using default Pillow font (upscaled via size arg if supported)
            try:
                draw.text((x + 2, y + th + 8), label, fill=label_color)
            except Exception:
                pass
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path, "PNG", optimize=True)
    return out_path
