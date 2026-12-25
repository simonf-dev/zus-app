"""Noty v PDF: převedou se na obrázky, protože mobilní prohlížeče PDF ve stránce neukážou."""

from __future__ import annotations

import os
import threading

MAX_PAGES = 30
WIDTH_PX = 1600
_lock = threading.Lock()  # PDFium neumí běžet ve více vláknech


def is_pdf(path: str) -> bool:
    return path.endswith(".pdf")


def page_path(pdf_path: str, n: int) -> str:
    return os.path.join(os.path.dirname(pdf_path), f"page-{n}.png")


def page_count(pdf_path: str) -> int:
    n = 0
    while os.path.exists(page_path(pdf_path, n + 1)):
        n += 1
    return n


def render(pdf_path: str) -> None:
    """Uloží stránky vedle PDF jako page-1.png, page-2.png…"""
    import pypdfium2 as pdfium

    with _lock:
        try:
            doc = pdfium.PdfDocument(pdf_path)
        except pdfium.PdfiumError:
            raise ValueError("PDF se nepodařilo otevřít. Není zamčené heslem?")
        try:
            if not 0 < len(doc) <= MAX_PAGES:
                raise ValueError(f"PDF může mít nejvýš {MAX_PAGES} stran.")
            for i in range(len(doc)):
                page = doc[i]
                w, h = page.get_size()
                # protáhlá stránka nesmí vyrobit obří obrázek
                scale = min(WIDTH_PX / w, 3 * WIDTH_PX / h)
                page.render(scale=scale, grayscale=True).to_pil().save(page_path(pdf_path, i + 1))
        finally:
            doc.close()
