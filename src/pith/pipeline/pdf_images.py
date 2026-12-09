"""Pages that are mostly picture, from poppler's image list: a page with a big figure and a caption has
plenty of text and is not a low-text page, so the text count alone cannot see it."""
from __future__ import annotations

import re
import shutil
import subprocess

from pith import procs

IMAGE_HEAVY_RATIO = 0.25  # embedded pictures covering this share of the page make it image-heavy
_SIZE = re.compile(rb"Page size:\s+([\d.]+) x ([\d.]+) pts")


def image_heavy_pages(path, max_pages: int, timeout: float = 30) -> list[int]:
    """Pages (1-based) where embedded raster images cover at least IMAGE_HEAVY_RATIO of the page; empty
    when poppler's pdfinfo/pdfimages are missing or fail. Pictures drawn as vector graphics are not
    embedded images and are not seen."""
    info, lister = shutil.which("pdfinfo"), shutil.which("pdfimages")
    if not info or not lister:
        return []
    try:
        head = procs.run([info, str(path)], timeout=timeout, text=False)
        rows = procs.run([lister, "-list", "-l", str(max_pages), str(path)], timeout=timeout, text=False)
    except (OSError, subprocess.TimeoutExpired):
        return []
    size = _SIZE.search(head.stdout)
    if head.returncode or rows.returncode or not size:
        return []
    page_area = float(size.group(1)) * float(size.group(2)) / 72 ** 2  # square inches
    covered: dict[int, float] = {}
    for line in rows.stdout.decode(errors="replace").splitlines()[2:]:
        f = line.split()
        if len(f) < 14 or f[2] != "image":
            continue
        try:
            page, w, h, xppi, yppi = int(f[0]), int(f[3]), int(f[4]), float(f[12]), float(f[13])
        except ValueError:
            continue
        if xppi > 0 and yppi > 0:
            covered[page] = covered.get(page, 0.0) + (w / xppi) * (h / yppi)
    return sorted(p for p, area in covered.items() if area >= IMAGE_HEAVY_RATIO * page_area)
