import ctypes as c
from ctypes import wintypes as w
import math

import pymupdf as pdf
from PIL import Image

from pdf_document import apply_document_edits, apply_highlights, group_marks, open_document, rasterize


class PrintDialog(c.Structure):
    _fields_ = [
        ("size", w.DWORD), ("owner", w.HWND), ("mode", w.HGLOBAL), ("names", w.HGLOBAL),
        ("dc", w.HDC), ("flags", w.DWORD), ("first", w.WORD), ("last", w.WORD),
        ("minimum", w.WORD), ("maximum", w.WORD), ("copies", w.WORD),
        ("instance", w.HINSTANCE), ("data", w.LPARAM),
        ("print_hook", c.c_void_p), ("setup_hook", c.c_void_p),
        ("print_template", w.LPCWSTR), ("setup_template", w.LPCWSTR),
        ("print_handle", w.HGLOBAL), ("setup_handle", w.HGLOBAL),
    ]


class DocInfo(c.Structure):
    _fields_ = [
        ("size", c.c_int), ("name", w.LPCWSTR), ("output", w.LPCWSTR),
        ("datatype", w.LPCWSTR), ("flags", w.DWORD),
    ]


class BitmapHeader(c.Structure):
    _fields_ = [
        ("size", w.DWORD), ("width", w.LONG), ("height", w.LONG),
        ("planes", w.WORD), ("bits", w.WORD), ("compression", w.DWORD),
        ("image_size", w.DWORD), ("x_pixels_per_meter", w.LONG),
        ("y_pixels_per_meter", w.LONG), ("colors_used", w.DWORD), ("important_colors", w.DWORD),
    ]


PD_PAGENUMS = 0x2
PD_NOSELECTION = 0x4
PD_RETURNDC = 0x100
PD_USEDEVMODECOPIESANDCOLLATE = 0x40000
PD_DISABLEPRINTTOFILE = 0x80000
PD_HIDEPRINTTOFILE = 0x100000


def choose_printer(owner, page_count, current_page):
    dialog = c.WinDLL("comdlg32", use_last_error=True)
    system = c.WinDLL("kernel32", use_last_error=True)
    user = c.WinDLL("user32", use_last_error=True)
    dialog.PrintDlgW.argtypes = [c.POINTER(PrintDialog)]
    dialog.PrintDlgW.restype = w.BOOL
    dialog.CommDlgExtendedError.restype = w.DWORD
    system.GlobalFree.argtypes = [w.HGLOBAL]
    system.GlobalFree.restype = w.HGLOBAL
    user.GetAncestor.argtypes = [w.HWND, w.UINT]
    user.GetAncestor.restype = w.HWND
    choice = PrintDialog()
    choice.size = c.sizeof(choice)
    choice.owner = user.GetAncestor(owner, 2) or owner
    choice.flags = (PD_RETURNDC | PD_NOSELECTION | PD_USEDEVMODECOPIESANDCOLLATE
                    | PD_DISABLEPRINTTOFILE | PD_HIDEPRINTTOFILE)
    choice.minimum, choice.maximum = 1, min(page_count, 65535)
    choice.first = choice.last = min(current_page + 1, choice.maximum)
    choice.copies = 1
    try:
        if not dialog.PrintDlgW(c.byref(choice)):
            reason = dialog.CommDlgExtendedError()
            if reason:
                raise OSError(f"Windows の印刷ダイアログを開けません（0x{reason:04X}）。")
            return None
        if not choice.dc:
            raise OSError("プリンターに接続できません。")
        pages = (range(choice.first - 1, min(choice.last, page_count))
                 if choice.flags & PD_PAGENUMS else range(page_count))
        return choice.dc, pages
    finally:
        for handle in (choice.mode, choice.names):
            if handle:
                system.GlobalFree(handle)


