"""Generates the VHS cassette .ico file used as the application window icon.

Run by hand after changing the drawing:  python packaging/make_icon.py
The results are committed in assets/. Needs Pillow.
"""

import logging
import math
from pathlib import Path

logger = logging.getLogger(__name__)

# Icon sizes included in the .ico (largest first — Pillow requirement)
_SIZES = [256, 48, 32, 16]

# Palette
_TRANSPARENT = (0, 0, 0, 0)
_BODY        = (30,  30,  38,  255)   # dark charcoal-navy
_BODY_EDGE   = (55,  55,  70,  255)   # subtle lighter border
_LABEL_RED   = (180, 38,  38,  255)   # VHS label red
_LABEL_SHINE = (210, 60,  60,  255)   # highlight stripe on label
_TEXT_WHITE  = (240, 240, 245, 255)
_WINDOW_BG   = (10,  10,  14,  255)   # dark interior showing tape
_REEL_RIM    = (100, 100, 118, 255)   # outer reel ring
_REEL_MID    = (70,  70,  85,  255)   # reel body
_REEL_SPOKE  = (40,  40,  52,  255)   # spoke / dark stripe
_REEL_HUB    = (22,  22,  30,  255)   # centre hub
_TAPE        = (50,  45,  35,  255)   # brown tape colour
_TAPE_GUIDE  = (80,  75,  90,  255)   # guide post colour


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def generate_vhs_icon(output_path: str) -> None:
    """Draw a VHS cassette icon at multiple sizes and save as .ico."""
    try:
        from PIL import Image, ImageDraw, ImageFont  # type: ignore
    except ImportError:
        logger.warning("Pillow not available — icon generation skipped.")
        return

    frames: list[Image.Image] = []
    for size in _SIZES:
        img = _draw_vhs(size, ImageDraw, ImageFont)
        frames.append(img)

    # Save as multi-size ICO (Pillow requires sizes list matching frame count)
    frames[0].save(
        output_path,
        format="ICO",
        sizes=[(s, s) for s in _SIZES],
        append_images=frames[1:],
    )
    logger.info("VHS icon saved to %s", output_path)


# ---------------------------------------------------------------------------
# Drawing
# ---------------------------------------------------------------------------

