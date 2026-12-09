"""Extractor for images: OCR, else a vision backend."""
from pith import memo
from pith.pipeline.extractors.base import (
    Extracted, ExtractCtx, NeedsClarificationError, register)
from pith.pipeline.note import real_title
from pith.pipeline.ocr_clean import clean_ocr
from pith.providers.ports import ProviderError

NO_OCR = "no OCR backend; install tesseract"
_PROMPT = "Transcribe all text visible in this image, then briefly describe it."
_BRIEF = ("In 2-3 plain sentences say what this image shows and what it is about; name the subject, "
          "app or site if you can tell. Then, if the image shows any web links, write each one "
          "exactly as printed, one per line. Do not transcribe any other text.")


@register("image")
def extract(ctx: ExtractCtx) -> Extracted:
    """Read text from the image via the first `ocr` backend, else `describe`."""
    sha = ctx.row["blob_sha256"]
    if not sha:
        raise NeedsClarificationError("image item has no file")
    path = ctx.blobs.path(sha)
    ocr = ctx.registry.first("ocr")
    if ocr is not None:
        text, how = ocr.read(path), "ocr"
    elif (vision := ctx.registry.first("describe")) is not None:
        text, how = memo.describe(vision, [path], _PROMPT, max_tokens=4096), "vision"
    else:
        raise NeedsClarificationError(NO_OCR)
    text = (text or "").replace("\x00", "").strip()
    if how == "ocr":
        text = clean_ocr(text)
    if not text:
        raise NeedsClarificationError("no text found in image", pasteable=True)
    name = real_title(ctx.row["original_filename"]) or None  # "photo.jpg" says nothing; the note names itself
    sections, vision = None, ctx.registry.first("describe") if how == "ocr" else None
    if how == "vision":
        sections = [("vision", text)]
    if vision is not None:  # a brief of what the picture is, next to the exact text
        try:
            brief = (memo.describe(vision, [path], _BRIEF, max_tokens=400) or "").replace("\x00", "").strip()
        except ProviderError:  # the brief is a bonus; the text is already in hand
            brief = ""
        if brief:
            sections = [("ocr", text), ("vision", brief)]
    return Extracted(name, None, ctx.row["canonical_url"], "image", text, sections=sections,
                     metadata={"via": how}, original_sha=sha)
