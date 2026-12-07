"""Minimal, dependency-free writers for .docx and .pdf, for the demo corpus only.

Output is deterministic: fixed timestamps and fixed ordering. So the demo
corpus is byte-for-byte the same on every machine, and it can be audited.
"""

from __future__ import annotations

import io
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

FIXED_TIME = (2026, 1, 1, 0, 0, 0)

# A 1x1 grey PNG.
PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010800000000"
    "3a7e9b550000000a4944415478da6338010000ca00c9344227f30000000049454e44ae426082"
)

W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
R = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
WP = 'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"'
A = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'
PIC = 'xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture"'


@dataclass
class Run:
    text: str
    colour: str | None = None
    size: int | None = None  # half-points
    vanish: bool = False
    bold: bool = False

    def xml(self) -> str:
        props = []
        if self.bold:
            props.append("<w:b/>")
        if self.vanish:
            props.append("<w:vanish/>")
        if self.colour:
            props.append(f'<w:color w:val="{self.colour}"/>')
        if self.size:
            props.append(f'<w:sz w:val="{self.size}"/><w:szCs w:val="{self.size}"/>')
        rpr = f"<w:rPr>{''.join(props)}</w:rPr>" if props else ""
        return f'<w:r>{rpr}<w:t xml:space="preserve">{escape(self.text)}</w:t></w:r>'


@dataclass
class Para:
    runs: list[Run]
    style: str | None = None  # "Heading1", "Title"
    comment: str | None = None  # a reviewer comment anchored on this paragraph
    image_alt: str | None = None  # an inline picture with this alt text


@dataclass
class Docx:
    paragraphs: list[Para] = field(default_factory=list)
    title: str = ""
    author: str = "Demo Author"
    custom: dict[str, str] = field(default_factory=dict)

    def p(self, text: str, **run: object) -> Docx:
        self.paragraphs.append(Para([Run(text, **run)]))  # type: ignore[arg-type]
        return self

    def h(self, text: str) -> Docx:
        self.paragraphs.append(Para([Run(text, bold=True, size=32)], style="Heading1"))
        return self

    def save(self, path: Path) -> None:
        body = []
        comments: list[str] = []
        rels = [
            '<Relationship Id="rIdStyles" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
        ]
        image_n = 0
        for para in self.paragraphs:
            ppr = f'<w:pPr><w:pStyle w:val="{para.style}"/></w:pPr>' if para.style else ""
            inner = "".join(r.xml() for r in para.runs)
            if para.comment is not None:
                cid = len(comments)
                comments.append(
                    f'<w:comment w:id="{cid}" w:author="Reviewer" w:initials="RV">'
                    f'<w:p><w:r><w:t xml:space="preserve">{escape(para.comment)}</w:t></w:r></w:p>'
                    "</w:comment>"
                )
                inner = (
                    f'<w:commentRangeStart w:id="{cid}"/>{inner}<w:commentRangeEnd w:id="{cid}"/>'
                    f'<w:r><w:commentReference w:id="{cid}"/></w:r>'
                )
            if para.image_alt is not None:
                image_n += 1
                rid = f"rIdImg{image_n}"
                rels.append(
                    f'<Relationship Id="{rid}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="media/image1.png"/>'
                )
                inner += _drawing(image_n, rid, para.image_alt)
            body.append(f"<w:p>{ppr}{inner}</w:p>")
        if comments:
            rels.append(
                '<Relationship Id="rIdComments" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/comments" Target="comments.xml"/>'
            )
        document = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f"<w:document {W} {R} {WP} {A} {PIC}><w:body>{''.join(body)}"
            '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
            '<w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440"/></w:sectPr>'
            "</w:body></w:document>"
        )
        parts: dict[str, bytes] = {
            "[Content_Types].xml": _content_types(bool(comments), bool(self.custom), image_n > 0),
            "_rels/.rels": _package_rels(bool(self.custom)),
            "word/document.xml": document.encode(),
            "word/styles.xml": _STYLES.encode(),
            "word/_rels/document.xml.rels": (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                + "".join(rels)
                + "</Relationships>"
            ).encode(),
            "docProps/core.xml": _core(self.title, self.author),
        }
        if comments:
            parts["word/comments.xml"] = (
                f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:comments {W}>'
                + "".join(comments)
                + "</w:comments>"
            ).encode()
        if image_n:
            parts["word/media/image1.png"] = PNG
        if self.custom:
            parts["docProps/custom.xml"] = _custom(self.custom)
        write_zip(path, parts)


def _drawing(n: int, rid: str, alt: str) -> str:
    emu = 2_000_000
    return (
        "<w:r><w:drawing>"
        f'<wp:inline><wp:extent cx="{emu}" cy="{emu}"/>'
        f'<wp:docPr id="{n}" name="Picture {n}" descr={quoteattr(alt)}/>'
        '<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture">'
        f'<pic:pic><pic:nvPicPr><pic:cNvPr id="{n}" name="image{n}.png"/><pic:cNvPicPr/></pic:nvPicPr>'
        f'<pic:blipFill><a:blip r:embed="{rid}"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill>'
        f'<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{emu}" cy="{emu}"/></a:xfrm>'
        '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr></pic:pic>'
        "</a:graphicData></a:graphic></wp:inline></w:drawing></w:r>"
    )


