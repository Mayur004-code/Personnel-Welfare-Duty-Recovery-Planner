"""Local presentation assets. No global theme or business settings are changed."""
from __future__ import annotations

from functools import lru_cache
from PIL import Image, ImageOps
from core import config

GREEN = "#263320"
OLIVE = "#4B5320"
GOLD = "#C5A059"
KHAKI = "#C3B091"
OFF_WHITE = "#F4F5F0"
WHITE = "#FFFFFF"
CHARCOAL = "#202820"
TAGLINE = "Supporting Those Who Serve"
SECONDARY = "Duty. Recovery. Wellbeing."
AFFILIATION = "Academic prototype · No Indian Army or Government of India affiliation or endorsement."
AUTH_BACKGROUND = "himalayan_background_full_hd.jpg"
AUTH_OVERLAY = 0.0
AUTH_GAMMA = .78
GLASS_WHITE_OPACITY = .82


def set_windows_identity():
    """Give the taskbar a stable application identity instead of Python's group."""
    import sys
    if sys.platform == "win32":
        import ctypes
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Academic.PersonnelWelfarePlanner")
        except OSError:
            pass  # Cosmetic shell integration must not prevent startup.


def asset(name: str):
    return config.source_root() / "assets" / name


@lru_cache(maxsize=12)
def logo(size: int) -> Image.Image:
    """Contain the complete original emblem, preserving its alpha and proportions."""
    with Image.open(asset("army_welfare_logo.png")) as original:
        return ImageOps.contain(original.convert("RGBA"), (size, size), Image.Resampling.LANCZOS)


@lru_cache(maxsize=16)
def background(width: int, height: int, overlay: float = .70, align_x: float = .5,
               asset_name: str = "himalayan_background.jpg", gamma: float = 1.0) -> Image.Image:
    with Image.open(asset(asset_name)) as original:
        picture = ImageOps.fit(original.convert("RGB"), (width, height), Image.Resampling.LANCZOS,
                               centering=(align_x, .5))
    if gamma != 1.0:
        # Lift the login's shadows without clipping the warm sky highlights.
        curve = [round(255 * (value / 255) ** gamma) for value in range(256)]
        picture = picture.point(curve * 3)
    # A separate overlay never alters either original image on disk.
    return Image.blend(picture, Image.new("RGB", picture.size, GREEN), overlay)
