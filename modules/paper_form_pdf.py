"""Hindi blank-form PDF using Windows' complex-script text renderer.

    Whole strings are drawn via DrawTextW, so Devanagari vowel marks/conjuncts
    are shaped by Windows instead of ReportLab's unshaped default fonts. The
    printable page is embedded as a 200 dpi image using existing Pillow/ReportLab.
    No extra font, printing dependency, or personnel data is bundled.
"""
from __future__ import annotations

import ctypes
import io
import sys
from ctypes import wintypes

from PIL import Image, ImageDraw
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas

from core.errors import AppError
from modules.paper_language import HINDI, TEXT, localized_questions


class _BitmapHeader(ctypes.Structure):
    _fields_ = [('size', wintypes.DWORD), ('width', wintypes.LONG), ('height', wintypes.LONG),
                ('planes', wintypes.WORD), ('bits', wintypes.WORD), ('compression', wintypes.DWORD),
                ('image_size', wintypes.DWORD), ('xppm', wintypes.LONG), ('yppm', wintypes.LONG),
                ('colors_used', wintypes.DWORD), ('important', wintypes.DWORD)]


class _BitmapInfo(ctypes.Structure):
    _fields_ = [('header', _BitmapHeader), ('colors', wintypes.DWORD * 1)]


class _WindowsPage:
    def __init__(self, width, height):
        self.width, self.height = width, height
        self.gdi = ctypes.WinDLL('gdi32', use_last_error=True)
        self.user = ctypes.WinDLL('user32', use_last_error=True)
        g = self.gdi
        g.CreateCompatibleDC.argtypes, g.CreateCompatibleDC.restype = [wintypes.HDC], wintypes.HDC
        g.CreateDIBSection.argtypes = [wintypes.HDC, ctypes.POINTER(_BitmapInfo), wintypes.UINT,
                                      ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD]
        g.CreateDIBSection.restype = wintypes.HBITMAP
        g.SelectObject.argtypes, g.SelectObject.restype = [wintypes.HDC, wintypes.HANDLE], wintypes.HANDLE
        g.CreateFontW.argtypes = [ctypes.c_int]*5 + [wintypes.DWORD]*8 + [wintypes.LPCWSTR]
        g.CreateFontW.restype = wintypes.HFONT
        g.SetBkMode.argtypes = [wintypes.HDC, ctypes.c_int]
        g.SetTextColor.argtypes = [wintypes.HDC, wintypes.DWORD]
        g.DeleteObject.argtypes = [wintypes.HANDLE]
        g.DeleteDC.argtypes = [wintypes.HDC]
        self.user.DrawTextW.argtypes = [wintypes.HDC, wintypes.LPCWSTR, ctypes.c_int,
                                        ctypes.POINTER(wintypes.RECT), wintypes.UINT]
        self.user.DrawTextW.restype = ctypes.c_int
        self.dc, self.bitmap = g.CreateCompatibleDC(None), None
        self.old_bitmap = self.old_font = None
        self.fonts = {}
        self.pixels = ctypes.c_void_p()
        try:
            if not self.dc:
                raise AppError('Windows could not create the Hindi printing surface.')
            info = _BitmapInfo()
            info.header = _BitmapHeader(ctypes.sizeof(_BitmapHeader), width, -height, 1, 32, 0, 0, 0, 0, 0, 0)
            self.bitmap = g.CreateDIBSection(self.dc, ctypes.byref(info), 0, ctypes.byref(self.pixels), None, 0)
            if not self.bitmap or not self.pixels.value:
                raise AppError('Windows could not prepare the Hindi questionnaire for printing.')
            self.old_bitmap = g.SelectObject(self.dc, self.bitmap)
            ctypes.memset(self.pixels, 255, width*height*4)
            g.SetBkMode(self.dc, 1)
            g.SetTextColor(self.dc, 0x003A2314)
        except Exception:
            self.close()
            raise

    def text(self, text, x, y, width, size=33, bold=False):
        key = (size, bold)
        if key not in self.fonts:
            font = self.gdi.CreateFontW(-size, 0, 0, 0, 700 if bold else 400,
                                       0, 0, 0, 1, 0, 0, 4, 0, 'Nirmala UI')
            if not font:
                raise AppError('Windows could not load a Unicode font for the Hindi form.')
            self.fonts[key] = font
        old = self.gdi.SelectObject(self.dc, self.fonts[key])
        if self.old_font is None:
            self.old_font = old
        rect = wintypes.RECT(x, y, x+width, self.height)
        flags = 0x10 | 0x800  # DT_WORDBREAK | DT_NOPREFIX
        height = self.user.DrawTextW(self.dc, text, -1, ctypes.byref(rect), flags | 0x400)
        if not height or y+height > self.height-80:
            raise AppError('The Hindi questionnaire text does not fit on the printable page.')
        rect.bottom = y+height
        if not self.user.DrawTextW(self.dc, text, -1, ctypes.byref(rect), flags):
            raise AppError('Windows could not render the Hindi questionnaire text.')
        return height

    def image(self):
        self.gdi.GdiFlush()
        return Image.frombytes('RGB', (self.width, self.height),
                               ctypes.string_at(self.pixels, self.width*self.height*4), 'raw', 'BGRX')

    def close(self):
        if self.dc:
            if self.old_font:
                self.gdi.SelectObject(self.dc, self.old_font)
            for font in self.fonts.values():
                self.gdi.DeleteObject(font)
            if self.old_bitmap:
                self.gdi.SelectObject(self.dc, self.old_bitmap)
            if self.bitmap:
                self.gdi.DeleteObject(self.bitmap)
            self.gdi.DeleteDC(self.dc)
            self.dc = None


