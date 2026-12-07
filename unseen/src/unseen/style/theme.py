"""Theme colour resolution for WordprocessingML and DrawingML."""

from __future__ import annotations

import colorsys

from lxml import etree

from unseen.style.colour import apply_shade, apply_tint, from_unit_rgb, parse_hex, to_rgb

A = "http://schemas.openxmlformats.org/drawingml/2006/main"
W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"

# Theme part element names, keyed by the scheme slot they hold.
_SLOTS = (
    "dk1",
    "lt1",
    "dk2",
    "lt2",
    "accent1",
    "accent2",
    "accent3",
    "accent4",
    "accent5",
    "accent6",
    "hlink",
    "folHlink",
)

# w:themeColor values -> scheme slot (before the settings.xml mapping).
_WORD_NAMES = {
    "dark1": "dk1",
    "light1": "lt1",
    "dark2": "dk2",
    "light2": "lt2",
    "accent1": "accent1",
    "accent2": "accent2",
    "accent3": "accent3",
    "accent4": "accent4",
    "accent5": "accent5",
    "accent6": "accent6",
    "hyperlink": "hlink",
    "followedHyperlink": "folHlink",
}

# Logical names that go through w:clrSchemeMapping, with Word's defaults.
_DEFAULT_MAPPING = {
    "background1": "light1",
    "text1": "dark1",
    "background2": "light2",
    "text2": "dark2",
}
_MAPPING_ATTRS = {"bg1": "background1", "t1": "text1", "bg2": "background2", "t2": "text2"}

# DrawingML a:schemeClr values -> w:themeColor-style names.
_DML_NAMES = {
    "bg1": "background1",
    "tx1": "text1",
    "bg2": "background2",
    "tx2": "text2",
    "dk1": "dark1",
    "lt1": "light1",
    "dk2": "dark2",
    "lt2": "light2",
    "hlink": "hyperlink",
    "folHlink": "followedHyperlink",
    **{f"accent{i}": f"accent{i}" for i in range(1, 7)},
}

_SYS_COLOURS = {"windowText": "000000", "window": "FFFFFF"}


class Theme:
    def __init__(self, slots: dict[str, str], mapping: dict[str, str] | None = None) -> None:
        self.slots = slots
        self.mapping = dict(_DEFAULT_MAPPING)
        if mapping:
            self.mapping.update(mapping)

    @classmethod
    def empty(cls) -> Theme:
        return cls({})

    @classmethod
    def from_parts(cls, theme: etree._Element | None, settings: etree._Element | None) -> Theme:
        slots: dict[str, str] = {}
        if theme is not None:
            scheme = theme.find(f".//{{{A}}}clrScheme")
            if scheme is not None:
                for slot in _SLOTS:
                    el = scheme.find(f"{{{A}}}{slot}")
                    if el is None or len(el) == 0:
                        continue
                    colour = _scheme_child_colour(el[0])
                    if colour:
                        slots[slot] = colour
        mapping: dict[str, str] = {}
        if settings is not None:
            m = settings.find(f"{{{W}}}clrSchemeMapping")
            if m is not None:
                for attr, logical in _MAPPING_ATTRS.items():
                    v = m.get(f"{{{W}}}{attr}")
                    if v:
                        mapping[logical] = v
        return cls(slots, mapping)

    def base(self, name: str) -> str | None:
        """Resolve a w:themeColor value ("accent1", "background1", ...) to hex."""
        name = self.mapping.get(name, name)
        slot = _WORD_NAMES.get(name)
        if slot is None:
            return None
        return self.slots.get(slot)

    def word_colour(self, name: str, tint: str | None, shade: str | None) -> str | None:
        """w:themeColor with optional w:themeTint / w:themeShade hex bytes."""
        base = self.base(name)
        if base is None:
            return None
        if tint:
            t = _hex_byte(tint)
            if t is None:
                return None
            base = apply_tint(base, t)
        if shade:
            s = _hex_byte(shade)
            if s is None:
                return None
            base = apply_shade(base, s)
        return base

    def drawing_colour(self, el: etree._Element) -> str | None:
        """Resolve a DrawingML colour element (srgbClr, schemeClr, sysClr, prstClr)."""
        tag = etree.QName(el).localname
        if tag == "srgbClr":
            colour = parse_hex(el.get("val"))
        elif tag == "sysClr":
            colour = parse_hex(el.get("lastClr")) or _SYS_COLOURS.get(el.get("val", ""))
        elif tag == "schemeClr":
            logical = _DML_NAMES.get(el.get("val", ""))
            colour = self.base(logical) if logical else None
        elif tag == "prstClr":
            colour = {"white": "FFFFFF", "black": "000000"}.get(el.get("val", ""))
        else:
            colour = None
        if colour is None:
            return None
        return _apply_dml_transforms(colour, el)


def _hex_byte(value: str) -> float | None:
    try:
        return int(value, 16) / 255
    except ValueError:
        return None


def _scheme_child_colour(el: etree._Element) -> str | None:
    tag = etree.QName(el).localname
    if tag == "srgbClr":
        return parse_hex(el.get("val"))
    if tag == "sysClr":
        return parse_hex(el.get("lastClr")) or _SYS_COLOURS.get(el.get("val", ""))
    return None


def _apply_dml_transforms(colour: str, el: etree._Element) -> str | None:
    """Apply lumMod / lumOff / tint / shade children. Unknown transforms abstain."""
    mods = {etree.QName(c).localname: c.get("val") for c in el}
    if not mods:
        return colour
    known = {"lumMod", "lumOff", "tint", "shade", "alpha"}
    if set(mods) - known:
        return None
    r, g, b = (c / 255 for c in to_rgb(colour))
    h, lum, s = colorsys.rgb_to_hls(r, g, b)
    try:
        if "tint" in mods:
            t = int(mods["tint"] or 100000) / 100000
            lum = lum * t + (1 - t)
        if "shade" in mods:
            lum = lum * int(mods["shade"] or 100000) / 100000
        if "lumMod" in mods:
            lum = lum * int(mods["lumMod"] or 100000) / 100000
        if "lumOff" in mods:
            lum = lum + int(mods["lumOff"] or 0) / 100000
    except ValueError:
        return None
    lum = max(0.0, min(1.0, lum))
    return from_unit_rgb(*colorsys.hls_to_rgb(h, lum, s))
