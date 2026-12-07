"""The DOCX formatting cascade.

A run's effective colour, size and visibility are not on the run. They come
from, lowest precedence first:

  1. w:docDefaults/w:rPrDefault/w:rPr
  2. the table style (its base properties; conditional formats are ignored)
  3. the paragraph style chain (w:pStyle, following w:basedOn upwards)
  4. the character style chain (w:rStyle, same rule)
  5. direct run formatting

Numbering-level run properties are deliberately not applied: in Word they
format only the list number or bullet, never the paragraph's text.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from lxml import etree

from unseen.style.colour import HIGHLIGHT_COLOURS, blend, parse_hex
from unseen.style.theme import Theme

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
MAX_STYLE_DEPTH = 16

# Sentinel meaning "there is a background here but it cannot be resolved".
UNKNOWN = "unknown"


def w(tag: str) -> str:
    return f"{{{W}}}{tag}"


def wattr(el: etree._Element | None, name: str) -> str | None:
    if el is None:
        return None
    return el.get(w(name))


def on_off(el: etree._Element | None) -> bool | None:
    """Read a CT_OnOff toggle: present means on unless w:val says otherwise."""
    if el is None:
        return None
    val = el.get(w("val"))
    return val is None or val.lower() not in ("0", "false", "off")


@dataclass
class RunProps:
    """Partial run properties. None means 'not specified at this level'."""

    colour: tuple | None = (
        None  # ("hex", "FF0000") | ("theme", name, tint, shade, fallback) | ("auto",)
    )
    size: int | None = None
    size_cs: int | None = None
    vanish: bool | None = None
    web_hidden: bool | None = None
    highlight: str | None = None  # hex, or "none"
    shading: str | None = None  # hex, "none" or UNKNOWN
    complex_script: bool | None = None
    scale: int | None = None  # w:w, percent
    spacing: int | None = None  # w:spacing, twips

    def merged(self, over: RunProps) -> RunProps:
        out = RunProps(**self.__dict__)
        for k, v in over.__dict__.items():
            if v is not None:
                setattr(out, k, v)
        return out


@dataclass
class ParaProps:
    shading: str | None = None
    run: RunProps = field(default_factory=RunProps)


def shading_colour(shd: etree._Element | None, theme: Theme) -> str | None:
    """Resolve a w:shd element to a hex fill, "none", or UNKNOWN."""
    if shd is None:
        return None
    pattern = (wattr(shd, "val") or "clear").lower()
    if pattern == "nil":
        return "none"

    fill = _shd_colour(shd, "fill", "themeFill", "themeFillTint", "themeFillShade", theme)
    pat_colour = _shd_colour(shd, "color", "themeColor", "themeTint", "themeShade", theme)

    if pattern == "clear":
        return fill or "none"
    if pattern == "solid":
        # A solid pattern paints the pattern colour; "auto" means black here.
        if pat_colour in (None, "auto"):
            return "000000"
        return pat_colour
    if pattern.startswith("pct"):
        try:
            pct = int(pattern[3:]) / 100
        except ValueError:
            return UNKNOWN
        base = fill if fill not in (None, "auto", "none") else "FFFFFF"
        fg = pat_colour if pat_colour not in (None, "auto") else "000000"
        if base == UNKNOWN or fg == UNKNOWN:
            return UNKNOWN
        return blend(fg, base, pct)
    # Hatching and stripes: some mix of two colours. Do not guess.
    return UNKNOWN


def _shd_colour(
    shd: etree._Element, attr: str, theme_attr: str, tint: str, shade: str, theme: Theme
) -> str | None:
    tname = wattr(shd, theme_attr)
    if tname:
        resolved = theme.word_colour(tname, wattr(shd, tint), wattr(shd, shade))
        if resolved:
            return resolved
    raw = wattr(shd, attr)
    if raw is None:
        return None
    if raw.lower() == "auto":
        return "auto"
    return parse_hex(raw) or UNKNOWN


def _int_or_none(value: str | None) -> int | None:
    try:
        return int(value) if value is not None else None
    except ValueError:
        return None


def read_rpr(rpr: etree._Element | None, theme: Theme) -> RunProps:
    props = RunProps()
    if rpr is None:
        return props
    color = rpr.find(w("color"))
    if color is not None:
        tname = wattr(color, "themeColor")
        val = wattr(color, "val")
        if tname:
            props.colour = (
                "theme",
                tname,
                wattr(color, "themeTint"),
                wattr(color, "themeShade"),
                val,
            )
        elif val and val.lower() == "auto":
            props.colour = ("auto",)
        elif parse_hex(val):
            props.colour = ("hex", parse_hex(val))
    for tag, attr in (("sz", "size"), ("szCs", "size_cs")):
        el = rpr.find(w(tag))
        if el is not None:
            setattr(props, attr, _int_or_none(wattr(el, "val")))
    props.vanish = on_off(rpr.find(w("vanish")))
    props.web_hidden = on_off(rpr.find(w("webHidden")))
    cs = on_off(rpr.find(w("cs")))
    rtl = on_off(rpr.find(w("rtl")))
    if cs is not None or rtl is not None:
        props.complex_script = bool(cs or rtl)
    hl = rpr.find(w("highlight"))
    if hl is not None:
        hv = wattr(hl, "val") or "none"
        props.highlight = HIGHLIGHT_COLOURS.get(hv, "none")
    shd = rpr.find(w("shd"))
    if shd is not None:
        props.shading = shading_colour(shd, theme)
    scale = rpr.find(w("w"))
    if scale is not None:
        props.scale = _int_or_none((wattr(scale, "val") or "100").rstrip("%"))
    spacing = rpr.find(w("spacing"))
    if spacing is not None:
        props.spacing = _int_or_none(wattr(spacing, "val"))
    return props


class StyleSheet:
    """styles.xml, with every style chain resolved once and cached."""

    def __init__(self, styles: etree._Element | None, theme: Theme) -> None:
        self.theme = theme
        self.styles: dict[str, etree._Element] = {}
        self.defaults: dict[str, str] = {}
        self.doc_run = RunProps()
        self._para_cache: dict[str, ParaProps] = {}
        self._char_cache: dict[str, RunProps] = {}
        self._table_cache: dict[str, tuple[RunProps, str | None]] = {}
        self.cycles: list[str] = []
        if styles is None:
            return
        for st in styles.iter(w("style")):
            sid = wattr(st, "styleId")
            if sid and sid not in self.styles:
                self.styles[sid] = st
                stype = wattr(st, "type") or "paragraph"
                if (wattr(st, "default") or "").lower() in ("1", "true", "on"):
                    self.defaults.setdefault(stype, sid)
        dd = styles.find(f"{w('docDefaults')}/{w('rPrDefault')}/{w('rPr')}")
        self.doc_run = read_rpr(dd, theme)

    def _chain(self, style_id: str | None) -> list[etree._Element]:
        """The w:basedOn chain from the root ancestor down to style_id."""
        chain: list[etree._Element] = []
        seen: set[str] = set()
        sid = style_id
        while sid and sid in self.styles:
            if sid in seen or len(chain) >= MAX_STYLE_DEPTH:
                self.cycles.append(style_id or "")
                break
            seen.add(sid)
            st = self.styles[sid]
            chain.append(st)
            sid = wattr(st.find(w("basedOn")), "val")
        chain.reverse()
        return chain

    def paragraph(self, style_id: str | None) -> ParaProps:
        sid = style_id if style_id in self.styles else self.defaults.get("paragraph")
        key = sid or ""
        if key in self._para_cache:
            return self._para_cache[key]
        props = ParaProps()
        for st in self._chain(sid):
            props.run = props.run.merged(read_rpr(st.find(w("rPr")), self.theme))
            shd = st.find(f"{w('pPr')}/{w('shd')}")
            if shd is not None:
                props.shading = shading_colour(shd, self.theme)
        self._para_cache[key] = props
        return props

    def character(self, style_id: str | None) -> RunProps:
        sid = style_id if style_id in self.styles else self.defaults.get("character")
        key = sid or ""
        if key in self._char_cache:
            return self._char_cache[key]
        props = RunProps()
        for st in self._chain(sid):
            props = props.merged(read_rpr(st.find(w("rPr")), self.theme))
        self._char_cache[key] = props
        return props

    def table(self, style_id: str | None) -> tuple[RunProps, str | None]:
        """Base run properties and base cell shading of a table style."""
        sid = style_id if style_id in self.styles else self.defaults.get("table")
        key = sid or ""
        if key in self._table_cache:
            return self._table_cache[key]
        props = RunProps()
        shading: str | None = None
        for st in self._chain(sid):
            props = props.merged(read_rpr(st.find(w("rPr")), self.theme))
            for path in (f"{w('tcPr')}/{w('shd')}", f"{w('tblPr')}/{w('shd')}"):
                shd = st.find(path)
                if shd is not None:
                    shading = shading_colour(shd, self.theme)
        self._table_cache[key] = (props, shading)
        return props, shading

    def run_props(
        self,
        para_style: str | None,
        char_style: str | None,
        direct: RunProps,
        table_style: str | None = None,
    ) -> RunProps:
        props = self.doc_run
        if table_style is not None:
            props = props.merged(self.table(table_style)[0])
        props = props.merged(self.paragraph(para_style).run)
        props = props.merged(self.character(char_style))
        return props.merged(direct)

    def colour(self, props: RunProps) -> str | None:
        """The run's text colour as hex, "auto", or None if it cannot be resolved."""
        c = props.colour
        if c is None or c[0] == "auto":
            return "auto"
        if c[0] == "hex":
            return c[1]
        _, name, tint, shade, fallback = c
        resolved = self.theme.word_colour(name, tint, shade)
        if resolved:
            return resolved
        # The theme cannot be resolved. Word falls back to the stored value.
        return parse_hex(fallback)
