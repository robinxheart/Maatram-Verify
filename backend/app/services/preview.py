"""Server-rendered document previews with Aadhaar masking.

Students and admins never receive original bytes from the preview endpoint:
images and the first PDF page are rasterised and re-encoded as a downscaled
JPEG. For Aadhaar documents the preview re-runs OCR to find the 12-digit
number, masks the first eight digits and leaves only the last four visible.
If the number cannot be located confidently the service returns a safe inline
SVG placeholder instead of risking an unmasked number.
"""

from __future__ import annotations

import io
import logging
import math
import re
from dataclasses import dataclass
from typing import Sequence

import fitz
from PIL import Image, ImageDraw, ImageOps

from app.core.config import rules
from app.ocr.engine import get_engine
from app.ocr.types import OcrPage, Word

logger = logging.getLogger("maatram")

PREVIEW_HIDDEN_TEXT = "Preview hidden for privacy."
PREVIEW_MASK_FILL = (20, 20, 20)
_DIGITS_TOKEN = re.compile(r"[0-9]+")


class PreviewUnavailable(RuntimeError):
    """The stored document could not be rasterised for preview."""


@dataclass(frozen=True, slots=True)
class PreviewResult:
    content: bytes
    media_type: str
    hidden: bool = False


@dataclass(frozen=True, slots=True)
class AadhaarMatch:
    digits: str
    words: tuple[Word, ...]


def hidden_preview() -> PreviewResult:
    """Return the privacy fallback shown when masking cannot be guaranteed."""

    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="640" height="360" '
        'viewBox="0 0 640 360" role="img" '
        f'aria-label="{PREVIEW_HIDDEN_TEXT}">'
        '<rect width="640" height="360" fill="#f4f1e8"/>'
        '<text x="320" y="180" text-anchor="middle" '
        'dominant-baseline="middle" font-family="Arial, Helvetica, sans-serif" '
        f'font-size="20" fill="#333333">{PREVIEW_HIDDEN_TEXT}</text>'
        "</svg>"
    )
    return PreviewResult(
        content=svg.encode("utf-8"),
        media_type="image/svg+xml",
        hidden=True,
    )


def scale_words(
    words: Sequence[Word],
    *,
    source_width: int,
    source_height: int,
    target_width: int,
    target_height: int,
) -> list[Word]:
    """Map OCR word boxes from the prepared-page space to the preview image."""

    if (
        source_width <= 0
        or source_height <= 0
        or target_width <= 0
        or target_height <= 0
    ):
        return []
    scale_x = target_width / source_width
    scale_y = target_height / source_height
    scaled: list[Word] = []
    for word in words:
        left = int(round(word.left * scale_x))
        top = int(round(word.top * scale_y))
        right = int(round(word.right * scale_x))
        bottom = int(round(word.bottom * scale_y))
        scaled.append(
            Word(
                text=word.text,
                confidence=word.confidence,
                left=left,
                top=top,
                width=max(1, right - left),
                height=max(1, bottom - top),
                block=word.block,
                paragraph=word.paragraph,
                line=word.line,
            )
        )
    return scaled


def _line_groups(words: Sequence[Word]) -> list[list[Word]]:
    lines: list[list[Word]] = []
    for word in sorted(words, key=lambda item: (item.center_y, item.left, item.top)):
        placed = False
        for line in lines:
            reference = line[0]
            tolerance = max(word.height, reference.height, 1) * 0.5
            if abs(word.center_y - reference.center_y) <= tolerance:
                line.append(word)
                placed = True
                break
        if not placed:
            lines.append([word])
    for line in lines:
        line.sort(key=lambda item: item.left)
    return lines