def _draw_vhs(size: int, ImageDraw, ImageFont) -> "Image.Image":  # type: ignore
    from PIL import Image  # type: ignore

    img = Image.new("RGBA", (size, size), _TRANSPARENT)
    d = ImageDraw.Draw(img)
    s = size

    # ── Helpers ──────────────────────────────────────────────────────────
    def p(frac: float) -> int:
        """Fraction of size → pixel, rounded."""
        return round(frac * s)

    def circle(cx_f, cy_f, r_f, fill, outline=None, width=1):
        cx, cy, r = p(cx_f), p(cy_f), p(r_f)
        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=fill,
                  outline=outline, width=width)

    # ── Body ──────────────────────────────────────────────────────────────
    margin = max(1, p(0.04))
    radius = max(2, p(0.10))
    body_box = [margin, margin, s - margin - 1, s - margin - 1]
    d.rounded_rectangle(body_box, radius=radius, fill=_BODY, outline=_BODY_EDGE,
                        width=max(1, p(0.015)))

    # ── Label strip (top ~32% of body) ───────────────────────────────────
    label_top    = p(0.08)
    label_bottom = p(0.40)
    label_box = [p(0.08), label_top, s - p(0.08) - 1, label_bottom]
    label_radius = max(2, p(0.07))
    d.rounded_rectangle(label_box, radius=label_radius, fill=_LABEL_RED)

    # Shine stripe on label
    if size >= 32:
        shine_h = max(1, p(0.04))
        d.rounded_rectangle(
            [p(0.10), label_top + p(0.03),
             s - p(0.10), label_top + p(0.03) + shine_h],
            radius=max(1, p(0.02)),
            fill=_LABEL_SHINE,
        )

    # "VHS" text centred in label (only at 48px+)
    if size >= 48:
        try:
            font_size = max(6, p(0.18))
            font = ImageFont.truetype("arial.ttf", font_size)
        except (OSError, IOError):
            font = ImageFont.load_default()

        text = "VHS"
        try:
            bbox = d.textbbox((0, 0), text, font=font)
            tw = bbox[2] - bbox[0]
            th = bbox[3] - bbox[1]
        except AttributeError:
            tw, th = d.textsize(text, font=font)  # type: ignore[attr-defined]

        tx = (s - tw) // 2
        ty = label_top + (label_bottom - label_top - th) // 2
        # Drop shadow
        d.text((tx + 1, ty + 1), text, font=font, fill=(100, 10, 10, 180))
        d.text((tx, ty), text, font=font, fill=_TEXT_WHITE)

    # ── Tape window ───────────────────────────────────────────────────────
    win_l = p(0.10)
    win_r = s - p(0.10) - 1
    win_t = p(0.42)
    win_b = s - p(0.08) - 1
    win_radius = max(2, p(0.06))
    d.rounded_rectangle([win_l, win_t, win_r, win_b],
                        radius=win_radius, fill=_WINDOW_BG)

    # ── Reels ─────────────────────────────────────────────────────────────
    reel_cy = p(0.68)
    left_cx  = p(0.31)
    right_cx = p(0.69)
    reel_r   = p(0.145)
    hub_r    = max(1, p(0.042))

    for cx in (left_cx, right_cx):
        # Outer rim
        d.ellipse([cx - reel_r, reel_cy - reel_r,
                   cx + reel_r, reel_cy + reel_r],
                  fill=_REEL_MID, outline=_REEL_RIM,
                  width=max(1, p(0.015)))

        # Three spokes at 0°, 120°, 240° (only at ≥32px)
        if size >= 32:
            spoke_len = reel_r - hub_r - max(1, p(0.01))
            for angle_deg in (90, 210, 330):
                angle = math.radians(angle_deg)
                x1 = cx + round(hub_r * math.cos(angle))
                y1 = reel_cy + round(hub_r * math.sin(angle))
                x2 = cx + round((hub_r + spoke_len) * math.cos(angle))
                y2 = reel_cy + round((hub_r + spoke_len) * math.sin(angle))
                d.line([x1, y1, x2, y2], fill=_REEL_SPOKE,
                       width=max(1, p(0.018)))

        # Hub
        d.ellipse([cx - hub_r, reel_cy - hub_r,
                   cx + hub_r, reel_cy + hub_r],
                  fill=_REEL_HUB)

    # ── Tape path (U-shape at bottom of window) ───────────────────────────
    if size >= 32:
        tape_y  = win_b - max(2, p(0.07))
        guide_r = max(1, p(0.025))

        # Horizontal tape run between the reels
        tape_lx = left_cx  + p(0.07)
        tape_rx = right_cx - p(0.07)
        d.line([tape_lx, tape_y, tape_rx, tape_y],
               fill=_TAPE, width=max(1, p(0.022)))

        # Tiny guide posts where tape exits each reel
        for gx in (tape_lx, tape_rx):
            d.ellipse([gx - guide_r, tape_y - guide_r,
                       gx + guide_r, tape_y + guide_r],
                      fill=_TAPE_GUIDE)

    return img


def make_controls(folder: Path) -> None:
    """Tick and arrow images for the light and dark themes."""
    from PIL import Image, ImageDraw

    shapes = {"check": [(10, 25), (20, 35), (38, 13)], "arrow": [(10, 17), (24, 31), (38, 17)]}
    colours = {"check": ("#ffffff", "#0b1a2e"), "arrow": ("#1a1c20", "#f0f2f5")}
    for name, points in shapes.items():
        for theme, colour in zip(("light", "dark"), colours[name]):
            img = Image.new("RGBA", (192, 192), (0, 0, 0, 0))
            ImageDraw.Draw(img).line([(x * 4, y * 4) for x, y in points], fill=colour, width=24, joint="curve")
            img.resize((48, 48), Image.LANCZOS).save(folder / f"{name}-{theme}.png")


if __name__ == "__main__":
    assets = Path(__file__).resolve().parents[1] / "assets"
    generate_vhs_icon(str(assets / "icon.ico"))
    from PIL import Image, ImageDraw, ImageFont

    _draw_vhs(1024, ImageDraw, ImageFont).save(assets / "icon.png")
    make_controls(assets)
