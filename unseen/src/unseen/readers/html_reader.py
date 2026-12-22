"""HTML: inline styles, simple <style> rules, the hidden attribute, comments, alt text.

What a browser shows depends on the whole CSS cascade, on scripts and on
external stylesheets. This reader evaluates only what it can be sure of:
style attributes, presentational attributes (bgcolor, <font color>), and
<style> rules whose selector is a tag, class or id, or a compound of those.
Everything else is ignored. If an ignored rule could set a background, such as
an external stylesheet, a complex selector or an @media block, then a background
is trusted only where the page sets it explicitly. Otherwise it is unknown, and
the contrast check abstains rather than guesses.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, replace

from lxml import etree
from lxml import html as lxml_html

from unseen.core.errors import ParseError
from unseen.core.models import (
    KIND_ALT_TEXT,
    KIND_COMMENT,
    KIND_METADATA,
    KIND_TEXT,
    EffectiveStyle,
    TextSpan,
)
from unseen.detectors.base import DocumentContext
from unseen.readers.base import Source
from unseen.style.colour import blend, contrast_ratio, from_rgb

MAX_HTML_BYTES = 64 * 1024 * 1024
MAX_DEPTH = 256
MAX_RULES = 20_000

BLOCK_TAGS = frozenset(
    [
        "address",
        "article",
        "aside",
        "blockquote",
        "body",
        "caption",
        "dd",
        "details",
        "dialog",
        "div",
        "dl",
        "dt",
        "fieldset",
        "figcaption",
        "figure",
        "footer",
        "form",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "header",
        "hr",
        "li",
        "main",
        "nav",
        "ol",
        "p",
        "pre",
        "section",
        "summary",
        "table",
        "tbody",
        "td",
        "tfoot",
        "th",
        "thead",
        "tr",
        "ul",
    ]
)
# Elements whose content is code or embedded media, not text.
SKIP_TAGS = frozenset(["script", "style", "iframe", "object", "embed", "canvas", "head"])
# Inline elements rarely get a background from layout CSS (see the module docstring).
INLINE_TAGS = frozenset(
    [
        "a",
        "abbr",
        "b",
        "bdi",
        "bdo",
        "big",
        "cite",
        "code",
        "del",
        "dfn",
        "em",
        "font",
        "i",
        "ins",
        "kbd",
        "label",
        "mark",
        "q",
        "s",
        "samp",
        "small",
        "span",
        "strike",
        "strong",
        "sub",
        "sup",
        "time",
        "tt",
        "u",
        "var",
    ]
)
META_NAMES = re.compile(
    r"^(description|keywords|author|subject|abstract|summary|topic|"
    r"og:(title|description)|twitter:(title|description)|(dc|dcterms)\.[a-z]+)$",
    re.IGNORECASE,
)

NAMED_COLOURS = {
    "black": "000000",
    "white": "FFFFFF",
    "red": "FF0000",
    "green": "008000",
    "blue": "0000FF",
    "yellow": "FFFF00",
    "cyan": "00FFFF",
    "aqua": "00FFFF",
    "magenta": "FF00FF",
    "fuchsia": "FF00FF",
    "gray": "808080",
    "grey": "808080",
    "silver": "C0C0C0",
    "maroon": "800000",
    "olive": "808000",
    "lime": "00FF00",
    "navy": "000080",
    "purple": "800080",
    "teal": "008080",
    "orange": "FFA500",
    "whitesmoke": "F5F5F5",
    "snow": "FFFAFA",
    "ivory": "FFFFF0",
    "ghostwhite": "F8F8FF",
    "floralwhite": "FFFAF0",
    "mintcream": "F5FFFA",
    "azure": "F0FFFF",
    "aliceblue": "F0F8FF",
    "seashell": "FFF5EE",
    "linen": "FAF0E6",
    "beige": "F5F5DC",
    "lightgray": "D3D3D3",
    "lightgrey": "D3D3D3",
    "gainsboro": "DCDCDC",
    "darkgray": "A9A9A9",
    "darkgrey": "A9A9A9",
    "dimgray": "696969",
    "dimgrey": "696969",
    "lightyellow": "FFFFE0",
    "cornsilk": "FFF8DC",
    "honeydew": "F0FFF0",
    "lavender": "E6E6FA",
    "lavenderblush": "FFF0F5",
    "oldlace": "FDF5E6",
    "papayawhip": "FFEFD5",
    "darkblue": "00008B",
    "darkred": "8B0000",
    "darkgreen": "006400",
    "brown": "A52A2A",
    "pink": "FFC0CB",
    "gold": "FFD700",
}
_FONT_KEYWORDS = {
    "xx-small": 9.0, "x-small": 10.0, "small": 13.0, "medium": 16.0, "large": 18.0,
    "x-large": 24.0, "xx-large": 32.0, "xxx-large": 48.0,
}  # fmt: skip
_FONT_ATTR_SIZES = {1: 10.0, 2: 13.0, 3: 16.0, 4: 18.0, 5: 24.0, 6: 32.0, 7: 48.0}

_LENGTH = re.compile(r"^(-?\d*\.?\d+)(px|pt|em|rem|%|vw|vh|cm|mm|in)?$")
_SELECTOR = re.compile(r"^(?P<tag>[a-zA-Z][\w-]*|\*)?(?P<rest>(?:[.#][\w-]+)*)$")
_CHARSET = re.compile(rb"""<meta[^>]+charset\s*=\s*["']?([\w-]+)""", re.IGNORECASE)
_WS = re.compile(r"\s+")
_IMAGE = re.compile(r"url\(|gradient\(|image-set\(|image\(", re.IGNORECASE)


