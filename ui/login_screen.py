"""Login screen, first-run Administrator setup, and the change-password dialog."""
from __future__ import annotations

from collections.abc import Callable

import customtkinter as ctk

from core import config
from core.errors import AppError
from ui import theme
from core import branding as brand
from ui.branding import AuthenticationBrand, logo_label, olive_button
from ui.components import Banner, Dialog, entry, field, label, primary_button, secondary_button
from ui.frosted_glass import FrostedLoginCard


class LoginScreen(ctk.CTkFrame):
    def __init__(self, parent, app, notice: tuple[str, str] | None = None):
        super().__init__(parent, fg_color=brand.GREEN, corner_radius=0)
        self.app = app
        self.background = AuthenticationBrand(self)
        self.background.place(x=0, y=0, relwidth=1, relheight=1)
        self.side = side = ctk.CTkScrollableFrame(self, width=398, height=450,
                                       fg_color=brand.WHITE, bg_color=brand.GREEN,
                                       corner_radius=14, border_width=1, border_color=brand.KHAKI,
                                       scrollbar_fg_color=brand.WHITE,
                                       scrollbar_button_color=brand.KHAKI,
                                       scrollbar_button_hover_color=brand.OLIVE)
        side.place(relx=.065, rely=.5, anchor="w")
        self.form = ctk.CTkFrame(side, fg_color=brand.WHITE, corner_radius=0)
        self.form.pack(fill="x")
        heading = ctk.CTkFrame(self.form, fg_color="transparent")
        heading.pack(fill="x", padx=28, pady=(18, 10))
        self.small_logo = logo_label(heading, 44)
        self.small_logo.configure(width=44, height=44)
        self.small_logo.pack(side="left", padx=(0, 12))
        label(heading, config.APP_NAME.replace(" & ", " &\n"), theme.F_H3, brand.CHARCOAL,
              anchor="w", justify="left").pack(side="left")
        ctk.CTkFrame(self.form, height=1, fg_color=brand.GOLD, corner_radius=0).pack(fill="x", padx=28)
        self.banner = Banner(self.form)
        if app.services.auth.needs_first_run_setup():
            self._build_first_run()
        else:
            self._build_login()
        if notice:
            self.banner.show(*notice)
        label(self.form, brand.TAGLINE, theme.F_SMALL, brand.OLIVE).pack(pady=(0, 2))
        label(self.form, brand.AFFILIATION, (theme.FONT_FAMILY, 10), theme.INK_MUTED,
              wraplength=330, justify="center").pack(fill="x", padx=28, pady=(0, 14))
        self._card_size = None
        self.bind("<Configure>", self._fit_card, add="+")
        self.form.bind("<Configure>", self._fit_card, add="+")
        self.glass = FrostedLoginCard(self)

    def destroy(self):
        if hasattr(self, "glass"):
            self.glass.destroy()
        super().destroy()

    def _fit_card(self, _event=None):
        """Keep the floating card inside the window; tall forms scroll internally."""
        scale = self._get_widget_scaling()
        available = max(160, int(self.winfo_height() / scale) - 72)
        content = max(1, int(self.form.winfo_reqheight() / scale))
        height = min(content, available)
        if height != self._card_size:
            self._card_size = height
            self.side.configure(height=height)

    def _heading(self, title: str, subtitle: str) -> None:
        label(self.form, title, theme.F_TITLE, anchor="w").pack(fill="x", padx=28, pady=(16, 0))
        label(self.form, subtitle, theme.F_BODY, theme.INK_SECONDARY, anchor="w", justify="left",
              wraplength=330).pack(fill="x", padx=28, pady=(2, 14))
        self.banner.place_with(fill="x", padx=28, pady=(0, 10), after=self.form.winfo_children()[-1])

    def _input(self, title: str, show: str = "", hint: str = "") -> ctk.CTkEntry:
        block = field(self.form, title)
        block.pack(fill="x", padx=28, pady=(0, 10))
        widget = entry(block, show=show, width=330)
        widget.pack(fill="x")
        if hint:
            label(block, hint, theme.F_SMALL, theme.INK_MUTED, anchor="w", justify="left", wraplength=330).pack(fill="x")
        return widget

    # ---------------------------------------------------------------------- login
    def _build_login(self) -> None:
        self._heading("Welcome Back", "Administrators and Duty Clerks only.")
        self.username = self._input("Username")
        self.password = self._input("Password", show="•")
        self.show_var = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(self.form, text="Show password", variable=self.show_var, font=theme.F_SMALL,
                        text_color=theme.INK_SECONDARY, checkbox_width=18, checkbox_height=18, corner_radius=4,
                        command=lambda: self.password.configure(show="" if self.show_var.get() else "•"),
                        ).pack(anchor="w", padx=28, pady=(0, 12))
        self.sign_in_button = olive_button(primary_button(self.form, "Sign in", self.do_login, width=330))
        self.sign_in_button.pack(fill="x", padx=28, pady=(0, 26))
        self.username.bind("<Return>", lambda _e: self.password.focus_set())
        self.password.bind("<Return>", lambda _e: self.do_login())
        self.after(100, self.username.focus_set)

    def do_login(self) -> None:
        try:
            session = self.app.services.auth.login(self.username.get(), self.password.get())
        except AppError as error:
            self.password.delete(0, "end")
            self.banner.show("error", str(error))
            return
        self.app.on_login(session)

    # ------------------------------------------------------------------ first run
    def _build_first_run(self) -> None:
        self._heading("Create the Administrator",
                      "No accounts exist yet. This one-time step creates the first Administrator. "
                      "The application ships with no default password.")
        self.username = self._input("Username", hint="3-32 letters, digits, dot, hyphen or underscore")
        self.full_name = self._input("Full name")
        self.password = self._input("Password", show="•",
                                    hint="At least 10 characters with upper case, lower case and a digit")
        self.confirm_password = self._input("Confirm password", show="•")
        self.create_button = olive_button(primary_button(self.form, "Create Administrator", self.do_first_run, width=330))
        self.create_button.pack(fill="x", padx=28, pady=(6, 26))
        self.after(100, self.username.focus_set)

    def do_first_run(self) -> None:
        if self.password.get() != self.confirm_password.get():
            self.banner.show("error", "The two passwords do not match.")
            return
        try:
            self.app.services.auth.create_first_administrator(
                self.username.get(), self.full_name.get(), self.password.get())
            session = self.app.services.auth.login(self.username.get(), self.password.get())
        except AppError as error:
            self.banner.show("error", str(error))
            return
        self.app.on_login(session)


