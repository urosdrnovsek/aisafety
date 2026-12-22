"""PDF reader on pdfminer.six (MIT), with the interpreter extended where it falls short.

pdfminer does not expose the text render mode, ignores ExtGState opacity
(its do_gs is a stub) and does not track optional content. This module adds
all three, records painting order (text, filled shapes, images) so the
background under each character is known, and resets nothing it should
inherit into form XObjects.
"""

from __future__ import annotations

import logging
import re
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass, field

from pdfminer.converter import PDFLayoutAnalyzer
from pdfminer.layout import LTChar
from pdfminer.pdfcolor import PDFColorSpace
from pdfminer.pdfdocument import PDFDocument, PDFPasswordIncorrect
from pdfminer.pdfinterp import PDFGraphicState, PDFPageInterpreter, PDFResourceManager
from pdfminer.pdfpage import PDFPage
from pdfminer.pdfparser import PDFParser
from pdfminer.pdftypes import PDFObjRef, PDFStream, resolve1
from pdfminer.psparser import PSLiteral, literal_name
from pdfminer.utils import apply_matrix_pt, decode_text

from unseen.core.errors import ParseError
from unseen.core.models import (
    KIND_ALT_TEXT,
    KIND_ANNOTATION,
    KIND_ATTACHMENT,
    KIND_METADATA,
    KIND_TEXT,
    EffectiveStyle,
    TextSpan,
)
from unseen.core.text import is_invisible, strip_invisible
from unseen.detectors.base import DocumentContext
from unseen.readers.base import Source, parse_xml
from unseen.style.colour import blend, cmyk_to_hex, contrast_ratio, from_unit_rgb

MAX_PAGES = 2000
MAX_SHAPES_PER_PAGE = 5000
WHITE = "FFFFFF"
UNKNOWN_BG = "unknown"


# -- interpreter and device -----------------------------------------------------


class _GState(PDFGraphicState):
    def __init__(self) -> None:
        super().__init__()
        self.fill_alpha: float = 1.0
        self.stroke_alpha: float = 1.0

    def copy(self) -> _GState:
        obj = _GState()
        obj.__dict__.update(self.__dict__)
        return obj


@dataclass
class _Char:
    text: str
    bbox: tuple[float, float, float, float]
    size: float
    render: int
    colour: str | None
    alpha: float
    layer: str | None
    scaling: float
    seq: int


@dataclass
class _Shape:
    bbox: tuple[float, float, float, float]
    colour: str | None  # None: not a flat colour (pattern, unknown space)
    alpha: float
    seq: int
    image: bool = False


@dataclass
class _PageRecords:
    chars: list[_Char] = field(default_factory=list)
    shapes: list[_Shape] = field(default_factory=list)
    shapes_dropped: int = 0
    # (ActualText, first char index, end char index) for each /Span with /ActualText.
    actual_texts: list[tuple[str, int, int]] = field(default_factory=list)


@dataclass
class _Marked:
    layer: str | None
    actual_text: str | None
    start: int


def _colour(value: object, cs: PDFColorSpace | None) -> str | None:
    """Convert a pdfminer colour value to hex. Abstain on anything not a plain colour."""
    name = getattr(cs, "name", "DeviceGray")
    if name in ("Pattern", "Indexed", "Separation", "DeviceN"):
        return None
    if isinstance(value, (int, float)):
        comps = [float(value)]
    elif isinstance(value, (tuple, list)) and all(isinstance(v, (int, float)) for v in value):
        comps = [float(v) for v in value]
    else:
        return None
    comps = [max(0.0, min(1.0, c)) for c in comps]
    if len(comps) == 1:
        return from_unit_rgb(comps[0], comps[0], comps[0])
    if len(comps) == 3:
        return from_unit_rgb(*comps)
    if len(comps) == 4:
        return cmyk_to_hex(*comps)
    return None