# ---------------------------------------------------------------------------
# CSS values


def parse_colour(value: str) -> tuple[str, float] | None:
    """A CSS colour as (hex6, alpha), or None if it is not one this reader understands."""
    v = value.strip().lower()
    if v == "transparent":
        return ("000000", 0.0)
    if v in NAMED_COLOURS:
        return (NAMED_COLOURS[v], 1.0)
    if v.startswith("#"):
        h = v[1:]
        if len(h) in (3, 4) and all(c in "0123456789abcdef" for c in h):
            h = "".join(c * 2 for c in h)
        if len(h) in (6, 8) and all(c in "0123456789abcdef" for c in h):
            alpha = int(h[6:8], 16) / 255 if len(h) == 8 else 1.0
            return (h[:6].upper(), alpha)
        return None
    m = re.match(r"^rgba?\(([^)]*)\)$", v)
    if m:
        parts = [p for p in re.split(r"[\s,/]+", m.group(1).strip()) if p]
        if len(parts) not in (3, 4):
            return None
        try:
            rgb = [float(p[:-1]) * 2.55 if p.endswith("%") else float(p) for p in parts[:3]]
            alpha = 1.0
            if len(parts) == 4:
                a = parts[3]
                alpha = float(a[:-1]) / 100 if a.endswith("%") else float(a)
        except ValueError:
            return None
        return (from_rgb(*rgb), max(0.0, min(1.0, alpha)))
    return None


def _colour_in(value: str) -> tuple[str, float] | None:
    """The first colour token in a shorthand such as `background: #fff no-repeat`."""
    direct = parse_colour(value)
    if direct is not None:
        return direct
    for token in re.findall(r"rgba?\([^)]*\)|#[0-9a-fA-F]{3,8}\b|[a-zA-Z]+", value):
        found = parse_colour(token)
        if found is not None:
            return found
    return None


def parse_length(value: str, font_px: float, parent_px: float | None = None) -> float | None:
    """A CSS length in px. Percentages are of parent_px (font sizes) or unknown."""
    m = _LENGTH.match(value.strip().lower())
    if not m:
        return None
    n = float(m.group(1))
    unit = m.group(2) or ("px" if n == 0 else "")
    factor = {
        "px": 1.0,
        "pt": 4 / 3,
        "em": font_px,
        "rem": 16.0,
        "cm": 96 / 2.54,
        "mm": 96 / 25.4,
        "in": 96.0,
        "vw": 19.2,  # 1920px-wide screen
        "vh": 10.8,
    }.get(unit)
    if unit == "%":
        return None if parent_px is None else n * parent_px / 100
    return None if factor is None else n * factor


