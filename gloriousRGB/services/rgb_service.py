from __future__ import annotations
from typing import Optional, List, Dict, Any, Tuple, Callable
from openrgb import OpenRGBClient
from openrgb.utils import RGBColor


def _clamp(value: int, min_v: int, max_v: int) -> int:
    return max(min_v, min(max_v, value))


class RGBService:
    def __init__(self, host: str = "127.0.0.1", port: int = 6742) -> None:
        self.host = host
        self.port = port
        self.client: Optional[OpenRGBClient] = None
        self.device = None
        self._logger: Optional[Callable[[str], None]] = None

    def connect(self) -> bool:
        try:
            # attempt a quick handshake with the sdk so later calls are snappy
            self.client = OpenRGBClient(self.host, self.port, name="GloriousOneApp", protocol_version=0)
            self._log("Connected to OpenRGB.")
            return True
        except Exception:
            self.client = None
            self._log("Failed to connect to OpenRGB.")
            return False

    def find_mouse(self) -> bool:
        if not self.client:
            return False
        try:
            for dev in self.client.devices:
                dtype = getattr(dev, "type", None)
                dname = (getattr(dev, "name", "") or "").lower()
                # look for anything that smells like the glorious mouse
                if (dtype and "mouse" in str(dtype).lower()) or any(k in dname for k in ("glorious", "sinowealth", "model o")):
                    self.device = dev
                    self._log(f"Bound OpenRGB device '{getattr(dev, 'name', 'device')}'.")
                    return True
            return False
        except Exception:
            return False

    # helper utilities
    def _set_mode_object(self, name_sub: str) -> bool:
        """Pick a mode by name (contains) and set it active."""
        if not self.device:
            return False
        try:
            tgt = None
            for m in getattr(self.device, "modes", []):
                if name_sub.lower() in m.name.lower():
                    tgt = m
                    break
            if not tgt:
                return False
            self.device.set_mode(tgt)
            return True
        except Exception:
            return False

    def set_logger(self, callback: Callable[[str], None]) -> None:
        self._logger = callback

    def _log(self, message: str) -> None:
        if self._logger:
            self._logger(f"[RGB] {message}")
        # keep quiet when no logger was provided

    def describe_backend(self) -> str:
        if self.client and self.device:
            return f"OpenRGB: {getattr(self.device, 'name', 'device')}"
        if self.client:
            return "OpenRGB connected (select a device)"
        return "OpenRGB server not reachable"

    def set_mode_full(
        self,
        mode_name: str,
        *,
        speed: int | None = None,
        brightness: int | None = None,
        direction: Any | None = None,
        colors: List[Tuple[int, int, int]] | None = None,
        activate: bool = False,
    ) -> bool:
        if not self.device:
            return False
        try:
            target = None
            for mode in getattr(self.device, "modes", []) or []:
                if getattr(mode, "name", "") == mode_name:
                    target = mode
                    break
            if not target:
                self._log(f"Mode '{mode_name}' not found.")
                return False

            if speed is not None and hasattr(target, "speed"):
                s_min = int(getattr(target, "speed_min", 0) or 0)
                s_max = int(getattr(target, "speed_max", 255) or 255)
                target.speed = max(s_min, min(s_max, int(speed)))

            if brightness is not None and hasattr(target, "brightness"):
                b_min = int(getattr(target, "brightness_min", 0) or 0)
                b_max = int(getattr(target, "brightness_max", 255) or 255)
                target.brightness = max(b_min, min(b_max, int(brightness)))

            if direction is not None and hasattr(target, "direction"):
                try:
                    target.direction = direction
                except Exception:
                    pass

            if colors is not None and hasattr(target, "colors"):
                try:
                    current_colors = list(getattr(target, "colors", []) or [])
                    if (not current_colors) and colors:
                        current_colors = [RGBColor(0, 0, 0) for _ in range(len(colors))]
                    # reuse the existing color array so we stay aligned with led count
                    for idx, rgb in enumerate(colors):
                        r, g, b = [max(0, min(255, int(v))) for v in rgb]
                        if idx < len(current_colors):
                            current_colors[idx] = RGBColor(r, g, b)
                        else:
                            current_colors.append(RGBColor(r, g, b))
                    if colors is not None and len(colors) > 0:
                        target.colors = current_colors

                except Exception:
                    pass

            if activate or bool(getattr(target, "active", False)):
                # Commit the mode if we explicitly activate it or it's already active (param update)
                self.device.set_mode(target)
            else:
                # Do not switch modes when only applying params to a different mode
                pass
            if activate:
                try:
                    self.device.set_mode(target)
                except Exception:
                    pass
            self._log(f"Applied mode '{mode_name}'.")
            return True
        except Exception:
            self._log(f"Failed to apply mode '{mode_name}'.")
            return False

    def set_mode(self, name_sub: str, *, speed: int | None = None, brightness: int | None = None) -> bool:
        if not self.device:
            return False
        try:
            for mode in getattr(self.device, "modes", []) or []:
                if name_sub.lower() in getattr(mode, "name", "").lower():
                    self._log(f"Switching to mode '{getattr(mode, 'name', name_sub)}'.")
                    return self.set_mode_full(
                        getattr(mode, "name", name_sub),
                        speed=speed,
                        brightness=brightness,
                        activate=True,
                    )
            self._log(f"Mode containing '{name_sub}' not found.")
            return False
        except Exception:
            return False

    def set_static(self, r: int, g: int, b: int, *, force_direct: bool = True) -> bool:
        """Switch to a direct/static/solid mode first (if available), then set color."""
        if not self.device:
            return False
        try:
            if force_direct:
                self._set_mode_object("direct") or self._set_mode_object("static") or self._set_mode_object("solid")
            self.device.set_color(RGBColor(r, g, b))
            self._log(f"Static color set to ({r},{g},{b}).")
            return True
        except Exception:
            self._log("Failed to set static color.")
            return False

    def set_all_leds(self, r: int, g: int, b: int) -> bool:
        """Set every LED to a color (when device exposes individual LEDs)."""
        if not (self.device and getattr(self.device, "leds", None)):
            return False
        try:
            for led in self.device.leds:
                led.set_color(r, g, b)
            self._log(f"All LEDs set to ({r},{g},{b}).")
            return True
        except Exception:
            self._log("Failed to broadcast LED color.")
            return False

    def get_modes(self) -> List[Dict[str, Any]]:
        """Return metadata for available modes ({name, active, speed, brightness, colors, directions})."""
        if not self.device:
            return []
        modes_meta: List[Dict[str, Any]] = []
        try:
            active_name = getattr(self.device, "active_mode", None)
            # flatten the openrgb mode objects into plain dicts for the ui
            for idx, mode in enumerate(getattr(self.device, "modes", []) or []):
                info: Dict[str, Any] = {
                    "name": getattr(mode, "name", f"Mode {idx}") or f"Mode {idx}",
                    "active": bool(getattr(mode, "active", False)),
                    "colors": [],
                    "color_count": 0,
                    "directions": [],
                    "direction_index": 0,
                }
                speed = getattr(mode, "speed", None)
                if speed is not None:
                    info["speed"] = {
                        "value": int(speed),
                        "min": int(getattr(mode, "speed_min", 0) or 0),
                        "max": int(getattr(mode, "speed_max", 255) or 255),
                    }
                else:
                    info["speed"] = None

                brightness = getattr(mode, "brightness", None)
                if brightness is not None:
                    info["brightness"] = {
                        "value": int(brightness),
                        "min": int(getattr(mode, "brightness_min", 0) or 0),
                        "max": int(getattr(mode, "brightness_max", 255) or 255),
                    }
                else:
                    info["brightness"] = None

                colors = getattr(mode, "colors", []) or []
                parsed_colors: List[str] = []
                for c in colors:
                    if isinstance(c, RGBColor):
                        parsed_colors.append(f"#{int(c.red):02X}{int(c.green):02X}{int(c.blue):02X}")
                    elif hasattr(c, "red") and hasattr(c, "green") and hasattr(c, "blue"):
                        parsed_colors.append(
                            f"#{int(getattr(c, 'red')):02X}{int(getattr(c, 'green')):02X}{int(getattr(c, 'blue')):02X}"
                        )
                    elif isinstance(c, (list, tuple)) and len(c) >= 3:
                        r = int(c[0])
                        g = int(c[1])
                        b = int(c[2])
                        parsed_colors.append(f"#{r:02X}{g:02X}{b:02X}")
                mode_name_lower = getattr(mode, "name", "").lower()
                if not parsed_colors and getattr(mode, 'name', '').lower() in ("static", "direct", "solid"):
                    parsed_colors = ['#FFFFFF']
                color_count = len(parsed_colors)
                if color_count == 0:
                    info["color_count"] = 0
                    info["colors"] = []
                else:
                    info["color_count"] = color_count
                    info["colors"] = parsed_colors

                dirs = []
                try:
                    for d in getattr(mode, "directions", []) or []:
                        dirs.append({"label": str(d), "value": d})
                except Exception:
                    dirs = []
                info["directions"] = dirs
                if dirs:
                    current_dir = getattr(mode, "direction", dirs[0]["value"])
                    for didx, entry in enumerate(dirs):
                        if entry["value"] == current_dir:
                            info["direction_index"] = didx
                            break

                if not info["active"] and active_name and getattr(mode, "name", None) == active_name:
                    info["active"] = True

                modes_meta.append(info)
        except Exception:
            return []
        return modes_meta

    def get_leds(self) -> List[Dict[str, Any]]:
        if not (self.device and getattr(self.device, "leds", None)):
            return []
        leds: List[Dict[str, Any]] = []
        try:
            # expose per-led colors so future ui bits can show a grid
            for idx, led in enumerate(self.device.leds):
                color = getattr(led, "color", None)
                hex_color = "#FFFFFF"
                if isinstance(color, RGBColor):
                    hex_color = f"#{int(color.red):02X}{int(color.green):02X}{int(color.blue):02X}"
                elif hasattr(color, "red") and hasattr(color, "green") and hasattr(color, "blue"):
                    hex_color = (
                        f"#{int(getattr(color, 'red')):02X}"
                        f"{int(getattr(color, 'green')):02X}"
                        f"{int(getattr(color, 'blue')):02X}"
                    )
                elif isinstance(color, (list, tuple)) and len(color) >= 3:
                    r, g, b = color[:3]
                    hex_color = f"#{int(r):02X}{int(g):02X}{int(b):02X}"
                leds.append(
                    {
                        "index": idx,
                        "name": getattr(led, "name", f"LED {idx}") or f"LED {idx}",
                        "color": hex_color,
                    }
                )
        except Exception:
            return []
        return leds

    def set_led_color(self, index: int, r: int, g: int, b: int) -> bool:
        if not (self.device and getattr(self.device, "leds", None)):
            return False
        try:
            if 0 <= index < len(self.device.leds):
                led = self.device.leds[index]
                led.set_color(r, g, b)
                self._log(f"LED {index} set to ({r},{g},{b}).")
                return True
        except Exception:
            self._log(f"Failed to set LED {index}.")
            return False
        return False