def printer_api():
    api = c.WinDLL("gdi32", use_last_error=True)
    for name in ("DeleteDC", "StartPage", "EndPage", "EndDoc", "AbortDoc"):
        function = getattr(api, name)
        function.argtypes = [w.HDC]
        function.restype = c.c_int
    api.StartDocW.argtypes = [w.HDC, c.POINTER(DocInfo)]
    api.StartDocW.restype = c.c_int
    api.GetDeviceCaps.argtypes = [w.HDC, c.c_int]
    api.GetDeviceCaps.restype = c.c_int
    api.SetStretchBltMode.argtypes = [w.HDC, c.c_int]
    api.StretchDIBits.argtypes = [
        w.HDC, *([c.c_int] * 8), c.c_char_p, c.POINTER(BitmapHeader), w.UINT, w.DWORD,
    ]
    api.StretchDIBits.restype = c.c_int
    return api


def draw_page(api, dc, page, dpi):
    width, height = page.rect.width, page.rect.height
    scale = min(dpi / 72, math.sqrt(14_000_000 / (width * height)), 7200 / max(width, height))
    pix = page.get_pixmap(matrix=pdf.Matrix(scale, scale), colorspace=pdf.csRGB)
    image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    pixels = image.tobytes("raw", "BGRX")
    header = BitmapHeader(c.sizeof(BitmapHeader), pix.width, -pix.height, 1, 32)
    usable_w, usable_h = api.GetDeviceCaps(dc, 8), api.GetDeviceCaps(dc, 10)
    dpi_x, dpi_y = api.GetDeviceCaps(dc, 88), api.GetDeviceCaps(dc, 90)
    if min(usable_w, usable_h, dpi_x, dpi_y) <= 0:
        raise OSError("プリンターの印刷範囲を取得できません。")
    ratio = min(usable_w / (width * dpi_x), usable_h / (height * dpi_y))
    w_out = max(1, round(width * dpi_x * ratio))
    h_out = max(1, round(height * dpi_y * ratio))
    api.SetStretchBltMode(dc, 4)
    result = api.StretchDIBits(
        dc, (usable_w - w_out) // 2, (usable_h - h_out) // 2, w_out, h_out,
        0, 0, pix.width, pix.height, pixels, c.byref(header), 0, 0x00CC0020,
    )
    if result in (0, -1):
        raise OSError("ページをプリンターに送れませんでした。")


def send_pages(api, dc, pages, name, dpi, output=None):
    info = DocInfo(c.sizeof(DocInfo), name, output, None, 0)
    if api.StartDocW(dc, c.byref(info)) <= 0:
        raise OSError("印刷ジョブを開始できませんでした。")
    try:
        for page in pages:
            if api.StartPage(dc) <= 0:
                raise OSError("ページの印刷を開始できませんでした。")
            draw_page(api, dc, page, dpi)
            if api.EndPage(dc) <= 0:
                raise OSError("ページの印刷を完了できませんでした。")
        if api.EndDoc(dc) <= 0:
            raise OSError("印刷ジョブを確定できませんでした。")
    except Exception:
        api.AbortDoc(dc)
        raise


def flattened_pages(source, page_marks, numbers):
    for number in numbers:
        with pdf.open() as output:
            rasterize(source, output, page_marks, (number,))
            yield output[0]


def print_pdf(owner, data, password, marks, name, page_count, current_page):
    choice = choose_printer(owner, page_count, current_page)
    if choice is None:
        return False
    dc, numbers = choice
    api = printer_api()
    try:
        with open_document(data, password) as source:
            apply_document_edits(source, marks)
            dpi = 200 if source.permissions & pdf.PDF_PERM_PRINT_HQ else 150
            page_marks = group_marks(marks)
            if any(mark.tool == "墨消し" for mark in marks):
                send_pages(api, dc, flattened_pages(source, page_marks, numbers), name, dpi)
            else:
                apply_highlights(source, page_marks)
                send_pages(api, dc, (source[n] for n in numbers), name, dpi)
        return True
    finally:
        api.DeleteDC(dc)
