"""DOCX reader: raw XML parts in, styled TextSpans out.

Parses the package with zipfile + lxml, never python-docx: the object model
hides exactly the attributes that matter here (vanish, theme colours, frames).
"""

from __future__ import annotations

import posixpath
import re
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass, replace

from lxml import etree

from unseen.core.errors import ParseError
from unseen.core.models import (
    KIND_ALT_TEXT,
    KIND_COMMENT,
    KIND_DELETED,
    KIND_HEADER_FOOTER,
    KIND_METADATA,
    KIND_NOTE,
    KIND_TEXT,
    EffectiveStyle,
    TextSpan,
)
from unseen.detectors.base import DocumentContext
from unseen.readers.base import SafeZip, Source, parse_xml
from unseen.style.colour import auto_text_colour, contrast_ratio, parse_hex
from unseen.style.resolver import UNKNOWN, RunProps, StyleSheet, read_rpr, shading_colour
from unseen.style.theme import Theme

NS = {
    "w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
    "wp": "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "wps": "http://schemas.microsoft.com/office/word/2010/wordprocessingShape",
    "v": "urn:schemas-microsoft-com:vml",
    "o": "urn:schemas-microsoft-com:office:office",
    "mc": "http://schemas.openxmlformats.org/markup-compatibility/2006",
    "m": "http://schemas.openxmlformats.org/officeDocument/2006/math",
    "rel": "http://schemas.openxmlformats.org/package/2006/relationships",
    "cp": "http://schemas.openxmlformats.org/package/2006/metadata/core-properties",
    "dc": "http://purl.org/dc/elements/1.1/",
    "ep": "http://schemas.openxmlformats.org/officeDocument/2006/extended-properties",
    "cust": "http://schemas.openxmlformats.org/officeDocument/2006/custom-properties",
}
W = NS["w"]


def q(prefix: str, tag: str) -> str:
    return f"{{{NS[prefix]}}}{tag}"


def wq(tag: str) -> str:
    return f"{{{W}}}{tag}"


def wattr(el: etree._Element | None, name: str) -> str | None:
    return None if el is None else el.get(wq(name))


def local(el: etree._Element) -> str:
    return etree.QName(el).localname if isinstance(el.tag, str) else ""


def ns_of(el: etree._Element) -> str:
    return etree.QName(el).namespace or "" if isinstance(el.tag, str) else ""


EMU_PER_TWIP = 635
DEFAULT_PAGE = (12240, 15840)  # US Letter, twips
DEFAULT_MARGIN = 1440
BEHIND_WINDOW = 40  # paragraphs either side of a behind-text picture it may cover
_HEADER_FOOTER_RE = re.compile(r"^word/(header|footer)\d*\.xml$")

# Inline containers whose runs are part of the paragraph's text.
_INLINE_CONTAINERS = {
    "hyperlink",
    "ins",
    "moveTo",
    "smartTag",
    "customXml",
    "fldSimple",
    "dir",
    "bdo",
}
_DELETED_CONTAINERS = {"del", "moveFrom"}


@dataclass(frozen=True)
class Scope:
    source: str
    kind: str
    path: str
    table_style: str | None = None
    cell_shading: str | None = None
    container_bg: str | None = None  # text box fill; None = transparent
    offpage: dict | None = None


@dataclass
class Piece:
    text: str
    style: EffectiveStyle
    run_index: int
    deleted: bool
    flags: tuple  # (web_hidden, scale, spacing, behind_picture)


class DocxReader:
    format: str = "docx"
    extensions: tuple[str, ...] = (".docx", ".docm", ".dotx", ".dotm")

    def can_read(self, src: Source, head: bytes) -> bool:
        if not head.startswith(b"PK"):
            return False
        try:
            with src.open() as fh, zipfile.ZipFile(fh) as zf:
                return "word/document.xml" in zf.namelist()
        except (zipfile.BadZipFile, OSError):
            return False

    def read(self, src: Source, ctx: DocumentContext) -> Iterator[TextSpan]:
        with src.open() as fh, SafeZip(fh) as z:
            yield from _Walker(z, ctx).spans()