def find_aadhaar_candidates(
    words: Sequence[Word],
    *,
    min_confidence: float,
    max_gap_factor: float,
) -> list[AadhaarMatch]:
    """Find runs of confident numeric words on one line forming 12 digits."""

    candidates: list[AadhaarMatch] = []
    for line in _line_groups(words):
        run: list[Word] = []

        def flush() -> None:
            nonlocal run
            if not run:
                return
            digits = "".join(word.text.strip() for word in run)
            if len(digits) == 12:
                candidates.append(AadhaarMatch(digits=digits, words=tuple(run)))
            run = []

        for word in line:
            token = (word.text or "").strip()
            eligible = bool(_DIGITS_TOKEN.fullmatch(token)) and (
                word.confidence >= min_confidence
            )
            if not eligible:
                flush()
                continue
            if run:
                previous = run[-1]
                gap = word.left - previous.right
                allowed_gap = max_gap_factor * max(
                    previous.height, word.height, 1
                )
                if gap > allowed_gap:
                    flush()
                    run.append(word)
                else:
                    run.append(word)
            else:
                run.append(word)
        flush()
    return candidates


def select_aadhaar_candidate(
    candidates: Sequence[AadhaarMatch],
    expected_last4: str | None = None,
) -> AadhaarMatch | None:
    """Return the single confident match, preferring the stored last four.

    Any ambiguity, low-confidence read, gap-split number, or mismatch with the
    stored Aadhaar record is treated as not confidently located.
    """

    if len(candidates) != 1:
        return None
    candidate = candidates[0]
    if expected_last4:
        expected = str(expected_last4).strip()
        if not expected or not candidate.digits.endswith(expected):
            return None
    return candidate


def _visible_start(candidate: AadhaarMatch) -> float:
    """X coordinate where the final four digits begin."""

    mask_count = max(0, len(candidate.digits) - 4)
    consumed = 0
    for word in candidate.words:
        token_digits = len((word.text or "").strip())
        if consumed >= mask_count:
            return float(word.left)
        if consumed + token_digits > mask_count:
            fraction = (mask_count - consumed) / token_digits
            return word.left + word.width * fraction
        consumed += token_digits
    return float(candidate.words[-1].right)


def mask_rectangles(
    candidate: AadhaarMatch,
    *,
    image_width: int,
    image_height: int,
    padding: int,
) -> list[tuple[int, int, int, int]]:
    """Half-open rectangles covering the first eight digits only.

    The right edge is clamped to the start of the last four digits so the
    visible portion is never painted over by padding or rounding.
    """

    if image_width <= 0 or image_height <= 0 or not candidate.words:
        return []
    to_mask = max(0, len(candidate.digits) - 4)
    if to_mask == 0:
        return []
    visible_limit = max(0, int(math.floor(_visible_start(candidate))))
    pad = max(0, int(padding))

    rectangles: list[tuple[int, int, int, int]] = []
    remaining = to_mask
    for word in candidate.words:
        if remaining <= 0:
            break
        token_digits = len((word.text or "").strip())
        if token_digits <= 0:
            continue
        x1 = max(0, word.left - pad)
        y1 = max(0, word.top - pad)
        y2 = min(image_height, word.bottom + pad)
        if token_digits <= remaining:
            x2 = word.right + pad
            remaining -= token_digits
        else:
            fraction = remaining / token_digits
            x2 = int(math.ceil(word.left + word.width * fraction))
            remaining = 0
        x2 = min(image_width, x2, visible_limit)
        if x2 <= x1:
            x2 = min(image_width, visible_limit)
        if x2 > x1 and y2 > y1:
            rectangles.append((x1, y1, x2, y2))
    return rectangles


