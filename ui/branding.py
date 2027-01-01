"""Scoped branding widgets for authentication, navigation and the dashboard only."""
from __future__ import annotations

from datetime import datetime
import customtkinter as ctk

from core import branding as brand
from ui import theme
from ui.components import StatTile, label


def logo_label(parent, size: int):
    picture = brand.logo(size * 2)
    image = ctk.CTkImage(light_image=picture, dark_image=picture,
                         size=(picture.width / 2, picture.height / 2))
    return ctk.CTkLabel(parent, text="", image=image, fg_color="transparent")


class ScenicPanel(ctk.CTkFrame):
    """One cached image at the back; debounce resizing and cancel pending work on close."""

    def __init__(self, parent, *, overlay=.70, align_x=.5,
                 asset_name="himalayan_background.jpg", gamma=1.0, **kwargs):
        super().__init__(parent, fg_color=brand.GREEN, corner_radius=0, **kwargs)
        self._overlay = overlay
        self._align_x = align_x
        self._asset_name = asset_name
        self._gamma = gamma
        self._resize_job = None
        self._picture = None
        self.photo = ctk.CTkLabel(self, text="", fg_color=brand.GREEN)
        self.photo.place(x=0, y=0, relwidth=1, relheight=1)
        self.bind("<Configure>", self._schedule_resize, add="+")

    def _schedule_resize(self, _event=None):
        if self._resize_job is not None:
            self.after_cancel(self._resize_job)
        self._resize_job = self.after(100, self._draw_background)

    def _draw_background(self):
        self._resize_job = None
        scale = self._get_widget_scaling()
        width, height = max(16, int(self.winfo_width() / scale)), max(16, int(self.winfo_height() / scale))
        if not brand.asset(self._asset_name).exists():
            return
        picture = brand.background(width * 2, height * 2, self._overlay, self._align_x, self._asset_name, self._gamma)
        self._picture = ctk.CTkImage(light_image=picture, dark_image=picture, size=(width, height))
        self.photo.configure(image=self._picture)

    def destroy(self):
        if self._resize_job is not None:
            self.after_cancel(self._resize_job)
            self._resize_job = None
        super().destroy()


class AuthenticationBrand(ScenicPanel):
    """Full-window photograph; authentication itself floats above this surface."""

    def __init__(self, parent):
        # The scenic asset is already dark at the left. Retain the dawn light and
        # personnel at the right instead of obscuring them with the banner overlay.
        super().__init__(parent, overlay=brand.AUTH_OVERLAY, align_x=1.0,
                         asset_name=brand.AUTH_BACKGROUND, gamma=brand.AUTH_GAMMA)


class WelcomeBanner(ScenicPanel):
    def __init__(self, parent, app):
        super().__init__(parent, height=112)
        self.pack_propagate(False)
        inner = ctk.CTkFrame(self, fg_color=brand.GREEN, corner_radius=8)
        inner.place(x=12, rely=.5, anchor="w", relwidth=.72, relheight=.84)
        logo_label(inner, 72).pack(side="left", padx=(8, 14), pady=8)
        text = ctk.CTkFrame(inner, fg_color="transparent")
        text.pack(side="left", fill="both", expand=True, pady=8)
        label(text, brand.TAGLINE, (theme.FONT_FAMILY, 18, "bold"), brand.WHITE,
              anchor="w").pack(fill="x")
        label(text, brand.SECONDARY, theme.F_SMALL, brand.KHAKI, anchor="w").pack(fill="x")
        self.user_label = label(text, "", theme.F_SMALL, brand.OFF_WHITE, anchor="w")
        self.user_label.pack(fill="x", pady=(4, 0))
        self.app = app
        self.refresh()

    def refresh(self):
        self.user_label.configure(text=f"{self.app.session.full_name}  ·  {self.app.session.role}  ·  "
                                       f"{datetime.now():%d %b %Y}")


class DashboardStatTile(StatTile):
    """Retain StatTile's actual value/note API; colour only dashboard accents."""

    def __init__(self, parent, title: str, icon: str):
        super().__init__(parent, title)
        self.value.configure(text_color=brand.CHARCOAL)
        self._accent = label(self, icon, theme.F_ICON, brand.OLIVE, width=22)
        self._accent.place(relx=1, x=-12, y=10, anchor="ne")
        self.configure(border_color="#d9ddcf")


def olive_button(button):
    button.configure(fg_color=brand.OLIVE, hover_color=brand.GREEN, text_color=brand.WHITE)
    return button