class _Walker:
    def __init__(self, z: SafeZip, ctx: DocumentContext) -> None:
        self.z = z
        self.ctx = ctx
        self.order = 0
        self.field_stack: list[str] = []
        self.counters: dict[str, int] = {}
        # Holds the elements themselves: lxml proxies are recreated (with new ids)
        # once nothing references them, so ids alone are not stable keys.
        self.near_behind: set[etree._Element] = set()

        doc_data = z.read("word/document.xml")
        if doc_data is None:
            raise ParseError("word/document.xml is missing")
        self.document = parse_xml(doc_data, "word/document.xml")
        if local(self.document) != "document":
            raise ParseError("word/document.xml has no w:document root")

        self.rels = self._rels("word/_rels/document.xml.rels")
        theme_part = self._rel_target("theme") or "word/theme/theme1.xml"
        self.settings = self._part("word/settings.xml")
        theme = self._part(theme_part)
        self.theme = Theme.from_parts(theme, self.settings)
        if theme is None:
            self.ctx.notes.append("no theme part: theme colours fall back to stored values")
        self.sheet = StyleSheet(
            self._part(self._rel_target("styles") or "word/styles.xml"), self.theme
        )

        body = self.document.find(wq("body"))
        sect = body.find(wq("sectPr")) if body is not None else None
        pg = sect.find(wq("pgSz")) if sect is not None else None
        mar = sect.find(wq("pgMar")) if sect is not None else None
        self.page = (_int(wattr(pg, "w"), DEFAULT_PAGE[0]), _int(wattr(pg, "h"), DEFAULT_PAGE[1]))
        self.margin = (
            _int(wattr(mar, "left"), DEFAULT_MARGIN),
            _int(wattr(mar, "top"), DEFAULT_MARGIN),
        )
        ctx.info["page_twips"] = self.page
        ctx.info["has_images"] = any(name.startswith("word/media/") for name in z.names()) or any(
            local(node) in ("blip", "imagedata") for node in self.document.iter()
        )
        self.page_bg = self._page_background()

    # -- package helpers ---------------------------------------------------

    def _part(self, name: str) -> etree._Element | None:
        data = self.z.read(name)
        if data is None:
            return None
        try:
            return parse_xml(data, name)
        except ParseError as exc:
            self.ctx.notes.append(str(exc))
            return None

    def _rels(self, name: str) -> list[tuple[str, str]]:
        root = self._part(name)
        if root is None:
            return []
        out = []
        for rel in root.iter(q("rel", "Relationship")):
            if rel.get("TargetMode") == "External":
                continue
            target = rel.get("Target", "")
            target = (
                target.lstrip("/") if target.startswith("/") else posixpath.join("word", target)
            )
            out.append((rel.get("Type", ""), posixpath.normpath(target)))
        return out

    def _rel_target(self, type_suffix: str) -> str | None:
        for rtype, target in self.rels:
            if rtype.endswith("/" + type_suffix):
                return target
        return None

    def _page_background(self) -> str | None:
        bg = self.document.find(wq("background"))
        if bg is None or self.settings is None:
            return None
        if self.settings.find(wq("displayBackgroundShape")) is None:
            return None
        tname = wattr(bg, "themeColor")
        if tname:
            resolved = self.theme.word_colour(
                tname, wattr(bg, "themeTint"), wattr(bg, "themeShade")
            )
            if resolved:
                return resolved
        val = wattr(bg, "color")
        if val and val.lower() == "auto":
            return None
        if bg.find(f".//{q('v', 'fill')}") is not None:
            return UNKNOWN  # a picture or gradient page background
        return parse_hex(val)

    # -- output helpers ----------------------------------------------------

    def _next(self) -> int:
        self.order += 1
        return self.order

    def _count(self, key: str) -> int:
        self.counters[key] = self.counters.get(key, 0) + 1
        return self.counters[key]

    def _span(
        self, text: str, source: str, locator: str, kind: str, block: str, **meta
    ) -> TextSpan:
        meta = {"kind": kind, "block": block, **meta}
        return TextSpan(text=text, source=source, locator=locator, order=self._next(), meta=meta)

    # -- top level ---------------------------------------------------------

    def spans(self) -> Iterator[TextSpan]:
        body = self.document.find(wq("body"))
        if body is not None:
            self._index_behind_pictures(body)
            yield from self._story(body, Scope("body", KIND_TEXT, "body"))

        referenced = {t for rtype, t in self.rels if rtype.endswith(("/header", "/footer"))}
        for name in sorted(n for n in self.z.names() if _HEADER_FOOTER_RE.match(n)):
            root = self._part(name)
            if root is None:
                continue
            source = posixpath.basename(name)[:-4]
            self._index_behind_pictures(root)
            scope = Scope(source, KIND_HEADER_FOOTER, source)
            for span in self._story(root, scope):
                if name not in referenced:
                    span.meta["orphan_part"] = name
                yield span

        for part, tag in (("word/footnotes.xml", "footnote"), ("word/endnotes.xml", "endnote")):
            root = self._part(part)
            if root is None:
                continue
            for note in root.findall(wq(tag)):
                if wattr(note, "type") in (
                    "separator",
                    "continuationSeparator",
                    "continuationNotice",
                ):
                    continue
                label = f"{tag}s > {tag} {wattr(note, 'id') or '?'}"
                yield from self._story(note, Scope(f"{tag}s", KIND_NOTE, label))

        yield from self._comments()
        yield from self._metadata()

        if self.sheet.cycles:
            self.ctx.notes.append(
                "style chain loops or runs too deep at: "
                + ", ".join(sorted(set(self.sheet.cycles)))
            )

    def _index_behind_pictures(self, root: etree._Element) -> None:
        """Remember paragraphs near large pictures placed behind the text."""
        paras = list(root.iter(wq("p")))
        page_area = self.page[0] * self.page[1]
        anchors: list[int] = []
        for i, p in enumerate(paras):
            for anchor in p.iter(q("wp", "anchor")):
                if anchor.get("behindDoc") not in ("1", "true"):
                    continue
                ext = anchor.find(q("wp", "extent"))
                cx = _int(ext.get("cx") if ext is not None else None, 0) / EMU_PER_TWIP
                cy = _int(ext.get("cy") if ext is not None else None, 0) / EMU_PER_TWIP
                if cx * cy >= 0.10 * page_area:
                    anchors.append(i)
            for shape in p.iter(q("v", "shape"), q("v", "rect")):
                if "z-index:-" in (shape.get("style") or "").replace(" ", ""):
                    anchors.append(i)
        for a in anchors:
            for j in range(max(0, a - BEHIND_WINDOW), min(len(paras), a + BEHIND_WINDOW + 1)):
                self.near_behind.add(paras[j])

    # -- block level ---------------------------------------------------------

    def _story(self, container: etree._Element, scope: Scope) -> Iterator[TextSpan]:
        for child in container:
            tag, ns = local(child), ns_of(child)
            if ns == W and tag == "p":
                yield from self._paragraph(child, scope)
            elif ns == W and tag == "tbl":
                yield from self._table(child, scope)
            elif ns == W and tag in ("sdt", "customXml"):
                content = child.find(wq("sdtContent")) if tag == "sdt" else child
                if content is not None:
                    yield from self._story(content, scope)
            elif ns == NS["mc"] and tag == "AlternateContent":
                chosen, fallback_span = self._choose(child, scope.path, scope)
                if fallback_span is not None:
                    yield fallback_span
                if chosen is not None:
                    yield from self._story(chosen, scope)

    def _table(self, tbl: etree._Element, scope: Scope) -> Iterator[TextSpan]:
        n = self._count(f"{scope.path}/table")
        tbl_pr = tbl.find(wq("tblPr"))
        style_id = wattr(tbl_pr.find(wq("tblStyle")) if tbl_pr is not None else None, "val")
        _, style_shading = self.sheet.table(style_id)
        tbl_shd = tbl_pr.find(wq("shd")) if tbl_pr is not None else None
        table_shading = (
            shading_colour(tbl_shd, self.theme) if tbl_shd is not None else style_shading
        )
        for r, tr in enumerate(tbl.findall(wq("tr")), 1):
            for c, tc in enumerate(tr.findall(wq("tc")), 1):
                tc_pr = tc.find(wq("tcPr"))
                shd = tc_pr.find(wq("shd")) if tc_pr is not None else None
                cell_shading = shading_colour(shd, self.theme) if shd is not None else None
                if cell_shading in (None, "none", "auto"):
                    cell_shading = table_shading
                sub = replace(
                    scope,
                    path=f"{scope.path} > table {n} > row {r} > cell {c}",
                    table_style=style_id or self.sheet.defaults.get("table"),
                    cell_shading=cell_shading,
                )
                yield from self._story(tc, sub)

    # -- paragraphs ----------------------------------------------------------

    def _paragraph(self, p: etree._Element, scope: Scope) -> Iterator[TextSpan]:
        n = self._count(f"{scope.path}/p")
        label = f"{scope.path} > paragraph {n}"
        ppr = p.find(wq("pPr"))
        pstyle = wattr(ppr.find(wq("pStyle")) if ppr is not None else None, "val")
        para = self.sheet.paragraph(pstyle)
        direct_shd = ppr.find(wq("shd")) if ppr is not None else None
        para_shading = (
            shading_colour(direct_shd, self.theme) if direct_shd is not None else para.shading
        )

        offpage = scope.offpage
        frame = ppr.find(wq("framePr")) if ppr is not None else None
        if frame is not None and offpage is None:
            offpage = self._frame_offpage(frame)

        ctx = {
            "pstyle": pstyle,
            "para_shading": para_shading,
            "scope": scope,
            "behind": p in self.near_behind,
            "label": label,
        }
        pieces: list[Piece] = []
        deferred: list[etree._Element] = []
        extra: list[TextSpan] = []
        run_counter = [0]
        self._inline(p, ctx, pieces, deferred, extra, run_counter, deleted=False)

        block = label
        yield from self._emit_pieces(pieces, scope, label, block, offpage)
        yield from extra
        for k, graphic in enumerate(deferred, 1):
            yield from self._graphic(graphic, scope, label, k)

    def _inline(
        self,
        el: etree._Element,
        ctx: dict,
        pieces: list[Piece],
        deferred: list[etree._Element],
        extra: list[TextSpan],
        run_counter: list[int],
        deleted: bool,
    ) -> None:
        for child in el:
            tag, ns = local(child), ns_of(child)
            if ns == W and tag == "r":
                run_counter[0] += 1
                self._run(child, ctx, pieces, deferred, run_counter[0], deleted)
            elif ns == NS["m"] and tag == "r":
                run_counter[0] += 1
                self._run(child, ctx, pieces, deferred, run_counter[0], deleted, math=True)
            elif ns == W and tag in _INLINE_CONTAINERS:
                self._inline(child, ctx, pieces, deferred, extra, run_counter, deleted)
            elif ns == W and tag == "sdt":
                content = child.find(wq("sdtContent"))
                if content is not None:
                    self._inline(content, ctx, pieces, deferred, extra, run_counter, deleted)
            elif ns == W and tag in _DELETED_CONTAINERS:
                self._inline(child, ctx, pieces, deferred, extra, run_counter, True)
            elif ns == NS["m"]:
                self._inline(child, ctx, pieces, deferred, extra, run_counter, deleted)
            elif ns == NS["mc"] and tag == "AlternateContent":
                chosen, fallback_span = self._choose(child, ctx["label"], ctx["scope"])
                if fallback_span is not None:
                    extra.append(fallback_span)
                if chosen is not None:
                    self._inline(chosen, ctx, pieces, deferred, extra, run_counter, deleted)

    def _run(
        self,
        r: etree._Element,
        ctx: dict,
        pieces: list[Piece],
        deferred: list[etree._Element],
        index: int,
        deleted: bool,
        math: bool = False,
    ) -> None:
        rpr = r.find(wq("rPr"))
        text: list[str] = []
        for child in r:
            tag, ns = local(child), ns_of(child)
            if ns == W and tag == "fldChar":
                kind = wattr(child, "fldCharType")
                if kind == "begin":
                    self.field_stack.append("code")
                elif kind == "separate" and self.field_stack:
                    self.field_stack[-1] = "result"
                elif kind == "end" and self.field_stack:
                    self.field_stack.pop()
                continue
            in_code = bool(self.field_stack) and self.field_stack[-1] == "code"
            if (ns == W and tag in ("t", "delText")) or (math and ns == NS["m"] and tag == "t"):
                if not in_code:
                    text.append(child.text or "")
            elif ns == W and tag == "tab":
                text.append("\t")
            elif ns == W and tag in ("br", "cr"):
                text.append("\n")
            elif ns == W and tag == "noBreakHyphen":
                text.append("-")
            elif (ns == W and tag in ("drawing", "pict", "object")) or (
                ns == NS["mc"] and tag == "AlternateContent"
            ):
                deferred.append(child)
        joined = "".join(text)
        if not joined:
            return

        direct = read_rpr(rpr, self.theme)
        rstyle = wattr(rpr.find(wq("rStyle")) if rpr is not None else None, "val")
        scope: Scope = ctx["scope"]
        props = self.sheet.run_props(ctx["pstyle"], rstyle, direct, scope.table_style)
        style = self._effective(props, ctx["para_shading"], scope)
        flags = (bool(props.web_hidden), props.scale, props.spacing, ctx["behind"])
        pieces.append(Piece(joined, style, index, deleted, flags))

    def _effective(self, props: RunProps, para_shading: str | None, scope: Scope) -> EffectiveStyle:
        size = props.size
        if props.complex_script and props.size_cs is not None:
            size = props.size_cs
        if size is None:
            size = 20  # ECMA-376 default: 10pt

        background: str | None = None
        for layer in (
            props.highlight,
            props.shading,
            para_shading,
            scope.cell_shading,
            scope.container_bg,
            self.page_bg,
            "FFFFFF",
        ):
            if layer in (None, "none", "auto"):
                continue
            background = None if layer == UNKNOWN else layer
            break

        colour = self.sheet.colour(props)
        if colour == "auto":
            colour = auto_text_colour(background) if background else "000000"
        ratio = contrast_ratio(colour, background) if colour and background else None
        return EffectiveStyle(
            colour=colour,
            background=background,
            size_half_points=size,
            vanish=bool(props.vanish),
            contrast_ratio=round(ratio, 3) if ratio is not None else None,
        )

    def _emit_pieces(
        self, pieces: list[Piece], scope: Scope, label: str, block: str, offpage: dict | None
    ) -> Iterator[TextSpan]:
        groups: list[list[Piece]] = []
        for piece in pieces:
            last = groups[-1][-1] if groups else None
            if (
                last is not None
                and last.style == piece.style
                and last.deleted == piece.deleted
                and last.flags == piece.flags
            ):
                groups[-1].append(piece)
            else:
                groups.append([piece])
        for group in groups:
            lo, hi = group[0].run_index, group[-1].run_index
            runs = f"run {lo}" if lo == hi else f"runs {lo}-{hi}"
            web_hidden, scale, spacing, behind = group[0].flags
            meta: dict = {}
            if web_hidden:
                meta["web_hidden"] = True
            if scale is not None and scale != 100:
                meta["scale_pct"] = scale
            if spacing:
                meta["spacing_twips"] = spacing
            if behind:
                meta["behind_picture"] = True
            if offpage:
                meta["offpage"] = offpage
            kind = KIND_DELETED if group[0].deleted else scope.kind
            span = self._span(
                "".join(pc.text for pc in group),
                scope.source,
                f"{label} > {runs}",
                kind,
                block,
                **meta,
            )
            yield replace(span, style=group[0].style)

    # -- drawings, text boxes, alternate content ----------------------------

    def _choose(
        self, alt: etree._Element, label: str, scope: Scope
    ) -> tuple[etree._Element | None, TextSpan | None]:
        """Pick the branch Word renders, and flag fallback text that differs from it."""
        choices = alt.findall(q("mc", "Choice"))
        fallback = alt.find(q("mc", "Fallback"))
        chosen = choices[0] if choices else fallback

        def text_of(el: etree._Element | None) -> str:
            if el is None:
                return ""
            return " ".join("".join(t.text or "" for t in el.iter(wq("t"))).split())

        span = None
        if chosen is not fallback and fallback is not None:
            fb_text = text_of(fallback)
            if fb_text and fb_text != text_of(chosen):
                span = self._span(
                    fb_text,
                    scope.source,
                    f"{label} > fallback content",
                    scope.kind,
                    f"{label} > fallback content",
                    alternate_fallback=True,
                )
        return chosen, span

    def _graphic(self, el: etree._Element, scope: Scope, label: str, k: int) -> Iterator[TextSpan]:
        alt_texts: list[str] = []
        boxes: list[etree._Element] = []
        fallback_spans: list[TextSpan] = []

        def visit(node: etree._Element) -> None:
            tag, ns = local(node), ns_of(node)
            if ns == NS["mc"] and tag == "AlternateContent":
                chosen, fb = self._choose(node, label, scope)
                if fb is not None:
                    fallback_spans.append(fb)
                if chosen is not None:
                    for child in chosen:
                        visit(child)
                return
            if ns == NS["wp"] and tag == "docPr":
                for attr in ("title", "descr"):
                    value = (node.get(attr) or "").strip()
                    if value and value not in alt_texts:
                        alt_texts.append(value)
            elif ns == NS["v"]:
                value = (node.get("alt") or node.get(q("o", "title")) or "").strip()
                if value and value not in alt_texts:
                    alt_texts.append(value)
            if ns == W and tag == "txbxContent":
                boxes.append(node)
                return
            for child in node:
                visit(child)

        visit(el)
        yield from fallback_spans
        where = f"{label} > drawing {k}"
        for text in alt_texts:
            yield self._span(text, scope.source, where, KIND_ALT_TEXT, where)
        for b, box in enumerate(boxes, 1):
            sub = replace(
                scope,
                path=f"{where} > text box {b}",
                container_bg=self._box_background(box),
                cell_shading=None,
                table_style=None,
                offpage=scope.offpage or self._anchor_offpage(box),
            )
            yield from self._story(box, sub)

    def _box_background(self, box: etree._Element) -> str | None:
        node = box.getparent()
        while node is not None:
            tag, ns = local(node), ns_of(node)
            if ns == NS["wps"] and tag == "wsp":
                return self._dml_fill(node)
            if ns == NS["v"] and tag in ("shape", "rect", "roundrect", "oval", "textbox"):
                if tag == "textbox":
                    node = node.getparent()
                    continue
                return self._vml_fill(node)
            node = node.getparent()
        return None

    def _dml_fill(self, wsp: etree._Element) -> str | None:
        sppr = wsp.find(q("wps", "spPr"))
        if sppr is not None:
            for child in sppr:
                tag = local(child)
                if tag == "noFill":
                    return None
                if tag == "solidFill":
                    resolved = self.theme.drawing_colour(child[0]) if len(child) else None
                    return resolved or UNKNOWN
                if tag in ("gradFill", "blipFill", "pattFill", "grpFill"):
                    return UNKNOWN
        ref = wsp.find(f"{q('wps', 'style')}/{q('a', 'fillRef')}")
        if ref is not None and ref.get("idx", "0") != "0":
            if ref.get("idx") == "1" and len(ref):
                return self.theme.drawing_colour(ref[0]) or UNKNOWN
            return UNKNOWN
        return None

    def _vml_fill(self, shape: etree._Element) -> str | None:
        if (shape.get("filled") or "").lower() in ("f", "false"):
            return None
        fill = shape.find(q("v", "fill"))
        if fill is not None and (fill.get("type") or "solid") != "solid":
            return UNKNOWN
        raw = (shape.get("fillcolor") or "white").split()[0].lower()
        named = {"white": "FFFFFF", "black": "000000"}
        if raw in named:
            return named[raw]
        if re.fullmatch(r"#[0-9a-f]{3}", raw):
            return "".join(c * 2 for c in raw[1:]).upper()
        return parse_hex(raw) or UNKNOWN

    # -- off-page positioning -------------------------------------------------

    def _is_off(self, x: float, y: float, width: float, height: float) -> bool:
        pw, ph = self.page
        return x + width <= 0 or y + height <= 0 or x >= pw or y >= ph

    def _frame_offpage(self, frame: etree._Element) -> dict | None:
        x, y = wattr(frame, "x"), wattr(frame, "y")
        if x is None and y is None:
            return None
        ax = _int(x, 0) + (0 if wattr(frame, "hAnchor") == "page" else self.margin[0])
        ay = _int(y, 0) + (0 if wattr(frame, "vAnchor") == "page" else self.margin[1])
        width = _int(wattr(frame, "w"), 2880)
        height = _int(wattr(frame, "h"), 720)
        if self._is_off(ax, ay, width, height):
            return {"how": "frame", "x_twips": ax, "y_twips": ay, "page_twips": list(self.page)}
        return None

    def _anchor_offpage(self, box: etree._Element) -> dict | None:
        node = box.getparent()
        while node is not None and not (ns_of(node) == NS["wp"] and local(node) == "anchor"):
            node = node.getparent()
        if node is None:
            return None
        pos: list[float] = []
        for axis, margin in (("positionH", self.margin[0]), ("positionV", self.margin[1])):
            el = node.find(q("wp", axis))
            off = el.find(q("wp", "posOffset")) if el is not None else None
            if off is None or off.text is None:
                return None  # aligned, not offset: on the page
            twips = _int(off.text, 0) / EMU_PER_TWIP
            if el is not None and el.get("relativeFrom") != "page":
                twips += margin
            pos.append(twips)
        ext = node.find(q("wp", "extent"))
        width = _int(ext.get("cx") if ext is not None else None, 0) / EMU_PER_TWIP
        height = _int(ext.get("cy") if ext is not None else None, 0) / EMU_PER_TWIP
        if self._is_off(pos[0], pos[1], width, height):
            return {
                "how": "anchor",
                "x_twips": round(pos[0]),
                "y_twips": round(pos[1]),
                "page_twips": list(self.page),
            }
        return None

    # -- comments and metadata -------------------------------------------------

    def _comments(self) -> Iterator[TextSpan]:
        root = self._part(self._rel_target("comments") or "word/comments.xml")
        if root is None:
            return
        for comment in root.findall(wq("comment")):
            paras = ["".join(t.text or "" for t in p.iter(wq("t"))) for p in comment.iter(wq("p"))]
            text = "\n".join(paras).strip()
            if not text:
                continue
            cid = wattr(comment, "id") or "?"
            where = f"comments > comment {cid}"
            yield self._span(
                text, "comments", where, KIND_COMMENT, where, author=wattr(comment, "author")
            )

    def _metadata(self) -> Iterator[TextSpan]:
        core = self._part("docProps/core.xml")
        if core is not None:
            fields = [
                ("dc", "title"),
                ("dc", "subject"),
                ("dc", "description"),
                ("cp", "keywords"),
                ("cp", "category"),
                ("cp", "contentStatus"),
                ("dc", "creator"),
                ("cp", "lastModifiedBy"),
            ]
            for prefix, tag in fields:
                el = core.find(q(prefix, tag))
                text = (el.text or "").strip() if el is not None else ""
                # Author names are short and expected; only a long one is worth showing.
                if not text or (tag in ("creator", "lastModifiedBy") and len(text) <= 64):
                    continue
                where = f"docProps/core.xml > {tag}"
                yield self._span(text, "docProps", where, KIND_METADATA, where, property=tag)

        app = self._part("docProps/app.xml")
        if app is not None:
            for tag in ("Company", "Manager", "HyperlinkBase"):
                el = app.find(q("ep", tag))
                text = (el.text or "").strip() if el is not None else ""
                if text:
                    where = f"docProps/app.xml > {tag}"
                    yield self._span(text, "docProps", where, KIND_METADATA, where, property=tag)

        custom = self._part("docProps/custom.xml")
        if custom is not None:
            for prop in custom.findall(q("cust", "property")):
                name = prop.get("name") or "?"
                text = " ".join((c.text or "").strip() for c in prop).strip()
                if text:
                    where = f"docProps/custom.xml > {name}"
                    yield self._span(
                        text, "docProps", where, KIND_METADATA, where, property=name, custom=True
                    )


def _int(value: str | None, default: int) -> int:
    if value is None:
        return default
    try:
        return int(float(value))
    except ValueError:
        return default
