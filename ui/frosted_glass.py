"""Local, simulated glass for the authentication card only.

Tk has no per-widget alpha blur. Composite the matching scene behind this card,
then paint it into its frame canvases. Static copy is drawn on those surfaces;
entries, buttons, checkbox and status banners keep their native interactive controls.
All Tk work happens on the UI thread, on debounced geometry/scroll events.
"""
from __future__ import annotations

import tkinter as tk

import customtkinter as ctk
from PIL import Image, ImageDraw, ImageFilter, ImageStat, ImageTk

from core import branding as brand
from ui.components import Banner


class FrostedLoginCard:
    def __init__(self, owner):
        self.owner = owner
        self._job = None
        self._signature = None
        self._photos = {}
        self._items = {}
        self._label_sizes = {}
        self._texts = {}
        self._closed = False
        owner.bind("<Configure>", self.schedule, add="+")
        owner.form.bind("<Configure>", self.schedule, add="+")
        owner.side._parent_frame.bind("<Configure>", self.schedule, add="+")
        owner.side._parent_canvas.configure(yscrollcommand=self._scrolled)
        self.schedule()

    def _scrolled(self, first, last):
        self.owner.side._scrollbar.set(first, last)
        self.schedule()

    def schedule(self, _event=None):
        if self._closed:
            return
        if self._job is not None:
            self.owner.after_cancel(self._job)
        self._job = self.owner.after(100, self._render)

    def _box(self, widget):
        x = widget.winfo_rootx() - self.owner.winfo_rootx()
        y = widget.winfo_rooty() - self.owner.winfo_rooty()
        return x, y, x + max(1, widget.winfo_width()), y + max(1, widget.winfo_height())

    def _tint(self, widget):
        x1, y1, x2, y2 = self._box(widget)
        # Clip sampling to the visible scene, including while a tall form scrolls.
        x1, y1 = max(0, min(x1, self._glass.width-1)), max(0, min(y1, self._glass.height-1))
        x2, y2 = max(x1+1, min(x2, self._glass.width)), max(y1+1, min(y2, self._glass.height))
        rgb = ImageStat.Stat(self._glass.crop((x1, y1, x2, y2))).mean
        return "#" + "".join(f"{round(value):02x}" for value in rgb[:3])

    def _paint_frame(self, frame, *, rounded=False):
        canvas = frame._canvas
        box = self._box(canvas)
        picture = self._glass.crop(box)
        if rounded:
            original = self._scene.crop(box)
            scale = frame._get_widget_scaling()
            mask = Image.new("L", picture.size, 0)
            radius = round(14 * scale)
            rect = (0, 0, picture.width-1, picture.height-1)
            ImageDraw.Draw(mask).rounded_rectangle(rect, radius, fill=255)
            picture = Image.composite(picture, original, mask)
            ImageDraw.Draw(picture).rounded_rectangle(rect, radius, outline="#f5f3e9",
                                                     width=max(1, round(scale)))
        photo = ImageTk.PhotoImage(picture, master=canvas)
        self._photos[canvas] = photo
        if canvas not in self._items:
            self._items[canvas] = canvas.create_image(0, 0, image=photo, anchor="nw", tags="glass_surface")
        else:
            canvas.itemconfigure(self._items[canvas], image=photo)
        canvas.tag_raise("glass_surface")

    def _style_children(self, widget):
        for child in widget.winfo_children():
            if not isinstance(child, (ctk.CTkFrame, ctk.CTkLabel, ctk.CTkEntry,
                                      ctk.CTkButton, ctk.CTkCheckBox)):
                continue
            tint = self._tint(child)
            child.configure(bg_color=tint)
            if isinstance(child, Banner):
                # Preserve meaningful success/error backgrounds and their contents.
                continue
            if isinstance(child, ctk.CTkFrame):
                if child.cget("fg_color") == brand.GOLD:
                    continue
                child.configure(fg_color=tint)
                self._paint_frame(child)
                self._style_children(child)
            elif isinstance(child, ctk.CTkLabel):
                child.configure(fg_color="transparent")
                if child.cget("image") is None:
                    self._paint_text(child)
            elif isinstance(child, ctk.CTkCheckBox):
                child.configure(text_color=brand.CHARCOAL)

    def _paint_text(self, label):
        """Draw static copy on its glass canvas, avoiding opaque label rectangles.

        The CTkLabel keeps its text/font API and requested geometry. Interactive
        fields/buttons and dynamic status messages keep their native widgets.
        """
        if label not in self._label_sizes:
            scale = label._get_widget_scaling()
            self._label_sizes[label] = (label.winfo_reqwidth()/scale, label.winfo_reqheight()/scale)
            label.configure(width=self._label_sizes[label][0], height=self._label_sizes[label][1])
        label._label.grid_remove()
        self._paint_frame(label)
        canvas = label._canvas
        anchor = label.cget("anchor")
        x = 1 if "w" in anchor else canvas.winfo_width()-1 if "e" in anchor else canvas.winfo_width()/2
        wrap = label.cget("wraplength")
        options = dict(text=label.cget("text"), fill=brand.CHARCOAL,
                       font=label._apply_font_scaling(label.cget("font")),
                       anchor="w" if "w" in anchor else "e" if "e" in anchor else "center",
                       justify=label._label.cget("justify"),
                       width=label._apply_widget_scaling(wrap) if wrap else 0)
        if label not in self._texts:
            self._texts[label] = canvas.create_text(x, canvas.winfo_height()/2, tags="glass_text", **options)
        else:
            canvas.coords(self._texts[label], x, canvas.winfo_height()/2)
            canvas.itemconfigure(self._texts[label], **options)
        canvas.tag_raise("glass_text")

    def _render(self):
        self._job = None
        if self._closed or not self.owner.winfo_ismapped():
            return
        owner = self.owner
        side = owner.side
        frame = side._parent_frame
        signature = (owner.winfo_width(), owner.winfo_height(), self._box(frame),
                     self._box(owner.form), side._parent_canvas.yview(),
                     owner.banner.kind, tuple((str(w), self._box(w)) for w in owner.form.winfo_children()
                                               if w.winfo_ismapped()))
        if signature == self._signature:
            return
        self._signature = signature
        self._scene = brand.background(owner.winfo_width(), owner.winfo_height(), brand.AUTH_OVERLAY, 1.0,
                                        brand.AUTH_BACKGROUND, brand.AUTH_GAMMA)
        scale = owner._get_widget_scaling()
        blurred = self._scene.filter(ImageFilter.GaussianBlur(18 * scale))
        self._glass = Image.blend(blurred, Image.new("RGB", blurred.size, "#f9faf7"),
                                  brand.GLASS_WHITE_OPACITY)
        tint = self._tint(frame)
        side.configure(fg_color=tint, scrollbar_fg_color=tint, border_color="#f5f3e9")
        side._scrollbar.configure(bg_color=tint)
        tk.Frame.configure(side, bg=tint)
        side._parent_canvas.configure(bg=tint)
        self._paint_frame(frame, rounded=True)
        owner.form.configure(fg_color=self._tint(owner.form))
        self._paint_frame(owner.form)
        self._style_children(owner.form)

    def destroy(self):
        self._closed = True
        if self._job is not None:
            self.owner.after_cancel(self._job)
            self._job = None
        self._photos.clear()
        self._items.clear()
        self._texts.clear()
        self._label_sizes.clear()
        self._scene = None
        self._glass = None
