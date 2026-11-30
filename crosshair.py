#!/usr/bin/env python3
"""Crosshair V2-like transparent click-through overlay for Linux (GTK4 + Cairo)."""

import argparse
import copy
import ctypes
import json
import math
import os
import signal
import sys
from pathlib import Path
import cairo
import gi

if os.environ.get("DISPLAY"):
    os.environ.setdefault("GDK_BACKEND", "x11")

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, GLib, Gtk

try:
    gi.require_version("GdkX11", "4.0")
    from gi.repository import GdkX11
except (ValueError, ImportError):
    GdkX11 = None

try:
    gi.require_version("GLibUnix", "2.0")
    from gi.repository import GLibUnix
    _signal_add = GLibUnix.signal_add
except (ValueError, ImportError):
    _signal_add = GLib.unix_signal_add

CONFIG_PATH = Path.home() / ".config" / "linux-crosshair" / "config.json"
STYLES = ("cross", "cross-dot", "dot", "circle", "t-cross", "x-cross")
OVERLAY_BOX_PX = 320  # Covers max size (60) + gap (30) + offset (50) + outline (6)

DEFAULT_SETTINGS = {
    "style": "cross",
    "color": "#00FF00",
    "size": 12,
    "gap": 4,
    "thickness": 2.0,
    "alpha": 0.95,
    "outline": True,
    "outline_thickness": 2.0,
    "offset_x": 0,
    "offset_y": 0,
}

DEFAULT_PRESETS = {
    "FPS Green": {**DEFAULT_SETTINGS},
    "Sniper Dot": {
        **DEFAULT_SETTINGS,
        "style": "dot",
        "color": "#FF2222",
        "size": 4,
        "gap": 0,
        "thickness": 2.5,
        "alpha": 1.0,
        "outline_thickness": 1.5,
    },
    "Cyan Circle": {
        **DEFAULT_SETTINGS,
        "style": "circle",
        "color": "#00FFFF",
        "size": 14,
        "gap": 0,
        "alpha": 0.9,
        "outline_thickness": 1.5,
    },
}


def sanitize_preset(raw: dict) -> dict:
    clean = {**DEFAULT_SETTINGS, **(raw if isinstance(raw, dict) else {})}
    if clean["style"] not in STYLES:
        clean["style"] = DEFAULT_SETTINGS["style"]
    return clean


def parse_hex(hex_str: str) -> tuple[float, float, float] | None:
    s = hex_str.strip().lstrip("#")
    if len(s) != 6:
        return None
    try:
        return tuple(int(s[i : i + 2], 16) / 255.0 for i in (0, 2, 4))
    except ValueError:
        return None


def load_config() -> dict:
    try:
        data = json.loads(CONFIG_PATH.read_text())
        if isinstance(data.get("presets"), dict) and data["presets"]:
            presets = {k: sanitize_preset(v) for k, v in data["presets"].items()}
            cur = data.get("current_preset")
            if cur not in presets:
                cur = next(iter(presets))
            return {"current_preset": cur, "presets": presets}
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        pass
    return {"current_preset": "FPS Green", "presets": copy.deepcopy(DEFAULT_PRESETS)}


def save_config(cfg: dict) -> None:
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_text(json.dumps(cfg, indent=2))