class _Device(PDFLayoutAnalyzer):
    def __init__(self, rsrcmgr: PDFResourceManager) -> None:
        super().__init__(rsrcmgr, pageno=1, laparams=None)
        self.records = _PageRecords()
        self._render = 0
        self._seq = 0
        self.layer_stack: list[str | None] = []  # form XObjects with /OC
        self.marked: list[_Marked] = []  # BMC/BDC ... EMC

    def start(self) -> None:
        self.records = _PageRecords()
        self._seq = 0
        self.layer_stack = []
        self.marked = []

    def begin_marked(self, layer: str | None, actual_text: str | None) -> None:
        self.marked.append(_Marked(layer, actual_text, len(self.records.chars)))

    def end_marked(self) -> None:
        if not self.marked:
            return
        m = self.marked.pop()
        if m.actual_text is not None:
            self.records.actual_texts.append((m.actual_text, m.start, len(self.records.chars)))

    def receive_layout(self, ltpage: object) -> None:  # we keep our own records
        pass

    def _next(self) -> int:
        self._seq += 1
        return self._seq

    @property
    def hidden_layer(self) -> str | None:
        for name in [*self.layer_stack, *(m.layer for m in self.marked)]:
            if name:
                return name
        return None

    def render_string(self, textstate, seq, ncs, graphicstate) -> None:
        self._render = int(getattr(textstate, "render", 0) or 0)
        super().render_string(textstate, seq, ncs, graphicstate)

    def render_char(self, matrix, font, fontsize, scaling, rise, cid, ncs, graphicstate):
        adv = super().render_char(matrix, font, fontsize, scaling, rise, cid, ncs, graphicstate)
        item = self.cur_item._objs[-1]
        if isinstance(item, LTChar):
            render = self._render
            if render in (1, 5):  # stroke only: the stroke colour is what shows
                colour = _colour(graphicstate.scolor, graphicstate.scs)
                alpha = getattr(graphicstate, "stroke_alpha", 1.0)
            else:
                colour = _colour(graphicstate.ncolor, graphicstate.ncs)
                alpha = getattr(graphicstate, "fill_alpha", 1.0)
            self.records.chars.append(
                _Char(
                    text=item.get_text(),
                    bbox=(item.x0, item.y0, item.x1, item.y1),
                    size=float(item.size),
                    render=render,
                    colour=colour,
                    alpha=float(alpha),
                    layer=self.hidden_layer,
                    scaling=float(scaling),
                    seq=self._next(),
                )
            )
        return adv

    def paint_path(self, gstate, stroke, fill, evenodd, path) -> None:
        before = len(self.cur_item._objs)
        super().paint_path(gstate, stroke, fill, evenodd, path)
        if not fill:
            return
        for item in self.cur_item._objs[before:]:
            bbox = (item.x0, item.y0, item.x1, item.y1)
            if (bbox[2] - bbox[0]) * (bbox[3] - bbox[1]) < 4:
                continue
            if len(self.records.shapes) >= MAX_SHAPES_PER_PAGE:
                self.records.shapes_dropped += 1
                continue
            self.records.shapes.append(
                _Shape(
                    bbox=bbox,
                    colour=_colour(gstate.ncolor, gstate.ncs),
                    alpha=float(getattr(gstate, "fill_alpha", 1.0)),
                    seq=self._next(),
                )
            )

    def render_image(self, name, stream) -> None:
        super().render_image(name, stream)
        fig = self.cur_item
        self.records.shapes.append(
            _Shape(
                bbox=(fig.x0, fig.y0, fig.x1, fig.y1),
                colour=None,
                alpha=1.0,
                seq=self._next(),
                image=True,
            )
        )