def hindi_blank_questionnaire(questions: list[dict]) -> bytes:
    if sys.platform != 'win32':
        raise AppError('Hindi PDF printing uses the Windows Unicode text renderer. Use a Windows installation.')
    questions = localized_questions(questions, HINDI)
    page = _WindowsPage(1654, 2339)  # A4 at 200 dpi.
    margin, width, y = 142, 1370, 125
    try:
        def write(text, *, size=33, bold=False, gap=22):
            nonlocal y
            y += page.text(text, margin, y, width, size, bold)+gap
        write('कुशलक्षेम प्रश्नावली (कागज़ी फ़ॉर्म)', size=48, bold=True, gap=30)
        write('अपनी पाली के अंत में यह फ़ॉर्म भरकर ड्यूटी क्लर्क को दें। हर प्रश्न के लिए एक अंक पर गोला लगाएँ। '
              'यह चिकित्सकीय परीक्षण नहीं है।', gap=30)
        write('कार्मिक आईडी: ____________________     तारीख (YYYY-MM-DD): ______________', size=30)
        write('समय (HH:MM): ______________', size=30, gap=35)
        if any(not q['translation_available'] for q in questions):
            write(TEXT[HINDI]['custom_notice'], size=28)
        for number, question in enumerate(questions, 1):
            write(f"{number}. {question['question_text']}", bold=True, gap=8)
            write(f"1 = {question['low_label']}     [ 1 ]   [ 2 ]   [ 3 ]   [ 4 ]   [ 5 ]     5 = {question['high_label']}",
                  size=30, gap=35)
        write('टिप्पणी (वैकल्पिक)। स्थान, मार्ग या परिचालन संबंधी विवरण न लिखें।', size=30)
        rule_ys = [y+20, y+80, y+140]
        y += 185
        write('ड्यूटी क्लर्क के उपयोग के लिए। दर्ज करने वाले का नाम: ______________  तारीख: __________', size=29)
        image = page.image()
    finally:
        page.close()
    draw = ImageDraw.Draw(image)
    for line_y in rule_ys:
        draw.line((margin, line_y, margin+width, line_y), fill='#c6cedb', width=2)
    buffer = io.BytesIO()
    pdf = Canvas(buffer, pagesize=A4, pageCompression=1)
    pdf.setTitle('Wellbeing Questionnaire (Hindi)')
    pdf.setAuthor('Welfare Planner')
    pdf.drawImage(ImageReader(image), 0, 0, width=A4[0], height=A4[1])
    pdf.showPage()
    pdf.save()
    return buffer.getvalue()