class CrosshairApp(Gtk.Application):
    def __init__(self, no_gui: bool = False):
        super().__init__(application_id="local.crosshair.v2")
        self.no_gui = no_gui
        self.config = load_config()
        self.settings = self.config["presets"][self.config["current_preset"]]
        self.overlay: Gtk.Window | None = None
        self.area: Gtk.DrawingArea | None = None
        self._syncing = False
        self._save_timer: int = 0
        self._draw_timer: int = 0

    def do_activate(self):
        if self.overlay:
            self.overlay.present()
            return

        css = Gtk.CssProvider()
        css.load_from_data(b"window.overlay { background-color: transparent; }")
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )

        self.overlay = Gtk.Window(application=self, title="Crosshair Overlay")
        self.overlay.add_css_class("overlay")
        self.overlay.set_decorated(False)
        self.overlay.set_can_focus(False)
        self.overlay.set_default_size(OVERLAY_BOX_PX, OVERLAY_BOX_PX)

        self.area = Gtk.DrawingArea()
        self.area.set_content_width(OVERLAY_BOX_PX)
        self.area.set_content_height(OVERLAY_BOX_PX)
        self.area.set_halign(Gtk.Align.CENTER)
        self.area.set_valign(Gtk.Align.CENTER)
        self.area.set_draw_func(self._draw)

        self.overlay.set_child(self.area)
        self.overlay.connect("realize", self._on_overlay_realize)
        self.overlay.connect("map", self._on_overlay_map)
        if not self._is_x11():
            self.overlay.fullscreen()
        self.overlay.present()

        if not self.no_gui:
            self._build_controls()

    def do_shutdown(self):
        if self._draw_timer:
            GLib.source_remove(self._draw_timer)
            self._draw_timer = 0
        if self._save_timer:
            GLib.source_remove(self._save_timer)
            self._flush_save()
        Gtk.Application.do_shutdown(self)

    def _is_x11(self) -> bool:
        return GdkX11 is not None and isinstance(Gdk.Display.get_default(), GdkX11.X11Display)

    def _x11_setup(self, win: Gtk.Window, raise_only: bool = False):
        if not self._is_x11():
            return
        surface = win.get_surface()
        if not surface or not hasattr(surface, "get_xid"):
            return
        xid = surface.get_xid()
        libx11 = ctypes.CDLL("libX11.so.6")
        libx11.XOpenDisplay.argtypes = [ctypes.c_char_p]
        libx11.XOpenDisplay.restype = ctypes.c_void_p
        libx11.XChangeWindowAttributes.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_void_p]
        libx11.XMoveResizeWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_int, ctypes.c_uint, ctypes.c_uint]
        libx11.XRaiseWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        libx11.XFlush.argtypes = [ctypes.c_void_p]
        libx11.XCloseDisplay.argtypes = [ctypes.c_void_p]
        dpy = libx11.XOpenDisplay(None)
        if not dpy:
            return
        try:
            if not raise_only:
                class XSetWindowAttributes(ctypes.Structure):
                    _fields_ = [
                        ("background_pixmap", ctypes.c_ulong),
                        ("background_pixel", ctypes.c_ulong),
                        ("border_pixmap", ctypes.c_ulong),
                        ("border_pixel", ctypes.c_ulong),
                        ("bit_gravity", ctypes.c_int),
                        ("win_gravity", ctypes.c_int),
                        ("backing_store", ctypes.c_int),
                        ("backing_planes", ctypes.c_ulong),
                        ("backing_pixel", ctypes.c_ulong),
                        ("save_under", ctypes.c_int),
                        ("event_mask", ctypes.c_long),
                        ("do_not_propagate_mask", ctypes.c_long),
                        ("override_redirect", ctypes.c_int),
                        ("colormap", ctypes.c_ulong),
                        ("cursor", ctypes.c_ulong),
                    ]

                attrs = XSetWindowAttributes()
                attrs.override_redirect = 1
                libx11.XChangeWindowAttributes(
                    dpy, ctypes.c_ulong(xid), ctypes.c_ulong(1 << 9), ctypes.byref(attrs)
                )
                mon = Gdk.Display.get_default().get_monitors().get_item(0)
                if mon:
                    geo = mon.get_geometry()
                    scale = mon.get_scale() if hasattr(mon, "get_scale") else mon.get_scale_factor()
                    win_w = round(OVERLAY_BOX_PX * scale)
                    win_h = round(OVERLAY_BOX_PX * scale)
                    cx = round(geo.x * scale) + (round(geo.width * scale) - win_w) // 2
                    cy = round(geo.y * scale) + (round(geo.height * scale) - win_h) // 2
                    libx11.XMoveResizeWindow(dpy, ctypes.c_ulong(xid), cx, cy, win_w, win_h)
            libx11.XRaiseWindow(dpy, ctypes.c_ulong(xid))
            libx11.XFlush(dpy)
        finally:
            libx11.XCloseDisplay(dpy)

    def _on_overlay_realize(self, win: Gtk.Window):
        self._x11_setup(win, raise_only=False)
        self._make_click_through(win)

    def _on_overlay_map(self, win: Gtk.Window):
        self._make_click_through(win)
        self._x11_setup(win, raise_only=False)

    def _make_click_through(self, win: Gtk.Window):
        surface = win.get_surface()
        if surface:
            surface.set_input_region(cairo.Region())

    def _draw(self, _area, cr: cairo.Context, w: int, h: int):
        s = self.settings
        rgb = parse_hex(s["color"]) or (0.0, 1.0, 0.0)
        cx = w / 2.0 + s["offset_x"]
        cy = h / 2.0 + s["offset_y"]

        if s["outline"]:
            self._render_shape(
                cr, cx, cy, (0.0, 0.0, 0.0, s["alpha"]), s["thickness"] + s["outline_thickness"] * 2
            )
        self._render_shape(cr, cx, cy, (*rgb, s["alpha"]), s["thickness"])

    def _render_shape(self, cr: cairo.Context, cx: float, cy: float, rgba: tuple, lw: float):
        s = self.settings
        style, size, gap = s["style"], s["size"], s["gap"]
        cr.set_source_rgba(*rgba)
        cr.set_line_width(lw)
        cr.set_line_cap(cairo.LINE_CAP_SQUARE)

        if style in ("dot", "cross-dot", "circle"):
            dot_r = max(1.5, lw * 0.75) if style != "dot" else max(2.0, size * 0.35 + (lw - s["thickness"]) * 0.5)
            cr.arc(cx, cy, dot_r, 0, math.tau)
            cr.fill()

        if style in ("cross", "cross-dot", "t-cross"):
            for dx, dy in ((-1, 0), (1, 0), (0, 1)) + (() if style == "t-cross" else ((0, -1),)):
                cr.move_to(cx + dx * gap, cy + dy * gap)
                cr.line_to(cx + dx * (gap + size), cy + dy * (gap + size))
            cr.stroke()

        if style == "x-cross":
            d = 0.70710678
            for sx, sy in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
                cr.move_to(cx + sx * gap * d, cy + sy * gap * d)
                cr.line_to(cx + sx * (gap + size) * d, cy + sy * (gap + size) * d)
            cr.stroke()

        if style == "circle":
            cr.arc(cx, cy, size, 0, math.tau)
            cr.stroke()

    def _queue_draw(self):
        if self._draw_timer:
            return
        self._draw_timer = GLib.timeout_add(33, self._flush_draw)

    def _flush_draw(self) -> bool:
        self._draw_timer = 0
        if self.area:
            self.area.queue_draw()
        return False

    def _schedule_save(self):
        if self._save_timer:
            GLib.source_remove(self._save_timer)
        self._save_timer = GLib.timeout_add(300, self._flush_save)

    def _flush_save(self) -> bool:
        self._save_timer = 0
        save_config(self.config)
        return False

    def _update(self, key: str, value):
        if self._syncing:
            return
        self.settings[key] = value
        self._schedule_save()
        self._queue_draw()

    def _build_controls(self):
        ctrl = Gtk.Window(application=self, title="Crosshair V2")
        ctrl.set_default_size(340, -1)
        ctrl.set_resizable(False)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        for side in ("top", "bottom", "start", "end"):
            getattr(box, f"set_margin_{side}")(12)

        def row(label: str, widget: Gtk.Widget) -> Gtk.Box:
            r = Gtk.Box(spacing=8)
            r.append(Gtk.Label(label=label, width_chars=11, xalign=0))
            widget.set_hexpand(True)
            r.append(widget)
            box.append(r)
            return r

        self.preset_dd = Gtk.DropDown.new_from_strings(list(self.config["presets"].keys()))
        self.preset_dd.connect("notify::selected", self._on_preset_selected)
        p_row = row("Preset", self.preset_dd)
        for label, cb in (("Save As", self._save_preset), ("Del", self._delete_preset)):
            btn = Gtk.Button(label=label)
            btn.connect("clicked", cb)
            p_row.append(btn)

        self.style_dd = Gtk.DropDown.new_from_strings(list(STYLES))
        self.style_dd.connect("notify::selected", self._on_style_selected)
        row("Style", self.style_dd)

        self.color_entry = Gtk.Entry(max_length=7)
        self.color_entry.connect("changed", self._on_color_typed)
        c_row = row("Color", self.color_entry)
        for hex_c in ("#00FF00", "#00FFFF", "#FF2222", "#FFFF00", "#FFFFFF"):
            b = Gtk.Button(label="●")
            b.set_tooltip_text(hex_c)
            b.connect("clicked", lambda _, c=hex_c: self.color_entry.set_text(c))
            c_row.append(b)

        self.scales = {}
        for key, label, lo, hi, step in (
            ("size", "Size", 2, 60, 1),
            ("gap", "Gap", 0, 30, 1),
            ("thickness", "Thickness", 1, 10, 0.5),
            ("alpha", "Opacity", 0.1, 1.0, 0.05),
            ("outline_thickness", "Outline px", 1, 6, 0.5),
        ):
            sc = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, lo, hi, step)
            sc.set_draw_value(True)
            sc.connect("value-changed", lambda w, k=key: self._update(k, round(w.get_value(), 2)))
            row(label, sc)
            self.scales[key] = sc

        self.outline_sw = Gtk.Switch(halign=Gtk.Align.START)
        self.outline_sw.connect("notify::active", lambda w, _: self._update("outline", w.get_active()))
        row("Outline", self.outline_sw)

        off_box = Gtk.Box(spacing=8)
        self.off_x = Gtk.SpinButton.new_with_range(-50, 50, 1)
        self.off_y = Gtk.SpinButton.new_with_range(-50, 50, 1)
        self.off_x.connect("value-changed", lambda w: self._update("offset_x", int(w.get_value())))
        self.off_y.connect("value-changed", lambda w: self._update("offset_y", int(w.get_value())))
        off_box.append(Gtk.Label(label="X"))
        off_box.append(self.off_x)
        off_box.append(Gtk.Label(label="Y"))
        off_box.append(self.off_y)
        row("Offset", off_box)

        act = Gtk.Box(spacing=8, homogeneous=True)
        vis = Gtk.ToggleButton(label="Show Crosshair", active=True)
        vis.connect("toggled", lambda b: self.overlay.set_visible(b.get_active()) if self.overlay else None)
        quit_btn = Gtk.Button(label="Quit")
        quit_btn.connect("clicked", lambda _: self.quit())
        act.append(vis)
        act.append(quit_btn)
        box.append(act)

        self._sync_controls()
        ctrl.set_child(box)
        ctrl.connect("close-request", lambda _: self.quit() or False)
        ctrl.present()

    def _sync_controls(self, rebuild_presets: bool = False):
        self._syncing = True
        names = list(self.config["presets"].keys())
        if rebuild_presets:
            self.preset_dd.set_model(Gtk.StringList.new(names))
        if self.config["current_preset"] in names:
            self.preset_dd.set_selected(names.index(self.config["current_preset"]))
        self.style_dd.set_selected(STYLES.index(self.settings["style"]))
        self.color_entry.set_text(self.settings["color"])
        for k, sc in self.scales.items():
            sc.set_value(self.settings[k])
        self.outline_sw.set_active(self.settings["outline"])
        self.off_x.set_value(self.settings["offset_x"])
        self.off_y.set_value(self.settings["offset_y"])
        self._syncing = False

    def _on_style_selected(self, dd: Gtk.DropDown, _):
        idx = dd.get_selected()
        if 0 <= idx < len(STYLES):
            self._update("style", STYLES[idx])

    def _on_color_typed(self, entry: Gtk.Entry):
        txt = entry.get_text()
        if parse_hex(txt):
            self._update("color", txt.upper())

    def _on_preset_selected(self, dd: Gtk.DropDown, _):
        if self._syncing:
            return
        names = list(self.config["presets"].keys())
        idx = dd.get_selected()
        if 0 <= idx < len(names):
            name = names[idx]
            self.config["current_preset"] = name
            self.settings = self.config["presets"][name]
            self._schedule_save()
            self._sync_controls(rebuild_presets=False)
            self._queue_draw()

    def _save_preset(self, _):
        n = len(self.config["presets"]) + 1
        name = f"Custom {n}"
        while name in self.config["presets"]:
            n += 1
            name = f"Custom {n}"
        self.config["presets"][name] = copy.deepcopy(self.settings)
        self.config["current_preset"] = name
        self.settings = self.config["presets"][name]
        save_config(self.config)
        self._sync_controls(rebuild_presets=True)

    def _delete_preset(self, _):
        if len(self.config["presets"]) <= 1:
            return
        cur = self.config["current_preset"]
        del self.config["presets"][cur]
        new_name = next(iter(self.config["presets"]))
        self.config["current_preset"] = new_name
        self.settings = self.config["presets"][new_name]
        save_config(self.config)
        self._sync_controls(rebuild_presets=True)
        self._queue_draw()


def main():
    p = argparse.ArgumentParser(description="Crosshair V2 for Linux (GTK4 + Cairo)")
    p.add_argument("--no-gui", action="store_true", help="Overlay only, no control window")
    args = p.parse_args()
    app = CrosshairApp(no_gui=args.no_gui)
    for sig in (signal.SIGINT, signal.SIGTERM):
        _signal_add(GLib.PRIORITY_DEFAULT, sig, lambda _: app.quit() or False, None)
    sys.exit(app.run([]))


if __name__ == "__main__":
    main()