class _Interpreter(PDFPageInterpreter):
    device: _Device

    def __init__(
        self, rsrcmgr: PDFResourceManager, device: _Device, off_layers: dict[int, str]
    ) -> None:
        super().__init__(rsrcmgr, device)
        self.off_layers = off_layers
        self._inherit: tuple[_GState, int] | None = None

    def dup(self) -> _Interpreter:
        return self.__class__(self.rsrcmgr, self.device, self.off_layers)

    def subinterp(self) -> _Interpreter:
        child = self.dup()
        gs = self.graphicstate
        child._inherit = (
            gs.copy() if isinstance(gs, _GState) else _GState(),
            self.textstate.render,
        )
        return child

    def init_state(self, ctm) -> None:
        super().init_state(ctm)
        gs = _GState()
        if self._inherit is not None:
            parent, render = self._inherit
            for attr in ("ncolor", "ncs", "scolor", "scs", "fill_alpha", "stroke_alpha"):
                setattr(gs, attr, getattr(parent, attr))
            self.textstate.render = render
        self.graphicstate = gs

    def do_gs(self, name) -> None:
        try:
            ext = resolve1(resolve1(self.resources.get("ExtGState", {})).get(literal_name(name)))
        except Exception:
            return
        if not isinstance(ext, dict):
            return
        gs = self.graphicstate
        for key, attr in (("ca", "fill_alpha"), ("CA", "stroke_alpha")):
            value = resolve1(ext.get(key))
            if isinstance(value, (int, float)):
                setattr(gs, attr, max(0.0, min(1.0, float(value))))

    # Marked content: /OC switches layers, /ActualText replaces what extractors read.
    def _properties(self, props: object) -> object:
        if isinstance(props, PSLiteral):
            try:
                return resolve1(
                    resolve1(self.resources.get("Properties", {})).get(literal_name(props))
                )
            except Exception:
                return None
        return props

    def do_BMC(self, tag) -> None:
        self.device.begin_marked(None, None)
        super().do_BMC(tag)

    def do_BDC(self, tag, props) -> None:
        layer = actual = None
        try:
            if literal_name(tag) == "OC":
                target = props
                if isinstance(props, PSLiteral):
                    target = resolve1(self.resources.get("Properties", {})).get(literal_name(props))
                layer = _hidden_layer(target, self.off_layers)
            else:
                resolved = self._properties(props)
                if isinstance(resolved, dict) and "ActualText" in resolved:
                    actual = _text(resolved.get("ActualText"))
        except Exception:
            layer = actual = None
        self.device.begin_marked(layer, actual)
        super().do_BDC(tag, props)

    def do_EMC(self) -> None:
        self.device.end_marked()
        super().do_EMC()

    def do_Do(self, xobjid_arg) -> None:
        name = None
        try:
            xobj = resolve1(self.xobjmap.get(literal_name(xobjid_arg)))
            if isinstance(xobj, PDFStream) and xobj.get("OC") is not None:
                name = _hidden_layer(xobj.get("OC"), self.off_layers)
        except Exception:
            name = None
        self.device.layer_stack.append(name)
        try:
            super().do_Do(xobjid_arg)
        finally:
            self.device.layer_stack.pop()


def _hidden_layer(target: object, off_layers: dict[int, str]) -> str | None:
    """Name of the switched-off layer an /OC reference points at, or None."""
    if isinstance(target, PDFObjRef):
        if target.objid in off_layers:
            return off_layers[target.objid]
        target = resolve1(target)
    if not isinstance(target, dict):
        return None
    if literal_name(target.get("Type", "")) == "OCMD":
        ocgs = resolve1(target.get("OCGs"))
        refs = ocgs if isinstance(ocgs, list) else [ocgs]
        refs = [r for r in refs if isinstance(r, PDFObjRef)]
        policy = literal_name(target.get("P", "AnyOn"))
        hidden = [off_layers[r.objid] for r in refs if r.objid in off_layers]
        if (
            refs
            and policy in ("AnyOn", "AllOn")
            and ((policy == "AnyOn" and len(hidden) == len(refs)) or (policy == "AllOn" and hidden))
        ):
            return hidden[0]
    return None


def _off_layers(doc: PDFDocument) -> dict[int, str]:
    """Object ids of optional content groups that are off in the default configuration."""
    try:
        props = resolve1(doc.catalog.get("OCProperties"))
        if not isinstance(props, dict):
            return {}
        all_ocgs = [r for r in resolve1(props.get("OCGs")) or [] if isinstance(r, PDFObjRef)]
        default = resolve1(props.get("D")) or {}
        on = {r.objid for r in resolve1(default.get("ON")) or [] if isinstance(r, PDFObjRef)}
        off = {r.objid for r in resolve1(default.get("OFF")) or [] if isinstance(r, PDFObjRef)}
        if literal_name(default.get("BaseState", "ON")) == "OFF":
            off |= {r.objid for r in all_ocgs if r.objid not in on}
        names: dict[int, str] = {}
        for objid in off:
            ocg = resolve1(PDFObjRef(doc, objid))
            raw = ocg.get("Name") if isinstance(ocg, dict) else None
            names[objid] = _text(raw) or f"layer {objid}"
        return names
    except Exception:
        return {}