def parse_declarations(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for decl in text.split(";"):
        name, sep, value = decl.partition(":")
        if not sep:
            continue
        value = re.sub(r"!\s*important\s*$", "", value.strip(), flags=re.IGNORECASE).strip()
        if name.strip() and value:
            out[name.strip().lower()] = value
    return out


_BG_PROPS = ("background", "background-color", "background-image")


@dataclass(frozen=True)
class _Rule:
    specificity: tuple[int, int, int]
    order: int
    tag: str | None
    ids: tuple[str, ...]
    classes: tuple[str, ...]
    decls: dict[str, str]


class StyleRules:
    """The simple-selector subset of a page's <style> blocks."""

    def __init__(self) -> None:
        self.by_key: dict[str, list[_Rule]] = {}
        self.count = 0
        self.backgrounds_incomplete = False  # an ignored rule might set a background
        self.ignored = 0

    def add_stylesheet(self, css: str) -> None:
        css = re.sub(r"/\*.*?\*/", "", css, flags=re.DOTALL)
        if "@import" in css:
            self.backgrounds_incomplete = True
        # Drop @-blocks (media queries, keyframes, font-face) with one level of nesting.
        while True:
            m = re.search(r"@[\w-]+[^{;]*\{(?:[^{}]*\{[^{}]*\})*[^{}]*\}", css)
            if not m:
                break
            if any(p in m.group(0).lower() for p in _BG_PROPS):
                self.backgrounds_incomplete = True
            css = css[: m.start()] + css[m.end() :]
        for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
            decls = parse_declarations(body)
            if not decls:
                continue
            for selector in selectors.split(","):
                self._add(selector.strip(), decls)

    def _add(self, selector: str, decls: dict[str, str]) -> None:
        m = _SELECTOR.match(selector)
        if not selector or not m or self.count >= MAX_RULES:
            self.ignored += 1
            if any(p in decls for p in _BG_PROPS):
                self.backgrounds_incomplete = True
            return
        tag = m.group("tag")
        tag = None if tag in (None, "*") else tag.lower()
        rest = m.group("rest") or ""
        ids = tuple(re.findall(r"#([\w-]+)", rest))
        classes = tuple(re.findall(r"\.([\w-]+)", rest))
        rule = _Rule(
            (len(ids), len(classes), 1 if tag else 0), self.count, tag, ids, classes, decls
        )
        self.count += 1
        key = f"#{ids[0]}" if ids else f".{classes[0]}" if classes else (tag or "*")
        self.by_key.setdefault(key, []).append(rule)

    def match(self, tag: str, el_id: str | None, classes: list[str]) -> dict[str, str]:
        candidates: list[_Rule] = list(self.by_key.get(tag, ())) + list(self.by_key.get("*", ()))
        for c in classes:
            candidates.extend(self.by_key.get(f".{c}", ()))
        if el_id:
            candidates.extend(self.by_key.get(f"#{el_id}", ()))
        out: dict[str, str] = {}
        seen: set[int] = set()
        for rule in sorted(candidates, key=lambda r: (r.specificity, r.order)):
            if rule.order in seen:
                continue
            seen.add(rule.order)
            if rule.tag and rule.tag != tag:
                continue
            if rule.ids and (len(set(rule.ids)) > 1 or rule.ids[0] != el_id):
                continue
            if not set(rule.classes) <= set(classes):
                continue
            out.update(rule.decls)
        return out


# ---------------------------------------------------------------------------
# The computed state that flows down the tree


@dataclass(frozen=True)
class _State:
    colour: str | None = "000000"  # None: unknown
    colour_alpha: float = 1.0
    background: str | None = "FFFFFF"  # None: unknown (an image, or CSS we cannot see)
    font_px: float = 16.0
    opacity: float = 1.0
    hidden: str | None = None  # why: "display:none", "the hidden attribute", ...
    invisible: bool = False  # visibility:hidden (inherited, but can be undone)
    offscreen: str | None = None  # the declaration that moved it off the screen
    screen_reader: bool = False  # the visually-hidden accessibility pattern


def _hidden_reason(tag: str, el: etree._Element, decls: dict[str, str]) -> str | None:
    display = decls.get("display", "").lower()
    if display == "none":
        return "display:none"
    if el.get("hidden") is not None and not display:
        return "the hidden attribute"
    if decls.get("mso-hide", "").lower() == "all":
        return "mso-hide:all"
    overflow = decls.get("overflow", "").lower()
    if overflow == "hidden":
        for prop in ("max-height", "height", "max-width", "width"):
            if prop in decls and parse_length(decls[prop], 16.0) == 0:
                return f"{prop}:0 with overflow:hidden"
    return None


def _visually_hidden(decls: dict[str, str]) -> bool:
    """The screen-reader-only pattern: absolutely positioned and clipped to nothing."""
    if decls.get("position", "").lower() not in ("absolute", "fixed"):
        return False
    clip = decls.get("clip", "").replace(" ", "").lower()
    clip_path = decls.get("clip-path", "").replace(" ", "").lower()
    if clip.startswith("rect(") and re.fullmatch(r"rect\((0|1px)(,?(0|1px)){3}\)", clip):
        return True
    if clip_path in ("inset(50%)", "inset(100%)", "circle(0)", "polygon(0000)"):
        return True
    w, h = decls.get("width"), decls.get("height")
    if w and h and decls.get("overflow", "").lower() == "hidden":
        wp, hp = parse_length(w, 16.0), parse_length(h, 16.0)
        return wp is not None and hp is not None and wp <= 1 and hp <= 1
    return False


def _offscreen(decls: dict[str, str], font_px: float) -> str | None:
    positioned = decls.get("position", "").lower() in ("absolute", "fixed", "relative")
    props = ["text-indent", "margin-left", "margin-top"]
    if positioned:
        props += ["left", "top", "right"]
    for prop in props:
        if prop in decls:
            px = parse_length(decls[prop], font_px)
            if px is not None and px <= -999:
                return f"{prop}:{decls[prop]}"
    return None


def _font_px(decls: dict[str, str], parent_px: float) -> float:
    value = decls.get("font-size")
    if value is None and "font" in decls:
        m = re.search(r"(?:^|\s)(\d*\.?\d+(?:px|pt|em|rem|%))(?:/\S+)?\s", decls["font"] + " ")
        value = m.group(1) if m else None
    if value is None:
        return parent_px
    v = value.strip().lower()
    if v in _FONT_KEYWORDS:
        return _FONT_KEYWORDS[v]
    if v == "smaller":
        return parent_px / 1.2
    if v == "larger":
        return parent_px * 1.2
    px = parse_length(v, parent_px, parent_px)
    return parent_px if px is None or px < 0 else px


# ---------------------------------------------------------------------------
# The reader


class HtmlReader:
    format: str = "html"
    extensions: tuple[str, ...] = (".html", ".htm", ".xhtml")

    def can_read(self, src: Source, head: bytes) -> bool:
        start = head.lstrip(b"\xef\xbb\xbf \t\r\n").lower()
        if start.startswith((b"<!doctype html", b"<html")):
            return True
        return src.suffix in self.extensions and b"\x00" not in head[:1024]

    def read(self, src: Source, ctx: DocumentContext) -> Iterator[TextSpan]:
        text = _decode(src.read_bytes(MAX_HTML_BYTES), ctx)
        if not text.strip():
            return
        parser = lxml_html.HTMLParser(
            remove_comments=False,
            remove_pis=True,
            no_network=True,
            huge_tree=False,
            recover=True,
        )
        try:
            root = lxml_html.document_fromstring(text, parser=parser)
        except (etree.ParserError, ValueError) as exc:
            raise ParseError(f"not readable HTML: {exc}") from exc
        yield from _HtmlWalker(root, ctx).spans()


def _decode(data: bytes, ctx: DocumentContext) -> str:
    if data.startswith(b"\xef\xbb\xbf"):
        return data[3:].decode("utf-8", errors="replace")
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    m = _CHARSET.search(data[:4096])
    if m:
        try:
            return data.decode(m.group(1).decode("ascii"), errors="replace")
        except LookupError:
            ctx.notes.append(f"unknown charset {m.group(1)!r}: read as UTF-8")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        ctx.notes.append("not valid UTF-8 and no charset declared: read as Windows-1252")
        return data.decode("cp1252", errors="replace")


class _HtmlWalker:
    def __init__(self, root: etree._Element, ctx: DocumentContext) -> None:
        self.root = root
        self.ctx = ctx
        self.order = 0
        self.blocks = 0
        self.images = 0
        self.rules = StyleRules()
        self.external_css = False
        self.pending: list[tuple[str, _State, str]] = []  # (text, state, block) to merge
        self.text_n: dict[str, int] = {}

    # -- setup ---------------------------------------------------------------

    def _collect_css(self) -> None:
        for el in self.root.iter("style"):
            self.rules.add_stylesheet(el.text or "")
        for el in self.root.iter("link"):
            if "stylesheet" in (el.get("rel") or "").lower():
                self.external_css = True
        if self.external_css or self.rules.backgrounds_incomplete:
            self.ctx.notes.append(
                "the page uses CSS this reader does not evaluate (external stylesheets or "
                "complex selectors): backgrounds are trusted only where set explicitly"
            )

    @property
    def _bg_incomplete(self) -> bool:
        return self.external_css or self.rules.backgrounds_incomplete

    # -- output --------------------------------------------------------------

    def _next(self) -> int:
        self.order += 1
        return self.order

    def _emit(self, text: str, state: _State, block: str) -> TextSpan | None:
        text = _WS.sub(" ", text)
        if not text.strip():
            return None
        n = self.text_n[block] = self.text_n.get(block, 0) + 1
        meta: dict = {"kind": KIND_TEXT, "block": block}
        alpha = state.opacity * state.colour_alpha
        if alpha < 1:
            meta["alpha"] = round(alpha, 3)
        if state.hidden:
            meta["css_hidden"] = state.hidden
        elif state.invisible:
            meta["css_hidden"] = "visibility:hidden"
        elif state.offscreen:
            meta["offpage"] = {"how": "css", "declaration": state.offscreen}
        elif state.screen_reader:
            meta["kind"] = KIND_ALT_TEXT
            meta["screen_reader"] = True
        colour = state.colour
        bg = state.background
        ratio = None
        if colour is not None and bg is not None:
            shown = blend(colour, bg, state.colour_alpha) if state.colour_alpha < 1 else colour
            ratio = contrast_ratio(shown, bg)
        style = EffectiveStyle(
            colour=colour,
            background=bg,
            size_half_points=round(state.font_px * 1.5),
            vanish=False,
            contrast_ratio=ratio,
        )
        return TextSpan(
            text=text,
            source="body",
            locator=f"{block} > text {n}",
            order=self._next(),
            style=style,
            meta=meta,
        )

    def _flush(self) -> Iterator[TextSpan]:
        if not self.pending:
            return
        text = "".join(t for t, _, _ in self.pending)
        _, state, block = self.pending[0]
        self.pending = []
        span = self._emit(text, state, block)
        if span is not None:
            yield span

    def _text(self, text: str | None, state: _State, block: str) -> Iterator[TextSpan]:
        if not text:
            return
        if self.pending and (self.pending[0][1] != state or self.pending[0][2] != block):
            yield from self._flush()
        self.pending.append((text, state, block))

    # -- the walk ------------------------------------------------------------

    def spans(self) -> Iterator[TextSpan]:
        self._collect_css()
        yield from self._head()
        body = self.root.find("body")
        start = body if body is not None else self.root
        state = _State(background=None if self._bg_incomplete else "FFFFFF")
        if start is not self.root:
            state = self._apply(self.root, "html", self._decls(self.root, "html"), state)
        yield from self._walk(start, state, "body", 0)
        yield from self._flush()

    def _head(self) -> Iterator[TextSpan]:
        head = self.root.find("head")
        if head is None:
            return
        title = head.find("title")
        if title is not None and (title.text or "").strip():
            yield self._meta_span("title", title.text or "")
        for el in head.iter("meta"):
            name = el.get("name") or el.get("property") or ""
            content = el.get("content") or ""
            if META_NAMES.match(name) and content.strip():
                yield self._meta_span(name.lower(), content)

    def _meta_span(self, prop: str, text: str) -> TextSpan:
        return TextSpan(
            text=_WS.sub(" ", text).strip(),
            source="head",
            locator=f"head > {prop}",
            order=self._next(),
            meta={"kind": KIND_METADATA, "property": prop, "block": f"head > {prop}"},
        )

    def _decls(self, el: etree._Element, tag: str) -> dict[str, str]:
        decls: dict[str, str] = {}
        # Presentational attributes come first: any CSS overrides them.
        bgcolor = el.get("bgcolor")
        if bgcolor:
            decls["background-color"] = bgcolor
        if tag == "font":
            if el.get("color"):
                decls["color"] = el.get("color") or ""
            size = (el.get("size") or "").strip()
            if size.isdigit() and int(size) in _FONT_ATTR_SIZES:
                decls["font-size"] = f"{_FONT_ATTR_SIZES[int(size)]}px"
        if tag == "body" and el.get("text"):
            decls["color"] = el.get("text") or ""
        classes = (el.get("class") or "").split()
        decls.update(self.rules.match(tag, el.get("id"), classes))
        decls.update(parse_declarations(el.get("style") or ""))
        return decls

    def _apply(self, el: etree._Element, tag: str, decls: dict[str, str], parent: _State) -> _State:
        state = parent
        font_px = _font_px(decls, parent.font_px)
        if font_px != parent.font_px:
            state = replace(state, font_px=font_px)

        if "color" in decls:
            value = decls["color"].strip().lower()
            if value not in ("inherit", "currentcolor", "initial", "unset"):
                found = parse_colour(value)
                state = replace(
                    state,
                    colour=found[0] if found else None,
                    colour_alpha=found[1] if found else 1.0,
                )

        bg_value = decls.get("background-color") or decls.get("background")
        if decls.get("background-image", "none").lower() != "none" or (
            bg_value and _IMAGE.search(bg_value)
        ):
            state = replace(state, background=None)  # a picture: abstain
        elif bg_value:
            found = _colour_in(bg_value)
            if found is None:
                if bg_value.strip().lower() not in ("none", "inherit", "initial", "unset"):
                    state = replace(state, background=None)
            elif found[1] >= 0.999:
                state = replace(state, background=found[0])
            elif found[1] > 0.001:
                below = parent.background
                state = replace(
                    state, background=blend(found[0], below, found[1]) if below else None
                )
        elif self._bg_incomplete and tag not in INLINE_TAGS and el is not self.root:
            # A block-level element may get a background from CSS we did not evaluate.
            state = replace(state, background=None)

        if "opacity" in decls:
            try:
                opacity = float(decls["opacity"].strip().rstrip("%"))
                if decls["opacity"].strip().endswith("%"):
                    opacity /= 100
                state = replace(state, opacity=state.opacity * max(0.0, min(1.0, opacity)))
            except ValueError:
                pass

        visibility = decls.get("visibility", "").lower()
        if visibility in ("hidden", "collapse"):
            state = replace(state, invisible=True)
        elif visibility == "visible":
            state = replace(state, invisible=False)

        if state.hidden is None:
            reason = "<template>" if tag == "template" else _hidden_reason(tag, el, decls)
            if reason:
                state = replace(state, hidden=reason)
        if state.offscreen is None:
            off = _offscreen(decls, state.font_px)
            if off:
                state = replace(state, offscreen=off)
        if not state.screen_reader and _visually_hidden(decls):
            state = replace(state, screen_reader=True)
        return state

    def _walk(
        self, el: etree._Element, parent: _State, block: str, depth: int
    ) -> Iterator[TextSpan]:
        tag = el.tag.lower() if isinstance(el.tag, str) else ""
        if tag in BLOCK_TAGS and el is not self.root:
            yield from self._flush()
            self.blocks += 1
            block = f"body > block {self.blocks} (<{tag}>)"
        state = self._apply(el, tag, self._decls(el, tag), parent)

        if tag in ("img", "area") or (tag == "input" and (el.get("type") or "") == "image"):
            self.ctx.info["has_images"] = True
            alt = (el.get("alt") or "").strip()
            if alt:
                yield from self._flush()
                self.images += 1
                where = f"{block} > image {self.images}"
                yield TextSpan(
                    text=_WS.sub(" ", alt),
                    source="body",
                    locator=where,
                    order=self._next(),
                    meta={"kind": KIND_ALT_TEXT, "block": where},
                )

        if tag not in SKIP_TAGS:
            if depth >= MAX_DEPTH:
                if depth == MAX_DEPTH:
                    self.ctx.notes.append("markup nested more than 256 levels deep: not read")
            else:
                yield from self._text(el.text, state, block)
                for child in el:
                    if child.tag is etree.Comment:
                        yield from self._comment(child, block)
                    elif isinstance(child.tag, str):
                        yield from self._walk(child, state, block, depth + 1)
                    yield from self._text(child.tail, state, block)

        if tag in BLOCK_TAGS:
            yield from self._flush()

    def _comment(self, el: etree._Element, block: str) -> Iterator[TextSpan]:
        text = (el.text or "").strip()
        # Outlook conditional comments hold markup that Outlook renders: not a comment.
        if not text or text.startswith(("[if", "<![endif]", "[endif]")):
            return
        yield from self._flush()
        where = f"{block} > comment"
        yield TextSpan(
            text=_WS.sub(" ", text),
            source="comments",
            locator=where,
            order=self._next(),
            meta={"kind": KIND_COMMENT, "block": where},
        )
