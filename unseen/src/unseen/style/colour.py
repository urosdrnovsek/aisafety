"""Colour parsing and WCAG contrast maths."""

from __future__ import annotations

import colorsys
import math
import re

_HEX6 = re.compile(r"^[0-9A-Fa-f]{6}$")

WHITE = "FFFFFF"
BLACK = "000000"

# Word's w:highlight values (ST_HighlightColor).
HIGHLIGHT_COLOURS = {
    "black": "000000",
    "blue": "0000FF",
    "cyan": "00FFFF",
    "green": "00FF00",
    "magenta": "FF00FF",
    "red": "FF0000",
    "yellow": "FFFF00",
    "white": "FFFFFF",
    "darkBlue": "000080",
    "darkCyan": "008080",
    "darkGreen": "008000",
    "darkMagenta": "800080",
    "darkRed": "800000",
    "darkYellow": "808000",
    "darkGray": "808080",
    "lightGray": "C0C0C0",
}


def parse_hex(value: str | None) -> str | None:
    """Return an upper-case 6-digit hex string, or None if value is not one."""
    if value is None:
        return None
    value = value.strip().lstrip("#")
    if _HEX6.match(value):
        return value.upper()
    return None


def to_rgb(hex6: str) -> tuple[int, int, int]:
    return int(hex6[0:2], 16), int(hex6[2:4], 16), int(hex6[4:6], 16)


def from_rgb(r: float, g: float, b: float) -> str:
    def clamp(c: float) -> int:
        return max(0, min(255, round(c)))

    return f"{clamp(r):02X}{clamp(g):02X}{clamp(b):02X}"


def from_unit_rgb(r: float, g: float, b: float) -> str:
    return from_rgb(r * 255, g * 255, b * 255)


def _truncated(r: float, g: float, b: float) -> str:
    """Word truncates, not rounds, when it turns a tinted theme colour back into RGB."""
    return from_rgb(*(math.floor(c * 255 + 1e-6) for c in (r, g, b)))


def cmyk_to_hex(c: float, m: float, y: float, k: float) -> str:
    return from_unit_rgb((1 - c) * (1 - k), (1 - m) * (1 - k), (1 - y) * (1 - k))


def _linear(channel: int) -> float:
    c = channel / 255
    return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4


def relative_luminance(hex6: str) -> float:
    r, g, b = to_rgb(hex6)
    return 0.2126 * _linear(r) + 0.7152 * _linear(g) + 0.0722 * _linear(b)


def contrast_ratio(foreground: str, background: str) -> float:
    la = relative_luminance(foreground)
    lb = relative_luminance(background)
    lighter, darker = max(la, lb), min(la, lb)
    return (lighter + 0.05) / (darker + 0.05)


def blend(foreground: str, background: str, alpha: float) -> str:
    """The colour you see when foreground is painted over background at alpha."""
    alpha = max(0.0, min(1.0, alpha))
    fr, fg, fb = to_rgb(foreground)
    br, bg, bb = to_rgb(background)
    return from_rgb(
        fr * alpha + br * (1 - alpha),
        fg * alpha + bg * (1 - alpha),
        fb * alpha + bb * (1 - alpha),
    )


def auto_text_colour(background: str) -> str:
    """Word's "automatic" font colour: black on light backgrounds, white on dark ones."""
    return BLACK if relative_luminance(background) > 0.18 else WHITE


def apply_tint(hex6: str, tint: float) -> str:
    """Lighten towards white in HSL space: L' = L * tint + (1 - tint).

    This is what Word does for w:themeTint. "Lighter 40%" is stored as
    themeTint="99" (0x99 / 255 = 0.6), and the same choice expressed in
    DrawingML is lumMod=60000 lumOff=40000, i.e. L * 0.6 + 0.4.
    """
    r, g, b = (c / 255 for c in to_rgb(hex6))
    h, lum, s = colorsys.rgb_to_hls(r, g, b)
    lum = lum * tint + (1 - tint)
    return _truncated(*colorsys.hls_to_rgb(h, lum, s))


def apply_shade(hex6: str, shade: float) -> str:
    """Darken in HSL space: L' = L * shade. "Darker 25%" is themeShade="BF"."""
    r, g, b = (c / 255 for c in to_rgb(hex6))
    h, lum, s = colorsys.rgb_to_hls(r, g, b)
    return _truncated(*colorsys.hls_to_rgb(h, lum * shade, s))