# -- reader --------------------------------------------------------------------------


def _text(value: object) -> str:
    value = resolve1(value)
    if isinstance(value, bytes):
        return decode_text(value).strip()
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, PSLiteral):
        return literal_name(value)
    return ""


_CID = re.compile(r"\(cid:\d+\)")


def _norm_compare(text: str) -> str:
    """Fold away what legitimately differs between drawn text and its ActualText."""
    text = unicodedata.normalize("NFKC", strip_invisible(text)).casefold()
    return "".join(ch for ch in text if ch.isalnum())


def _page_ctm(page: PDFPage) -> tuple[float, float, float, float, float, float]:
    """The matrix PDFPageInterpreter.process_page uses, so boxes land where the chars do."""
    x0, y0, x1, y1 = page.mediabox
    if page.rotate == 90:
        return (0, -1, 1, 0, -y0, x1)
    if page.rotate == 180:
        return (-1, 0, 0, -1, x1, y1)
    if page.rotate == 270:
        return (0, 1, -1, 0, y1, -x0)
    return (1, 0, 0, 1, -x0, -y0)


def _area(b: tuple[float, float, float, float]) -> float:
    return max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])


def _clip(b: tuple[float, float, float, float], c: tuple[float, float, float, float]):
    return (max(b[0], c[0]), max(b[1], c[1]), min(b[2], c[2]), min(b[3], c[3]))


class PdfReader:
    format: str = "pdf"
    extensions: tuple[str, ...] = (".pdf",)

    def can_read(self, src: Source, head: bytes) -> bool:
        return b"%PDF-" in head[:1024]

    def read(self, src: Source, ctx: DocumentContext) -> Iterator[TextSpan]:
        logging.getLogger("pdfminer").setLevel(logging.ERROR)
        with src.open() as fh:
            try:
                doc = PDFDocument(PDFParser(fh))
            except PDFPasswordIncorrect as exc:
                raise ParseError("the PDF is encrypted with a password") from exc
            except Exception as exc:
                raise ParseError(f"not a readable PDF: {type(exc).__name__}: {exc}") from exc
            yield from _PdfWalker(doc, ctx).spans()


