"""Document text extraction + chunking (Day 12, RAG restricted).

Extraction keeps page boundaries: every chunk knows which page
it came from, because a citation without a page is not a
citation. PDF goes through pypdf (pure Python, no OCR -- a
scanned-image PDF yields no text and ingest fails loudly with
that reason instead of indexing an empty document). Plain
text / Markdown uploads are accepted for fixtures and demos
and treated as a single page; the upload endpoint labels the
source either way.
"""

from __future__ import annotations

import io
import re


class DocumentParseError(ValueError):
    """The uploaded file could not be turned into text."""


def extract_pages(filename: str, content: bytes) -> list[tuple[int, str]]:
    """Return [(page_number_1_based, text), ...] for an upload."""
    lower = filename.lower()
    if lower.endswith(".pdf"):
        return _extract_pdf(content)
    if lower.endswith((".txt", ".md", ".markdown")):
        try:
            text = content.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise DocumentParseError(
                "text upload is not valid UTF-8"
            ) from exc
        if not text.strip():
            raise DocumentParseError("text upload is empty")
        return [(1, text)]
    raise DocumentParseError(
        f"unsupported file type {filename!r}; upload a .pdf, .txt or .md"
    )


def _extract_pdf(content: bytes) -> list[tuple[int, str]]:
    try:
        from pypdf import PdfReader
    except ImportError as exc:  # pragma: no cover - dep pinned
        raise DocumentParseError("pypdf is not installed") from exc
    try:
        reader = PdfReader(io.BytesIO(content))
        pages = [
            (i + 1, page.extract_text() or "")
            for i, page in enumerate(reader.pages)
        ]
    except Exception as exc:
        raise DocumentParseError(f"could not parse PDF: {exc}") from exc
    if not any(text.strip() for _, text in pages):
        raise DocumentParseError(
            "PDF contains no extractable text (scanned image?); "
            "OCR is out of scope for the restricted RAG edition"
        )
    return pages


# Sentence boundaries: CJK punctuation always ends a unit; ASCII
# . ! ? ; only when followed by whitespace, so decimals such as
# 123.45亿元 or 8.6% are never split into "123." + "45亿元".
_SENTENCE_END = re.compile(r"(?<=[。！？；])\s*|(?<=[.!?;])\s+|\n+")


def _split_units(text: str) -> list[str]:
    """Paragraph / sentence units, whitespace-normalised."""
    units = []
    for part in _SENTENCE_END.split(text):
        cleaned = re.sub(r"\s+", " ", part).strip()
        if cleaned:
            units.append(cleaned)
    return units


def chunk_pages(
    pages: list[tuple[int, str]],
    *,
    chunk_size: int = 600,
    overlap: int = 80,
) -> list[dict]:
    """Chunk page text into overlapping retrieval units.

    Units (sentences) are packed greedily up to ``chunk_size``
    characters; the next chunk re-includes trailing units up to
    ``overlap`` characters so a fact split across a boundary is
    still retrievable whole. A single unit longer than
    ``chunk_size`` is hard-split. Each chunk records the first
    page it touches (``page``) and its ordinal ``chunk_index``.
    """
    if chunk_size <= 0 or overlap < 0 or overlap >= chunk_size:
        raise ValueError("need 0 <= overlap < chunk_size")
    # (page, unit) stream across the whole document.
    stream: list[tuple[int, str]] = []
    for page_no, text in pages:
        for unit in _split_units(text):
            while len(unit) > chunk_size:
                stream.append((page_no, unit[:chunk_size]))
                unit = unit[chunk_size:]
            if unit:
                stream.append((page_no, unit))
    chunks: list[dict] = []
    i = 0
    while i < len(stream):
        page_start = stream[i][0]
        parts: list[str] = []
        length = 0
        j = i
        while j < len(stream):
            unit = stream[j][1]
            extra = len(unit) + (1 if parts else 0)
            if parts and length + extra > chunk_size:
                break
            parts.append(unit)
            length += extra
            j += 1
        chunks.append(
            {
                "chunk_index": len(chunks),
                "page": page_start,
                "text": " ".join(parts),
            }
        )
        if j >= len(stream):
            break
        # Step back so the next chunk overlaps by ~overlap chars,
        # but always advance at least one unit.
        back = j
        overlap_len = 0
        while back > i + 1 and overlap_len < overlap:
            back -= 1
            overlap_len += len(stream[back][1]) + 1
        i = max(back, i + 1)
    return chunks