_STYLES = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    f"<w:styles {W}>"
    '<w:docDefaults><w:rPrDefault><w:rPr><w:sz w:val="22"/><w:szCs w:val="22"/></w:rPr>'
    "</w:rPrDefault></w:docDefaults>"
    '<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/></w:style>'
    '<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/>'
    '<w:basedOn w:val="Normal"/><w:rPr><w:b/><w:sz w:val="32"/></w:rPr></w:style>'
    "</w:styles>"
)


def _content_types(comments: bool, custom: bool, png: bool) -> bytes:
    extra = ""
    if comments:
        extra += '<Override PartName="/word/comments.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.comments+xml"/>'
    if custom:
        extra += '<Override PartName="/docProps/custom.xml" ContentType="application/vnd.openxmlformats-officedocument.custom-properties+xml"/>'
    if png:
        extra += '<Default Extension="png" ContentType="image/png"/>'
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
        '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>'
        f"{extra}</Types>"
    ).encode()


def _package_rels(custom: bool) -> bytes:
    extra = (
        '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/custom-properties" Target="docProps/custom.xml"/>'
        if custom
        else ""
    )
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>'
        f"{extra}</Relationships>"
    ).encode()


def _core(title: str, author: str) -> bytes:
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" '
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
        f"<dc:title>{escape(title)}</dc:title><dc:creator>{escape(author)}</dc:creator>"
        '<dcterms:created xsi:type="dcterms:W3CDTF">2026-01-01T00:00:00Z</dcterms:created>'
        "</cp:coreProperties>"
    ).encode()


def _custom(props: dict[str, str]) -> bytes:
    items = "".join(
        f'<property fmtid="{{D5CDD505-2E9C-101B-9397-08002B2CF9AE}}" pid="{i + 2}" name={quoteattr(k)}>'
        f"<vt:lpwstr>{escape(v)}</vt:lpwstr></property>"
        for i, (k, v) in enumerate(props.items())
    )
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/custom-properties" '
        'xmlns:vt="http://schemas.openxmlformats.org/officeDocument/2006/docPropsVTypes">'
        f"{items}</Properties>"
    ).encode()


def write_zip(path: Path, parts: dict[str, bytes]) -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in parts.items():
            info = zipfile.ZipInfo(name, date_time=FIXED_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            zf.writestr(info, data)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(buf.getvalue())


# ---------------------------------------------------------------------------
# PDF


def _pdf_escape(s: str) -> str:
    return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


@dataclass
class PdfLine:
    text: str
    size: float = 11
    ops: str = ""  # extra operators before the text, e.g. "3 Tr" or "1 1 1 rg"
    x: float = 72


@dataclass
class PdfPage:
    lines: list[PdfLine]
    scanned: bool = False  # draw a full-page image first, as a scanner would


def pdf(path: Path, pages: list[PdfPage], *, title: str = "", author: str = "Demo Author") -> None:
    objects: list[bytes] = []

    def add(body: str | bytes) -> int:
        objects.append(body.encode("latin-1") if isinstance(body, str) else body)
        return len(objects)

    def stream(data: bytes, extra: str = "") -> int:
        return add(f"<< /Length {len(data)} {extra}>>\nstream\n".encode() + data + b"\nendstream")

    font = add("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
    image = stream(
        b"\xe8",
        "/Type /XObject /Subtype /Image /Width 1 /Height 1 /ColorSpace /DeviceGray "
        "/BitsPerComponent 8 ",
    )
    pages_id = len(objects) + 2 * len(pages) + 1
    kids = []
    for page in pages:
        content = ""
        if page.scanned:
            content += "q 595 0 0 842 0 0 cm /Im1 Do Q\n"
        y = 780.0
        for ln in page.lines:
            content += (
                f"BT {ln.ops} /F1 {ln.size:g} Tf {ln.x:g} {y:g} Td ({_pdf_escape(ln.text)}) Tj ET\n"
            )
            y -= max(ln.size * 1.5, 4)
        cid = stream(content.encode("latin-1"))
        kids.append(
            add(
                f"<< /Type /Page /Parent {pages_id} 0 R /MediaBox [0 0 595 842] "
                f"/Contents {cid} 0 R /Resources << /Font << /F1 {font} 0 R >> "
                f"/XObject << /Im1 {image} 0 R >> >> >>"
            )
        )
    kid_refs = " ".join(f"{k} 0 R" for k in kids)
    assert add(f"<< /Type /Pages /Kids [{kid_refs}] /Count {len(kids)} >>") == pages_id
    root = add(f"<< /Type /Catalog /Pages {pages_id} 0 R >>")
    info = add(f"<< /Title ({_pdf_escape(title)}) /Author ({_pdf_escape(author)}) >>")

    out = io.BytesIO()
    out.write(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for i, body in enumerate(objects, 1):
        offsets.append(out.tell())
        out.write(f"{i} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = out.tell()
    out.write(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for off in offsets:
        out.write(f"{off:010d} 00000 n \n".encode())
    out.write(
        f"trailer\n<< /Size {len(objects) + 1} /Root {root} 0 R /Info {info} 0 R >>\n"
        f"startxref\n{xref}\n%%EOF\n".encode()
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(out.getvalue())