class _PdfWalker:
    def __init__(self, doc: PDFDocument, ctx: DocumentContext) -> None:
        self.doc = doc
        self.ctx = ctx
        self.order = 0
        self.rsrc = PDFResourceManager(caching=True)
        self.device = _Device(self.rsrc)
        self.interp = _Interpreter(self.rsrc, self.device, _off_layers(doc))
        ctx.info["pages"] = {}

    def _next(self) -> int:
        self.order += 1
        return self.order

    def spans(self) -> Iterator[TextSpan]:
        for n, page in enumerate(PDFPage.create_pages(self.doc), 1):
            if n > MAX_PAGES:
                self.ctx.notes.append(f"stopped after {MAX_PAGES} pages")
                break
            try:
                yield from self._page(n, page)
            except Exception as exc:
                self.ctx.notes.append(f"page {n} could not be read: {type(exc).__name__}: {exc}")
            yield from self._annotations(n, page)
        yield from self._metadata()
        yield from self._attachments()

    def _page(self, n: int, page: PDFPage) -> Iterator[TextSpan]:
        self.device.start()
        self.interp.process_page(page)
        rec = self.device.records
        if rec.shapes_dropped:
            self.ctx.notes.append(
                f"page {n}: over {MAX_SHAPES_PER_PAGE} filled shapes, backgrounds approximate"
            )

        # The visible area, in the same device space the characters are in.
        crop = page.cropbox or page.mediabox
        ctm = _page_ctm(page)
        pts = [apply_matrix_pt(ctm, (x, y)) for x in (crop[0], crop[2]) for y in (crop[1], crop[3])]
        cbox = (
            min(p[0] for p in pts),
            min(p[1] for p in pts),
            max(p[0] for p in pts),
            max(p[1] for p in pts),
        )
        crop_area = _area(cbox) or 1.0

        image_area = sum(_area(_clip(s.bbox, cbox)) for s in rec.shapes if s.image)
        if image_area > 0:
            self.ctx.info["has_images"] = True
        coverage = min(image_area / crop_area, 1.0)
        invisible = sum(1 for c in rec.chars if c.render in (3, 7) and c.text.strip())
        visible = sum(1 for c in rec.chars if c.render not in (3, 7) and c.text.strip())
        scan = coverage >= self.ctx.thresholds.scan_image_coverage and invisible > visible
        self.ctx.info["pages"][n] = {"scan": scan, "image_coverage": coverage, "cropbox": cbox}

        yield from self._group(n, rec, cbox)
        yield from self._actual_texts(n, rec)

    def _actual_texts(self, n: int, rec: _PageRecords) -> Iterator[TextSpan]:
        """ActualText that says something the drawn glyphs do not, or hides characters."""
        for k, (actual, start, end) in enumerate(rec.actual_texts, 1):
            chars = rec.chars[start:end]
            drawn = "".join(c.text for c in chars)
            known = _CID.sub("", drawn)
            kind = KIND_TEXT
            if not known.strip() and "(cid:" not in drawn:
                # Nothing textual is drawn (a picture, a formula): this is a description.
                kind = KIND_ALT_TEXT
                mismatch = False
            elif "(cid:" in drawn and not _norm_compare(known):
                mismatch = False  # glyphs without Unicode: ActualText is their only reading
            else:
                mismatch = _norm_compare(actual) != _norm_compare(drawn)
            interesting = mismatch or any(is_invisible(ch) for ch in actual)
            if not interesting and not (kind == KIND_ALT_TEXT and actual.strip()):
                continue
            where = f"page:{n} > marked content {k} (ActualText)"
            if chars:
                x0 = min(c.bbox[0] for c in chars)
                y0 = min(c.bbox[1] for c in chars)
                x1 = max(c.bbox[2] for c in chars)
                y1 = max(c.bbox[3] for c in chars)
                where += f" bbox:({x0:.0f},{y0:.0f},{x1:.0f},{y1:.0f})"
            meta: dict = {"kind": kind, "page": n, "block": where, "drawn": drawn[:400]}
            if mismatch:
                meta["actual_text_mismatch"] = True
            yield TextSpan(
                text=actual, source=f"page:{n}", locator=where, order=self._next(), meta=meta
            )

    def _background(self, c: _Char, shapes: list[_Shape]) -> str | None:
        cx = (c.bbox[0] + c.bbox[2]) / 2
        cy = (c.bbox[1] + c.bbox[3]) / 2
        for s in reversed(shapes):
            if s.seq > c.seq:
                continue
            x0, y0, x1, y1 = s.bbox
            if not (x0 <= cx <= x1 and y0 <= cy <= y1):
                continue
            if s.alpha < 0.5:
                continue
            if s.image or s.colour is None:
                return None  # over a picture or a pattern: do not guess
            return s.colour
        return WHITE

    def _group(self, n: int, rec: _PageRecords, cbox) -> Iterator[TextSpan]:
        shapes = sorted(rec.shapes, key=lambda s: s.seq)
        line = 0
        current: list[tuple[_Char, tuple]] = []
        prev: _Char | None = None

        def flush() -> Iterator[TextSpan]:
            if not current:
                return
            chars = [c for c, _ in current]
            key = current[0][1]
            text = ""
            last: _Char | None = None
            for c in chars:
                if last is not None and not text.endswith(" ") and not c.text.startswith(" "):
                    gap = c.bbox[0] - last.bbox[2]
                    if gap > 0.25 * max(c.size, 1.0):
                        text += " "
                text += c.text
                last = c
            x0 = min(c.bbox[0] for c in chars)
            y0 = min(c.bbox[1] for c in chars)
            x1 = max(c.bbox[2] for c in chars)
            y1 = max(c.bbox[3] for c in chars)
            render, colour, background, alpha, size, layer, off, scaling = key
            ratio = contrast_ratio(colour, background) if colour and background else None
            style = EffectiveStyle(
                colour=colour,
                background=background,
                size_half_points=round(size * 2) if size else None,
                vanish=False,
                contrast_ratio=round(ratio, 3) if ratio is not None else None,
            )
            meta: dict = {
                "kind": KIND_TEXT,
                "page": n,
                "render_mode": render,
                "block": f"page:{n} line:{line}",
            }
            if alpha < 1.0:
                meta["alpha"] = round(alpha, 3)
            if layer:
                meta["hidden_layer"] = layer
            if off:
                meta["offpage"] = {
                    "how": "cropbox",
                    "bbox": [round(v, 1) for v in (x0, y0, x1, y1)],
                }
            if scaling <= 0.10:
                meta["scale_pct"] = round(scaling * 100)
            yield TextSpan(
                text=text,
                source=f"page:{n}",
                locator=f"page:{n} bbox:({x0:.0f},{y0:.0f},{x1:.0f},{y1:.0f})",
                order=self._next(),
                style=style,
                meta=meta,
            )
            current.clear()

        for c in rec.chars:
            if prev is not None:
                same_line = abs(c.bbox[1] - prev.bbox[1]) <= 0.5 * max(c.size, prev.size, 1.0)
                backwards = c.bbox[0] < prev.bbox[0] - max(c.size, 1.0)
                far = c.bbox[0] - prev.bbox[2] > 3 * max(c.size, 1.0)
                if not same_line or backwards or far:
                    yield from flush()
                    line += 1
            background = self._background(c, shapes)
            colour = c.colour
            if colour and background and c.alpha < 1.0:
                colour = blend(colour, background, c.alpha)
            off = (
                c.bbox[2] < cbox[0]
                or c.bbox[0] > cbox[2]
                or c.bbox[3] < cbox[1]
                or c.bbox[1] > cbox[3]
            )
            key = (
                c.render,
                colour,
                background,
                round(c.alpha, 2),
                round(c.size * 2) / 2,
                c.layer,
                off,
                round(c.scaling, 2),
            )
            if current and current[-1][1] != key:
                yield from flush()
            current.append((c, key))
            prev = c
        yield from flush()

    def _annotations(self, n: int, page: PDFPage) -> Iterator[TextSpan]:
        annots = resolve1(page.annots) if page.annots else None
        if not isinstance(annots, list):
            return
        for k, ref in enumerate(annots, 1):
            annot = resolve1(ref)
            if not isinstance(annot, dict):
                continue
            subtype = _text(annot.get("Subtype"))
            if subtype in ("Popup", "Link"):
                continue
            pieces = []
            for key in ("Contents", "TU"):
                value = _text(annot.get(key))
                if value and value not in pieces:
                    pieces.append(value)
            raw_value = annot.get("V")
            parent = resolve1(annot.get("Parent"))
            if raw_value is None and isinstance(parent, dict):
                raw_value = parent.get("V")
            v = _text(raw_value)
            if v and v not in pieces and subtype == "Widget":
                pieces.append(v)
            if subtype == "FileAttachment":
                fs = resolve1(annot.get("FS"))
                name = _filespec_name(fs)
                if name:
                    where = f"page:{n} > annotation {k} (attached file)"
                    yield TextSpan(
                        text=name,
                        source=f"page:{n}",
                        locator=where,
                        order=self._next(),
                        meta={"kind": KIND_ATTACHMENT, "block": where, "size": _filespec_size(fs)},
                    )
            text = "\n".join(pieces)
            if not text:
                continue
            where = f"page:{n} > annotation {k} ({subtype or 'unknown'})"
            yield TextSpan(
                text=text,
                source=f"page:{n}",
                locator=where,
                order=self._next(),
                meta={
                    "kind": KIND_ANNOTATION,
                    "block": where,
                    "subtype": subtype,
                    "author": _text(annot.get("T")),
                },
            )

    def _metadata(self) -> Iterator[TextSpan]:
        seen: set[str] = set()
        standard = {
            "Title",
            "Subject",
            "Keywords",
            "Author",
            "Creator",
            "Producer",
            "CreationDate",
            "ModDate",
            "Trapped",
        }
        for info in self.doc.info:
            for key, raw in info.items():
                key = key if isinstance(key, str) else str(key)
                if key in ("CreationDate", "ModDate", "Trapped"):
                    continue
                text = _text(raw)
                if not text or text in seen:
                    continue
                if key in ("Author", "Creator", "Producer") and len(text) <= 64:
                    continue
                seen.add(text)
                where = f"/Info > {key}"
                yield TextSpan(
                    text=text,
                    source="metadata",
                    locator=where,
                    order=self._next(),
                    meta={
                        "kind": KIND_METADATA,
                        "block": where,
                        "property": key,
                        "custom": key not in standard,
                    },
                )
        try:
            stream = resolve1(self.doc.catalog.get("Metadata"))
            data = stream.get_data() if isinstance(stream, PDFStream) else None
        except Exception:
            data = None
        if not data:
            return
        try:
            root = parse_xml(data, "XMP metadata")
        except Exception as exc:
            self.ctx.notes.append(f"XMP metadata not readable: {exc}")
            return
        wanted = {
            "{http://purl.org/dc/elements/1.1/}title": "dc:title",
            "{http://purl.org/dc/elements/1.1/}description": "dc:description",
            "{http://purl.org/dc/elements/1.1/}subject": "dc:subject",
            "{http://ns.adobe.com/pdf/1.3/}Keywords": "pdf:Keywords",
        }
        for el in root.iter():
            name = wanted.get(el.tag) if isinstance(el.tag, str) else None
            if name is None:
                continue
            parts = [str(t).strip() for t in el.itertext()]
            text = " ".join(" ".join(p for p in parts if p).split())
            if not text or text in seen:
                continue
            seen.add(text)
            where = f"XMP > {name}"
            yield TextSpan(
                text=text,
                source="metadata",
                locator=where,
                order=self._next(),
                meta={"kind": KIND_METADATA, "block": where, "property": name},
            )

    def _attachments(self) -> Iterator[TextSpan]:
        try:
            names = resolve1(self.doc.catalog.get("Names"))
            tree = resolve1(names.get("EmbeddedFiles")) if isinstance(names, dict) else None
        except Exception:
            tree = None
        if not isinstance(tree, dict):
            return
        for k, fs in enumerate(_name_tree_values(tree, depth=0), 1):
            name = _filespec_name(fs)
            if not name:
                continue
            desc = _text(fs.get("Desc")) if isinstance(fs, dict) else ""
            text = f"{name} - {desc}" if desc else name
            where = f"embedded file {k}"
            yield TextSpan(
                text=text,
                source="attachments",
                locator=where,
                order=self._next(),
                meta={"kind": KIND_ATTACHMENT, "block": where, "size": _filespec_size(fs)},
            )


