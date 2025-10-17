from __future__ import annotations
import sys
import logging
from typing import Optional
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Gtk, Adw, Gio, Gdk


# configure module logger
logger = logging.getLogger("glorious_oneapp")
if not logger.handlers:
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("[%(asctime)s] %(message)s", "%H:%M:%S"))
    logger.addHandler(handler)
logger.setLevel(logging.INFO)
logger.propagate = False

from .services.rgb_service import RGBService
from .utils import is_port_listening, try_launch_openrgb_server

# palette colors for quick selection
PALETTE_COLORS = (
    "#FF6B6B",
    "#FFB347",
    "#FFD166",
    "#06D6A0",
    "#118AB2",
    "#7B2CBF",
    "#FFFFFF",
    "#0F1419",
)
DEFAULT_OPENRGB_CMD = "~/.local/bin/OpenRGB.AppImage --server --startminimized"


# main application entry point
class OneApp(Adw.Application):
    def __init__(self):
        super().__init__(application_id="dev.oneapp.Glorious", flags=Gio.ApplicationFlags.FLAGS_NONE)
        Adw.init()
        self.win: Optional[Adw.ApplicationWindow] = None
        self.toaster: Optional[Adw.ToastOverlay] = None
        self.stack: Optional[Adw.ViewStack] = None
        self.switcher_bar: Optional[Adw.ViewSwitcherBar] = None

        self.rgb = RGBService()
        # keep the lower level services close so we can nudge hardware quickly
        self.rgb.set_logger(self._log)
        self.openrgb_cmd = DEFAULT_OPENRGB_CMD

        # state
        self.rgb_status_row: Optional[Adw.ActionRow] = None

        # lighting widgets
        self.color_btn: Optional[Gtk.ColorButton] = None
        self.hex_entry: Optional[Gtk.Entry] = None
        self.breathe_speed_scale: Optional[Gtk.Scale] = None
        self.breathe_bright_scale: Optional[Gtk.Scale] = None
        self.rainbow_speed_scale: Optional[Gtk.Scale] = None
        self.rainbow_bright_scale: Optional[Gtk.Scale] = None
        self.mode_combo: Optional[Gtk.DropDown] = None
        self.mode_model: Optional[Gtk.StringList] = None
        self._mode_combo_handler: Optional[int] = None
        self.mode_apply_btn: Optional[Gtk.Button] = None
        self.speed_scale: Optional[Gtk.Scale] = None
        self.speed_apply_btn: Optional[Gtk.Button] = None
        self.secondary_color_btn: Optional[Gtk.ColorButton] = None
        self.secondary_hex_entry: Optional[Gtk.Entry] = None
        self.secondary_row: Optional[Adw.ActionRow] = None
        self.mode_details: list[dict] = []
        self.selected_mode_name: Optional[str] = None
        self.palette_box: Optional[Gtk.Box] = None
        self.speed_row: Optional[Adw.ActionRow] = None
        self.parameters_dirty: bool = False
        self._updating_parameters: bool = False
        self._applying_mode: bool = False
        self._refreshing_modes: bool = False
        self.backend_status_row: Optional[Adw.ActionRow] = None
        self._init_style()

    def _init_style(self):
        # create lightweight css styling
        display = Gdk.Display.get_default()
        if not display:
            return
        css = b"""
        .oneapp-section {
            border-radius: 12px;
            padding: 16px;
            border: 1px solid alpha(@theme_fg_color, 0.08);
            background-color: alpha(@theme_bg_color, 0.6);
        }
        .oneapp-inline > * {
            margin-right: 8px;
        }
        .oneapp-inline > *:last-child {
            margin-right: 0;
        }
        .oneapp-color-chip {
            min-width: 28px;
            min-height: 28px;
            border-radius: 6px;
            border: 1px solid alpha(@theme_fg_color, 0.1);
        }
        """
        provider = Gtk.CssProvider()
        try:
            provider.load_from_data(css)
            Gtk.StyleContext.add_provider_for_display(display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        except Exception:
            pass

    # helper utilities
    def _toast(self, text: str):
        self._log(text)
        if self.toaster:
            self.toaster.add_toast(Adw.Toast.new(text))

    def _wrap_scroll(self, widget: Gtk.Widget) -> Gtk.ScrolledWindow:
        sc = Gtk.ScrolledWindow()
        sc.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sc.set_margin_top(12)
        sc.set_margin_bottom(12)
        sc.set_margin_start(12)
        sc.set_margin_end(12)
        sc.set_child(widget)
        return sc

    def _log(self, message: str):
        logger.info(message)


    def _rgba_to_hex(self, rgba: Gdk.RGBA) -> str:
        r = int(round(rgba.red * 255))
        g = int(round(rgba.green * 255))
        b = int(round(rgba.blue * 255))
        return f"#{r:02X}{g:02X}{b:02X}"

    def _hex_to_rgba(self, value: str) -> Gdk.RGBA | None:
        text = value.strip().lstrip("#")
        if len(text) != 6:
            return None
        try:
            r = int(text[0:2], 16) / 255.0
            g = int(text[2:4], 16) / 255.0
            b = int(text[4:6], 16) / 255.0
        except ValueError:
            return None
        rgba = Gdk.RGBA()
        rgba.red, rgba.green, rgba.blue, rgba.alpha = r, g, b, 1.0
        return rgba

    def _set_button_color(self, button: Gtk.ColorButton | None, hex_color: str):
        if not button:
            return
        rgba = self._hex_to_rgba(hex_color)
        if not rgba:
            return
        button.set_rgba(rgba)

    def _hex_to_rgb(self, value: str) -> tuple[int, int, int] | None:
        rgba = self._hex_to_rgba(value)
        if not rgba:
            return None
        return (
            int(round(rgba.red * 255)),
            int(round(rgba.green * 255)),
            int(round(rgba.blue * 255)),
        )

    def _current_mode_info(self) -> dict | None:
        if not (self.mode_details and self.mode_combo):
            return None
        idx = int(self.mode_combo.get_selected() or 0)
        if idx == 0:
            return None
        real_index = idx - 1
        if 0 <= real_index < len(self.mode_details):
            return self.mode_details[real_index]
        return None

    def _is_static_mode(self, info: dict | None) -> bool:
        if not info:
            return False
        name = (info.get("name") or "").lower()
        for keyword in ("static", "solid", "direct"):
            if keyword in name:
                return True
        return False

    def _ensure_rgb_connection(self) -> tuple[bool, bool]:
        # make sure the rgb backend and mouse are ready
        connected = bool(getattr(self.rgb, "client", None))
        if not connected:
            connected = self.rgb.connect()
        mouse_found = self.rgb.find_mouse() if connected else False
        return connected, mouse_found

    def _refresh_backend_rows(self):
        # update backend status widgets
        self._ensure_rgb_connection()
        # surface whatever we learn so the user sees failures fast
        if self.rgb_status_row:
            self.rgb_status_row.set_subtitle(self.rgb.describe_backend())
        if self.backend_status_row:
            self.backend_status_row.set_subtitle(self.rgb.describe_backend())
        self._refresh_lighting_state()

    # rgb lighting studio
    def _page_lighting(self) -> Gtk.Widget:
        page = Adw.PreferencesPage(title="Lighting")
        page.add_css_class("oneapp-section")

        status_group = Adw.PreferencesGroup(title="Connection")
        status_group.set_description("OpenRGB must be running so the lighting controls work.")
        page.add(status_group)
        self.rgb_status_row = Adw.ActionRow(title="RGB backend", subtitle="Checking OpenRGB…")
        status_group.add(self.rgb_status_row)

        # OpenRGB backend (auto-start if needed)
        if not is_port_listening("127.0.0.1", 6742):
            ok, msg = try_launch_openrgb_server(self.openrgb_cmd)
            self._toast(msg if msg else ("OpenRGB server started" if ok else "OpenRGB not started"))

        mode_group = Adw.PreferencesGroup(title="Mode selection")
        mode_group.set_description("Choose and activate an effect exposed by OpenRGB.")
        page.add(mode_group)
        mode_row = Adw.ActionRow(title="Effect mode")
        mode_group.add(mode_row)

        self.mode_model = Gtk.StringList()
        self.mode_combo = Gtk.DropDown.new_from_strings([])
        self.mode_combo.set_hexpand(True)
        self.mode_combo.set_sensitive(False)
        self._mode_combo_handler = self.mode_combo.connect("notify::selected", lambda *_: self._on_mode_selected())

        self.mode_apply_btn = Gtk.Button(label="Apply mode")
        self.mode_apply_btn.add_css_class("suggested-action")
        self.mode_apply_btn.set_sensitive(False)
        self.mode_apply_btn.connect("clicked", lambda *_: self._apply_mode_parameters(activate_mode=True))

        refresh_btn = Gtk.Button()
        refresh_btn.set_icon_name("view-refresh-symbolic")
        refresh_btn.set_tooltip_text("Rescan modes from the device")
        refresh_btn.add_css_class("flat")
        refresh_btn.connect("clicked", lambda *_: self._refresh_backend_rows())

        mode_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        mode_box.add_css_class("oneapp-inline")
        mode_box.append(self.mode_combo)
        mode_box.append(self.mode_apply_btn)
        mode_box.append(refresh_btn)
        mode_row.add_suffix(mode_box)
        mode_row.set_activatable_widget(self.mode_combo)

        tuning_group = Adw.PreferencesGroup(title="Effect tuning")
        tuning_group.set_description("Adjust speed for modes that support it.")
        page.add(tuning_group)

        self.speed_row = Adw.ActionRow(title="Effect speed", subtitle="Not available")
        self.speed_scale = Gtk.Scale(orientation=Gtk.Orientation.HORIZONTAL)
        self.speed_scale.set_range(0, 255)
        self.speed_scale.set_increments(1, 16)
        self.speed_scale.set_digits(0)
        self.speed_scale.set_hexpand(True)
        self.speed_scale.set_sensitive(False)
        self.speed_scale.connect("value-changed", self._on_speed_value)
        self.speed_apply_btn = Gtk.Button(label="Apply")
        self.speed_apply_btn.add_css_class("flat")
        self.speed_apply_btn.set_sensitive(False)
        self.speed_apply_btn.connect("clicked", lambda *_: self._apply_mode_parameters(activate_mode=False))
        speed_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        speed_box.add_css_class("oneapp-inline")
        speed_box.append(self.speed_scale)
        speed_box.append(self.speed_apply_btn)
        self.speed_row.add_suffix(speed_box)
        tuning_group.add(self.speed_row)

        color_group = Adw.PreferencesGroup(title="Color controls")
        color_group.set_description("Pick colors that fit the selected mode. Changes apply right away.")
        page.add(color_group)

        primary_row = Adw.ActionRow(title="Main color")
        color_group.add(primary_row)

        self.color_btn = Gtk.ColorButton()
        self.color_btn.set_use_alpha(False)
        self.color_btn.connect("color-set", lambda *_: self._sync_primary_entry_from_button(apply=True))
        self.hex_entry = Gtk.Entry()
        self.hex_entry.set_placeholder_text("#RRGGBB")
        self.hex_entry.set_width_chars(8)
        self.hex_entry.connect("changed", lambda *_: self._sync_primary_button_from_entry(apply=True))
        pbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        pbox.add_css_class("oneapp-inline")
        pbox.append(self.color_btn)
        pbox.append(self.hex_entry)
        primary_row.add_suffix(pbox)

        secondary_row = Adw.ActionRow(title="Accent color")
        self.secondary_row = secondary_row
        color_group.add(secondary_row)

        self.secondary_color_btn = Gtk.ColorButton()
        self.secondary_color_btn.set_use_alpha(False)
        self.secondary_color_btn.set_sensitive(False)
        self.secondary_color_btn.connect("color-set", lambda *_: self._sync_secondary_entry_from_button(apply=True))
        self.secondary_hex_entry = Gtk.Entry()
        self.secondary_hex_entry.set_placeholder_text("#RRGGBB")
        self.secondary_hex_entry.set_width_chars(8)
        self.secondary_hex_entry.set_sensitive(False)
        self.secondary_hex_entry.connect("changed", lambda *_: self._sync_secondary_button_from_entry(apply=True))
        sbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        sbox.add_css_class("oneapp-inline")
        sbox.append(self.secondary_color_btn)
        sbox.append(self.secondary_hex_entry)
        secondary_row.add_suffix(sbox)

        palette_group = Adw.PreferencesGroup(title="Palette")
        palette_group.set_description("Tap a swatch to try a ready-made color.")
        page.add(palette_group)
        palette_row = Adw.ActionRow(title="Quick palette")
        palette_group.add(palette_row)
        self.palette_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.palette_box.add_css_class("oneapp-inline")
        palette_row.add_suffix(self.palette_box)
        self._populate_palette()

        self._refresh_backend_rows()
        return page

    def _refresh_lighting_state(self):
        # rebuild the mode list and keep the current selection when possible
        if not self.mode_combo:
            return
        if self._refreshing_modes:
            return
        rgb_connected, _has_mouse = self._ensure_rgb_connection()
        if not rgb_connected:
            if self.mode_model:
                self.mode_model = Gtk.StringList()
                self.mode_combo.set_model(self.mode_model)
            self.mode_combo.set_sensitive(False)
            if self.mode_apply_btn:
                self.mode_apply_btn.set_sensitive(False)
                self.mode_apply_btn.set_label('Select a mode')
            self.mode_details = []
            self.selected_mode_name = None
            self.parameters_dirty = False
            self._update_mode_controls()
            return
        self._refreshing_modes = True
        try:
            self.mode_details = self.rgb.get_modes()
            # rebuild the dropdown every time because devices tend to change capabilities
            model = Gtk.StringList()
            model.append('None')
            active_index = 0
            for idx, info in enumerate(self.mode_details, start=1):
                model.append(info['name'])
                if info.get('active'):
                    active_index = idx
            self.mode_model = model
            self.mode_combo.set_model(model)
            target_index = 0
            if self.mode_details:
                target_index = active_index
                if self.selected_mode_name:
                    for idx, info in enumerate(self.mode_details, start=1):
                        if info['name'] == self.selected_mode_name:
                            target_index = idx
                            break
                self.selected_mode_name = self.mode_details[target_index-1]['name'] if target_index > 0 else None
            else:
                self.selected_mode_name = None
                target_index = 0
            if self._mode_combo_handler is not None:
                self.mode_combo.handler_block(self._mode_combo_handler)
            self.mode_combo.set_selected(target_index)
            if self._mode_combo_handler is not None:
                self.mode_combo.handler_unblock(self._mode_combo_handler)
            self.mode_combo.set_sensitive(bool(self.mode_details))
            self.parameters_dirty = False
            if self.mode_apply_btn:
                enabled = bool(self.mode_details and target_index > 0)
                self.mode_apply_btn.set_sensitive(enabled)
                self.mode_apply_btn.set_label('Apply mode' if enabled else 'Select a mode')
        finally:
            self._refreshing_modes = False
        self._update_mode_controls()
    def _on_mode_selected(self):
        # respond to user picking a different mode
        if self._refreshing_modes or self._applying_mode:
            return
        idx = int(self.mode_combo.get_selected() or 0)
        if idx == 0:
            self.selected_mode_name = None
            self.parameters_dirty = False
            if self.mode_apply_btn:
                self.mode_apply_btn.set_sensitive(False)
                self.mode_apply_btn.set_label('Select a mode')
            self._update_mode_controls()
            return
        real_index = idx - 1
        if real_index < 0 or real_index >= len(self.mode_details):
            return
        info = self.mode_details[real_index]
        self.selected_mode_name = info['name']
        self.parameters_dirty = False
        if self.mode_apply_btn:
            self.mode_apply_btn.set_sensitive(True)
            self.mode_apply_btn.set_label('Apply mode')
        self._update_mode_controls()
        # auto-apply so the device stays in sync with what the user clicked
        self._apply_mode_parameters(activate_mode=True)

    def _update_mode_controls(self):
        info = self._current_mode_info()
        self._updating_parameters = True
        try:
            if not info:
                if self.speed_scale and self.speed_row:
                    self.speed_scale.set_sensitive(False)
                    self.speed_row.set_subtitle("Not available")
                if self.speed_apply_btn:
                    self.speed_apply_btn.set_sensitive(False)
                if self.hex_entry:
                    self.hex_entry.set_text("")
                    self.hex_entry.set_sensitive(False)
                if self.color_btn:
                    self.color_btn.set_sensitive(False)
                    self._set_button_color(self.color_btn, "#8A8A8A")
                if self.secondary_hex_entry:
                    self.secondary_hex_entry.set_text("")
                    self.secondary_hex_entry.set_sensitive(False)
                if self.secondary_color_btn:
                    self.secondary_color_btn.set_sensitive(False)
                if self.secondary_row:
                    self.secondary_row.set_visible(False)
                return

            speed_meta = info.get("speed")
            if self.speed_scale and self.speed_row:
                if speed_meta:
                    min_v = speed_meta.get("min", 0)
                    max_v = speed_meta.get("max", 255)
                    cur_v = speed_meta.get("value", min_v)
                    self.speed_scale.set_range(min_v, max_v)
                    self.speed_scale.set_value(cur_v)
                    self.speed_scale.set_sensitive(True)
                    self.speed_row.set_subtitle(str(int(cur_v)))
                    if self.speed_apply_btn:
                        self.speed_apply_btn.set_sensitive(False)
                else:
                    self.speed_scale.set_sensitive(False)
                    self.speed_row.set_subtitle("Not available")
                    if self.speed_apply_btn:
                        self.speed_apply_btn.set_sensitive(False)

            colors = info.get("colors") or []
            static_mode = self._is_static_mode(info)
            if static_mode and not colors:
                # fall back to current entry or default for static modes
                fallback_hex = "#FFFFFF"
                if self.hex_entry:
                    current_text = (self.hex_entry.get_text() or "").strip().upper()
                    if current_text:
                        fallback_hex = current_text if current_text.startswith("#") else f"#{current_text}"
                colors = [fallback_hex]
                info["colors"] = colors
                info["color_count"] = len(colors)
            can_color = static_mode or info.get("color_count", 0) > 0
            if self.color_btn:
                self.color_btn.set_sensitive(can_color)
            if self.hex_entry:
                self.hex_entry.set_sensitive(can_color)

            if colors and can_color:
                primary = colors[0]
                if self.hex_entry:
                    self.hex_entry.set_text(primary.upper())
                self._set_button_color(self.color_btn, primary)
            else:
                if self.hex_entry:
                    self.hex_entry.set_text("")
                self._set_button_color(self.color_btn, "#8A8A8A")

            color_count = info.get("color_count", 0)
            has_second = can_color and color_count > 1 and len(colors) > 1
            if self.secondary_hex_entry:
                self.secondary_hex_entry.set_sensitive(has_second)
                self.secondary_hex_entry.set_text(colors[1].upper() if has_second else "")
            if self.secondary_color_btn:
                self.secondary_color_btn.set_sensitive(has_second)
                if has_second:
                    self._set_button_color(self.secondary_color_btn, colors[1])
            if self.secondary_row:
                self.secondary_row.set_visible(has_second)

            if self._is_static_mode(info) and self.speed_scale and self.speed_row:
                # static modes ignore speed sliders, so keep the control muted
                self.speed_scale.set_sensitive(False)
                self.speed_row.set_subtitle("Not available")
                if self.speed_apply_btn:
                    self.speed_apply_btn.set_sensitive(False)

            self.parameters_dirty = False
        finally:
            self._updating_parameters = False

    def _on_parameter_changed(self):
        if self._updating_parameters:
            return
        self.parameters_dirty = True
        if self.mode_apply_btn:
            self.mode_apply_btn.set_label("Apply changes")
            self.mode_apply_btn.set_sensitive(bool(self.selected_mode_name))

    def _on_speed_value(self, scale: Gtk.Scale):
        if self._updating_parameters:
            return
        if self.speed_row:
            self.speed_row.set_subtitle(str(int(scale.get_value())))
        if self.speed_apply_btn:
            self.speed_apply_btn.set_sensitive(True)
        self._on_parameter_changed()
    def _apply_static_default(self):
        # quick static preset used by the warm button
        self.rgb.set_mode("direct") or self.rgb.set_mode("static") or self.rgb.set_mode("solid")
        ok = self.rgb.set_static(255, 64, 32, force_direct=False)
        self._toast("Static applied" if ok else "Failed to set color")

    def _apply_static_from_controls(self):
        if not (self.color_btn and self.hex_entry):
            self._toast("Color controls unavailable"); return
        self._apply_primary_color()

    def _apply_breathe(self, *, speed: int | None = None, brightness: int | None = None):
        # helper for breathe preset
        ok = self.rgb.set_mode("breathe", speed=speed, brightness=brightness) or self.rgb.set_mode("breath", speed=speed, brightness=brightness)
        self._toast("Breathe set" if ok else "Breathe mode not supported")

    def _apply_rainbow(self, *, speed: int | None = None, brightness: int | None = None):
        # helper for rainbow preset
        ok = self.rgb.set_mode("rainbow", speed=speed, brightness=brightness) or self.rgb.set_mode("spectrum", speed=speed, brightness=brightness)
        self._toast("Rainbow set" if ok else "Rainbow mode not supported")

    # settings page
    def _sync_primary_entry_from_button(self, *, apply: bool = False):
        if self._updating_parameters or not (self.color_btn and self.hex_entry):
            return
        hex_color = self._rgba_to_hex(self.color_btn.get_rgba())
        self.hex_entry.set_text(hex_color)
        self._on_parameter_changed()
        if apply:
            self._apply_primary_color()

    def _sync_primary_button_from_entry(self, *, apply: bool = False):
        if self._updating_parameters or not (self.color_btn and self.hex_entry):
            return
        text = self.hex_entry.get_text().strip().upper()
        if not text:
            return
        if not text.startswith('#'):
            text = f'#{text}'
        rgba = self._hex_to_rgba(text)
        if not rgba:
            return
        self._updating_parameters = True
        try:
            self._set_button_color(self.color_btn, text)
            if self.hex_entry.get_text() != text:
                self.hex_entry.set_text(text)
        finally:
            self._updating_parameters = False
        self._on_parameter_changed()
        if apply:
            self._apply_primary_color()

    def _sync_secondary_entry_from_button(self, *, apply: bool = False):
        if self._updating_parameters or not (self.secondary_color_btn and self.secondary_hex_entry):
            return
        hex_color = self._rgba_to_hex(self.secondary_color_btn.get_rgba())
        self.secondary_hex_entry.set_text(hex_color)
        self._on_parameter_changed()
        if apply:
            self._apply_primary_color()

    def _sync_secondary_button_from_entry(self, *, apply: bool = False):
        if self._updating_parameters or not (self.secondary_color_btn and self.secondary_hex_entry):
            return
        text = self.secondary_hex_entry.get_text().strip().upper()
        if not text:
            return
        if not text.startswith('#'):
            text = f'#{text}'
        rgba = self._hex_to_rgba(text)
        if not rgba:
            return
        self._updating_parameters = True
        try:
            self._set_button_color(self.secondary_color_btn, text)
            if self.secondary_hex_entry.get_text() != text:
                self.secondary_hex_entry.set_text(text)
        finally:
            self._updating_parameters = False
        self._on_parameter_changed()
        if apply:
            self._apply_primary_color()

    def _apply_mode_parameters(self, *, activate_mode: bool = False):
        if self._applying_mode or self._refreshing_modes:
            return
        info = self._current_mode_info()
        if not info:
            self._toast("Select a mode first"); return
        if not self.rgb.device:
            self._toast("RGB device not connected"); return
        self.selected_mode_name = info["name"]
        self._applying_mode = True
        static_mode = self._is_static_mode(info)
        speed = None
        if info.get("speed") and self.speed_scale and self.speed_scale.get_sensitive():
            speed = int(self.speed_scale.get_value())
        primary_rgb: tuple[int, int, int] | None = None
        primary_hex = None
        if self.hex_entry:
            text = (self.hex_entry.get_text() or "").strip().upper()
            if text:
                if not text.startswith("#"):
                    text = f"#{text}"
                primary_rgb = self._hex_to_rgb(text)
                if primary_rgb:
                    primary_hex = text
        if primary_rgb is None:
            existing_colors = info.get("colors") or []
            if existing_colors:
                first_color = existing_colors[0]
                if isinstance(first_color, str):
                    primary_rgb = self._hex_to_rgb(first_color)
                    if primary_rgb:
                        primary_hex = first_color.upper()
        if primary_rgb is None and static_mode:
            primary_hex = "#FFFFFF"
            primary_rgb = self._hex_to_rgb(primary_hex)
            if self.hex_entry and primary_hex:
                self._updating_parameters = True
                try:
                    self.hex_entry.set_text(primary_hex)
                finally:
                    self._updating_parameters = False
            if self.color_btn and primary_hex:
                prev_flag = self._updating_parameters
                self._updating_parameters = True
                try:
                    self._set_button_color(self.color_btn, primary_hex)
                finally:
                    self._updating_parameters = prev_flag
        if self.hex_entry and primary_hex:
            normalized_hex = primary_hex.upper()
            current_text = (self.hex_entry.get_text() or "").strip().upper()
            if current_text != normalized_hex:
                self._updating_parameters = True
                try:
                    self.hex_entry.set_text(normalized_hex)
                finally:
                    self._updating_parameters = False
            if self.color_btn:
                prev_flag = self._updating_parameters
                self._updating_parameters = True
                try:
                    self._set_button_color(self.color_btn, normalized_hex)
                finally:
                    self._updating_parameters = prev_flag
        colors: list[tuple[int, int, int]] | None = None
        if (info.get("color_count", 0) > 0 or static_mode) and primary_rgb:
            colors = [primary_rgb]
            if info.get("color_count", 0) > 1:
                secondary_rgb: tuple[int, int, int] | None = None
                if self.secondary_hex_entry:
                    s_text = (self.secondary_hex_entry.get_text() or "").strip().upper()
                    if s_text:
                        if not s_text.startswith("#"):
                            s_text = f"#{s_text}"
                        secondary_rgb = self._hex_to_rgb(s_text)
                if not secondary_rgb:
                    existing_colors = info.get("colors") or []
                    if len(existing_colors) > 1 and isinstance(existing_colors[1], str):
                        secondary_rgb = self._hex_to_rgb(existing_colors[1])
                if secondary_rgb:
                    colors.append(secondary_rgb)
        applied_color = colors[0] if colors else None
        ok = False
        try:
            fallback_static_used = False
            if static_mode:
                if not applied_color:
                    self._toast("Enter a valid primary color")
                else:
                    # static modes switch straight to direct color to avoid mode churn
                    ok = self.rgb.set_static(
                        *applied_color,
                        force_direct=activate_mode or not info.get("active"),
                    )
                    if ok:
                        info["active"] = True
                        self.parameters_dirty = False
                        self._apply_mode_state(info, speed=None, colors=[applied_color])
                    else:
                        self._toast("Failed to set static color")
            else:
                ok = self.rgb.set_mode_full(
                    info["name"],
                    speed=speed,
                    brightness=None,
                    direction=None,
                    colors=colors,
                    activate=activate_mode or not info.get("active"),
                )
                if not ok and self._is_static_mode(info) and applied_color:
                    ok = self.rgb.set_static(*applied_color, force_direct=True)
                    fallback_static_used = ok
                if not ok:
                    ok = self.rgb.set_mode(info["name"])
                if ok and applied_color:
                    if self._is_static_mode(info):
                        if not fallback_static_used:
                            if not self.rgb.set_static(*applied_color, force_direct=False):
                                self.rgb.set_all_leds(*applied_color)
                    else:
                        self.rgb.set_all_leds(*applied_color)
                if ok:
                    self.parameters_dirty = False
                    self._apply_mode_state(info, speed=speed, colors=colors or ([applied_color] if applied_color else None))
                else:
                    # keep the user in the loop when openrgb refuses the change
                    self._toast("Failed to update mode")
        finally:
            self._applying_mode = False
        if self.mode_apply_btn:
            label = "Apply mode" if not self.parameters_dirty else "Apply changes"
            self.mode_apply_btn.set_label(label)
            self.mode_apply_btn.set_sensitive(True if self.selected_mode_name else False)

    def _apply_mode_state(self, info: dict, *, speed: int | None, colors: list | None):
        if speed is not None and info.get("speed") and "value" in info["speed"]:
            info["speed"]["value"] = speed
        if colors:
            # normalize colors so next ui refresh mirrors what the device has
            hex_colors = []
            for c in colors:
                if isinstance(c, tuple):
                    r, g, b = c
                    hex_colors.append(f"#{int(r):02X}{int(g):02X}{int(b):02X}")
                else:
                    hex_colors.append(str(c).upper())
            info["colors"] = hex_colors
            info["color_count"] = len(hex_colors)
            if self.hex_entry:
                self.hex_entry.set_text(hex_colors[0])
        self._update_mode_controls()
        if self.mode_apply_btn:
            self.mode_apply_btn.set_label("Apply mode")
            self.mode_apply_btn.set_sensitive(bool(self.selected_mode_name))

    def _apply_primary_color(self):
        if self._applying_mode:
            return
        info = self._current_mode_info()
        if not info:
            self._toast("Select a mode first"); return
        if not self.rgb.device:
            self._toast("RGB device not connected"); return
        if not self.hex_entry:
            self._toast("Color controls unavailable"); return
        if not self._hex_to_rgb(self.hex_entry.get_text()):
            self._toast("Enter a valid primary color"); return
        # reuse the generic mode updater so every mode path stays consistent
        self._apply_mode_parameters(activate_mode=False)

    def _apply_palette_color(self, hex_color: str):
        if not self.hex_entry:
            return
        self._updating_parameters = True
        try:
            self.hex_entry.set_text(hex_color.upper())
            self._set_button_color(self.color_btn, hex_color)
        finally:
            self._updating_parameters = False
        # hitting a palette swatch should feel instant, so push it right away
        self._apply_primary_color()

    def _populate_palette(self):
        if not self.palette_box:
            return
        child = self.palette_box.get_first_child()
        while child:
            next_child = child.get_next_sibling()
            self.palette_box.remove(child)
            child = next_child
        # rebuild the palette so future updates can swap colors easily
        for color in PALETTE_COLORS:
            btn = Gtk.Button()
            btn.set_tooltip_text(color.upper())
            btn.add_css_class("oneapp-color-chip")
            area = Gtk.DrawingArea()
            area.set_content_width(28)
            area.set_content_height(28)

            def draw(area: Gtk.DrawingArea, cr, width, height, hex_color=color):
                rgb = self._hex_to_rgb(hex_color)
                if not rgb:
                    return
                r, g, b = [c / 255.0 for c in rgb]
                cr.set_source_rgb(r, g, b)
                cr.rectangle(0, 0, width, height)
                cr.fill()
                cr.set_source_rgba(0, 0, 0, 0.1)
                cr.rectangle(0.5, 0.5, width - 1, height - 1)
                cr.stroke()

            area.set_draw_func(lambda area, cr, width, height, hex_color=color: draw(area, cr, width, height, hex_color))
            btn.set_child(area)
            btn.connect("clicked", lambda _b, hx=color: self._apply_palette_color(hx))
            self.palette_box.append(btn)

    # ---------- Lighting helpers ----------
    def _apply_static_default(self):
        # quick static preset used by the warm button
        self.rgb.set_mode("direct") or self.rgb.set_mode("static") or self.rgb.set_mode("solid")
        ok = self.rgb.set_static(255, 64, 32, force_direct=False)
        self._toast("Static applied" if ok else "Failed to set color")

    def _apply_static_from_controls(self):
        if not (self.color_btn and self.hex_entry):
            self._toast("Color controls unavailable"); return
        self._apply_primary_color()

    def _apply_breathe(self, *, speed: int | None = None, brightness: int | None = None):
        # helper for breathe preset
        ok = self.rgb.set_mode("breathe", speed=speed, brightness=brightness) or self.rgb.set_mode("breath", speed=speed, brightness=brightness)
        self._toast("Breathe set" if ok else "Breathe mode not supported")

    def _apply_rainbow(self, *, speed: int | None = None, brightness: int | None = None):
        # helper for rainbow preset
        ok = self.rgb.set_mode("rainbow", speed=speed, brightness=brightness) or self.rgb.set_mode("spectrum", speed=speed, brightness=brightness)
        self._toast("Rainbow set" if ok else "Rainbow mode not supported")

    def _page_settings(self) -> Gtk.Widget:
        # build the settings page
        page = Adw.PreferencesPage(title="Settings")
        page.add_css_class("oneapp-section")
        group = Adw.PreferencesGroup(title="RGB Backend")
        group.set_description("Control how OpenRGB starts so the lighting tab can connect automatically.")
        page.add(group)

        self.backend_status_row = Adw.ActionRow(title="Backend status", subtitle=self.rgb.describe_backend())
        group.add(self.backend_status_row)

        row = Adw.ActionRow(title="OpenRGB command", subtitle=self.openrgb_cmd)
        entry = Gtk.Entry(text=self.openrgb_cmd)
        entry.set_hexpand(True)
        entry.set_placeholder_text(DEFAULT_OPENRGB_CMD)
        save = Gtk.Button(label="Save")
        save.add_css_class("suggested-action")

        def on_save(_b):
            self.openrgb_cmd = (entry.get_text() or DEFAULT_OPENRGB_CMD).strip()
            row.set_subtitle(self.openrgb_cmd)
            self._toast("Updated OpenRGB launch command")

        save.connect("clicked", on_save)
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        box.add_css_class("oneapp-inline")
        box.append(entry)
        box.append(save)
        row.add_suffix(box)
        group.add(row)
        return page

    # ---------- lifecycle ----------
    def do_activate(self):
        # initialize and present the main window
        if not self.win:
            self.win = Adw.ApplicationWindow(application=self, title="Glorious OneApp", default_width=900, default_height=640)
            toolbar = Adw.ToolbarView()
            header = Adw.HeaderBar()
            toolbar.add_top_bar(header)

            self.stack = Adw.ViewStack()
            self.stack.set_hexpand(True); self.stack.set_vexpand(True)
            self.stack.add_titled(self._wrap_scroll(self._page_lighting()),  "lighting",  "Lighting")
            self.stack.add_titled(self._wrap_scroll(self._page_settings()),  "settings",  "Settings")

            switcher = Adw.ViewSwitcherTitle()
            switcher.set_stack(self.stack)
            header.set_title_widget(switcher)

            self.toaster = Adw.ToastOverlay()
            self.toaster.set_child(self.stack)
            toolbar.set_content(self.toaster)
            self.switcher_bar = Adw.ViewSwitcherBar()
            self.switcher_bar.set_stack(self.stack)
            toolbar.add_bottom_bar(self.switcher_bar)
            self.win.set_content(toolbar)

        self.win.present()


# start application
def main():
    # spin up the adw app the same way gnome apps do
    app = OneApp()
    sys.exit(app.run(sys.argv))