class ChangePasswordDialog(Dialog):
    """Used from the sidebar, and forced at first login with a temporary password."""

    def __init__(self, parent, app, forced: bool = False, on_done: Callable | None = None):
        super().__init__(parent, "Set a new password" if forced else "Change password", width=400)
        self.app = app
        self.forced = forced
        self.on_done = on_done
        if forced:
            self.banner.show("warning", "You signed in with a temporary password. Choose your own to continue.")
        block = field(self.content, "Current password")
        block.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        self.current = entry(block, show="•")
        self.current.pack(fill="x")
        block = field(self.content, "New password")
        block.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        self.new = entry(block, show="•")
        self.new.pack(fill="x")
        label(block, "At least 10 characters with upper case, lower case and a digit", theme.F_SMALL,
              theme.INK_MUTED, anchor="w").pack(fill="x")
        block = field(self.content, "Confirm new password")
        block.grid(row=2, column=0, sticky="ew")
        self.confirm = entry(block, show="•")
        self.confirm.pack(fill="x")
        self.save_button = primary_button(self.actions, "Save password", self.save, width=130)
        self.save_button.pack(side="right")
        self.cancel_button = secondary_button(self.actions, "Log out instead" if forced else "Cancel", self.close, width=110)
        self.cancel_button.pack(side="right", padx=(0, 8))
        self.confirm.bind("<Return>", lambda _e: self.save())

    def save(self) -> None:
        if self.new.get() != self.confirm.get():
            self.show_error("The two new passwords do not match.")
            return
        if self.attempt(lambda: self.app.services.auth.change_password(
                self.app.session, self.current.get(), self.new.get())):
            done = self.on_done
            super().close()
            if done:
                done()

    def close(self) -> None:
        super().close()
        if self.forced:
            self.app.logout()