def _name_tree_values(node: dict, depth: int) -> Iterator[dict]:
    if depth > 16:
        return
    pairs = resolve1(node.get("Names"))
    if isinstance(pairs, list):
        for value in pairs[1::2]:
            value = resolve1(value)
            if isinstance(value, dict):
                yield value
    kids = resolve1(node.get("Kids"))
    if isinstance(kids, list):
        for kid in kids:
            kid = resolve1(kid)
            if isinstance(kid, dict):
                yield from _name_tree_values(kid, depth + 1)


def _filespec_name(fs: object) -> str:
    fs = resolve1(fs)
    if isinstance(fs, dict):
        return _text(fs.get("UF")) or _text(fs.get("F"))
    return _text(fs)


def _filespec_size(fs: object) -> int | None:
    fs = resolve1(fs)
    if not isinstance(fs, dict):
        return None
    ef = resolve1(fs.get("EF"))
    stream = resolve1(ef.get("F")) if isinstance(ef, dict) else None
    if isinstance(stream, PDFStream):
        params = resolve1(stream.get("Params"))
        size = resolve1(params.get("Size")) if isinstance(params, dict) else None
        if isinstance(size, int):
            return size
        length = resolve1(stream.get("Length"))
        return length if isinstance(length, int) else None
    return None