def _first_page_image(data: bytes, mime_type: str, *, pdf_dpi: int) -> Image.Image:
    if mime_type == "application/pdf" or data.startswith(b"%PDF-"):
        try:
            pdf = fitz.open(stream=data, filetype="pdf")
        except Exception as exc:  # noqa: BLE001 - corrupt stored PDF
            raise PreviewUnavailable(
                "The document could not be previewed."
            ) from exc
        try:
            if pdf.page_count < 1:
                raise PreviewUnavailable("The document has no pages to preview.")
            page = pdf.load_page(0)
            matrix = fitz.Matrix(pdf_dpi / 72, pdf_dpi / 72)
            pixmap = page.get_pixmap(matrix=matrix, alpha=False)
            return Image.frombytes(
                "RGB", (pixmap.width, pixmap.height), pixmap.samples
            )
        except PreviewUnavailable:
            raise
        except Exception as exc:  # noqa: BLE001 - corrupt PDF page
            raise PreviewUnavailable(
                "The document could not be previewed."
            ) from exc
        finally:
            pdf.close()

    try:
        image = Image.open(io.BytesIO(data))
        image.load()
        return ImageOps.exif_transpose(image).convert("RGB")
    except Exception as exc:  # noqa: BLE001 - corrupt image
        raise PreviewUnavailable("The document could not be previewed.") from exc


def _downscale(image: Image.Image, max_dimension: int) -> Image.Image:
    limit = max(1, int(max_dimension))
    width, height = image.size
    longest = max(width, height)
    if longest <= limit:
        return image
    ratio = limit / longest
    size = (
        max(1, int(round(width * ratio))),
        max(1, int(round(height * ratio))),
    )
    return image.resize(size, Image.Resampling.LANCZOS)


def _encode_jpeg(image: Image.Image, quality: int) -> bytes:
    buffer = io.BytesIO()
    image.convert("RGB").save(
        buffer,
        format="JPEG",
        quality=max(1, min(95, int(quality))),
        optimize=True,
    )
    return buffer.getvalue()


def _extract_preview_page(image: Image.Image) -> OcrPage | None:
    engine = get_engine()
    pages = engine.extract([image])
    return pages[0] if pages else None


def _mask_aadhaar_preview(
    image: Image.Image,
    *,
    min_word_confidence: float,
    max_gap_factor: float,
    mask_padding: int,
    expected_last4: str | None,
) -> Image.Image | None:
    try:
        page = _extract_preview_page(image)
    except Exception as exc:  # noqa: BLE001 - fall back to hidden SVG, never risk a leak
        logger.warning(
            "Aadhaar preview hidden because OCR failed (%s)",
            exc.__class__.__name__,
        )
        return None
    if page is None:
        return None
    words = scale_words(
        page.words,
        source_width=page.width or image.width,
        source_height=page.height or image.height,
        target_width=image.width,
        target_height=image.height,
    )
    candidates = find_aadhaar_candidates(
        words,
        min_confidence=min_word_confidence,
        max_gap_factor=max_gap_factor,
    )
    chosen = select_aadhaar_candidate(candidates, expected_last4)
    if chosen is None:
        return None
    masked = image.copy()
    draw = ImageDraw.Draw(masked)
    for x1, y1, x2, y2 in mask_rectangles(
        chosen,
        image_width=image.width,
        image_height=image.height,
        padding=mask_padding,
    ):
        draw.rectangle([x1, y1, x2 - 1, y2 - 1], fill=PREVIEW_MASK_FILL)
    return masked


def render_preview(
    data: bytes,
    mime_type: str,
    *,
    kind: str | None = None,
    expected_aadhaar_last4: str | None = None,
) -> PreviewResult:
    """Render a downscaled JPEG preview, masking or hiding Aadhaar numbers."""

    config = rules()["preview"]
    image = _first_page_image(data, mime_type, pdf_dpi=int(config["pdf_dpi"]))
    image = _downscale(image, int(config["max_dimension"]))

    if kind == "aadhaar":
        masked = _mask_aadhaar_preview(
            image,
            min_word_confidence=float(config["aadhaar_min_word_confidence"]),
            max_gap_factor=float(config["aadhaar_max_gap_factor"]),
            mask_padding=int(config["mask_padding"]),
            expected_last4=expected_aadhaar_last4,
        )
        if masked is None:
            return hidden_preview()
        image = masked

    return PreviewResult(
        content=_encode_jpeg(image, int(config["jpeg_quality"])),
        media_type="image/jpeg",
        hidden=False,
    )
