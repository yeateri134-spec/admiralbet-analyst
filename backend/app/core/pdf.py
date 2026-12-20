"""Minimal dependency-free PDF writer for text reports (A4, Helvetica/Courier, WinAnsi encoding).

Characters outside WinAnsi (e.g. c-caron, d-stroke) are transliterated, never dropped silently into '?'
unless no ASCII equivalent exists.
"""
from __future__ import annotations

import textwrap
import unicodedata
import zlib
from datetime import datetime, timezone

TRANSLIT = {"č": "c", "ć": "c", "đ": "dj", "Č": "C", "Ć": "C", "Đ": "Dj", "–": "-", "—": "-", "’": "'",
            "‘": "'", "“": '"', "”": '"', "…": "...", "·": "-", "✓": "+", "✕": "x", "→": "->", "≥": ">=",
            "≤": "<=", "±": "+/-"}
W, H, M = 595.0, 842.0, 50.0
FONTS = {"F1": "Helvetica", "F2": "Helvetica-Bold", "F3": "Courier"}


def _enc(text: str) -> bytes:
    out = []
    for ch in str(text):
        for c in TRANSLIT.get(ch, ch):
            try:
                out.append(c.encode("cp1252"))
            except UnicodeEncodeError:
                out.append(unicodedata.normalize("NFKD", c).encode("ascii", "ignore") or b"?")
    return b"".join(out).replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")


class Report:
    def __init__(self, title: str, footer: str = ""):
        self.title, self.footer = title, footer
        self.pages: list[list[bytes]] = [[]]
        self.y = H - M

    def _need(self, h: float) -> None:
        if self.y - h < M + 20:
            self.pages.append([])
            self.y = H - M

    def _line(self, text: str, font: str = "F1", size: float = 10, x: float = M, gap: float = 1.35) -> None:
        self._need(size * gap)
        self.y -= size * gap
        self.pages[-1].append(b"BT /%s %.1f Tf %.1f %.1f Td (%s) Tj ET" % (font.encode(), size, x, self.y,
                                                                             _enc(text)))

    def h1(self, text: str) -> None:
        self._line(text, "F2", 16, gap=1.6)

    def h2(self, text: str) -> None:
        self.space(4)
        self._line(text, "F2", 12, gap=1.6)

    def p(self, text: str, size: float = 10) -> None:
        width = int((W - 2 * M) / (size * 0.5))
        for ln in textwrap.wrap(str(text), width) or [""]:
            self._line(ln, "F1", size)

    def mono(self, text: str, size: float = 8.5) -> None:
        width = int((W - 2 * M) / (size * 0.6))
        for ln in str(text).splitlines() or [""]:
            for part in textwrap.wrap(ln, width, drop_whitespace=False) or [""]:
                self._line(part, "F3", size, gap=1.3)

    def table(self, headers: list[str], rows: list[list], widths: list[int]) -> None:
        def fmt(vals):
            return " ".join(str(v if v is not None else "-")[:w].ljust(w) for v, w in zip(vals, widths))
        self.mono(fmt(headers))
        self.mono(" ".join("-" * w for w in widths))
        for r in rows:
            self.mono(fmt(r))

    def space(self, h: float = 8) -> None:
        self._need(h)
        self.y -= h

    def build(self) -> bytes:
        objs: list[bytes] = []

        def add(b: bytes) -> int:
            objs.append(b)
            return len(objs)

        font_ids = {k: add(b"<< /Type /Font /Subtype /Type1 /BaseFont /%s /Encoding /WinAnsiEncoding >>" % v.encode())
                    for k, v in FONTS.items()}
        fonts = b" ".join(b"/%s %d 0 R" % (k.encode(), i) for k, i in font_ids.items())
        pages_id = add(b"")          # placeholder, filled below
        kids = []
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        n = len(self.pages)
        for i, ops in enumerate(self.pages, start=1):
            foot = [b"BT /F1 7.5 Tf %.1f %.1f Td (%s) Tj ET" % (M, M - 18, _enc(
                f"{self.title} - generated {stamp} - page {i}/{n}. {self.footer}"[:150]))]
            stream = zlib.compress(b"\n".join(ops + foot))
            cid = add(b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(stream) + stream + b"\nendstream")
            kids.append(add(b"<< /Type /Page /Parent %d 0 R /MediaBox [0 0 %d %d] /Resources << /Font << %s >> >> "
                            b"/Contents %d 0 R >>" % (pages_id, W, H, fonts, cid)))
        objs[pages_id - 1] = b"<< /Type /Pages /Kids [%s] /Count %d >>" % (
            b" ".join(b"%d 0 R" % k for k in kids), len(kids))
        cat = add(b"<< /Type /Catalog /Pages %d 0 R >>" % pages_id)
        info = add(b"<< /Title (%s) /Producer (AdmiralBet Analyst) >>" % _enc(self.title))
        out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offsets = []
        for i, o in enumerate(objs, start=1):
            offsets.append(len(out))
            out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
        xref = len(out)
        out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
        out += b"".join(b"%010d 00000 n \n" % off for off in offsets)
        out += b"trailer\n<< /Size %d /Root %d 0 R /Info %d 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
            len(objs) + 1, cat, info, xref)
        return bytes(out)
