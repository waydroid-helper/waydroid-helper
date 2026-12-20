"""Translate between XtMapper's physical Wayland format and the editor model."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from gettext import gettext as _
import hashlib
import math
from types import MappingProxyType
from typing import Mapping

from .controls import (
    DPADS,
    Camera,
    Control,
    DPad,
    Macro,
    MouseAim,
    MouseMotion,
    MouseWalk,
    Paired,
    Point,
    Radial,
    RightClick,
    Shift,
    Size,
    Swipe,
    Tap,
)
from .profile import Options, Profile, Shortcut

PHYSICAL = "KEY_SEMANTICS 1 PHYSICAL_EVDEV"
MOUSE_KEYS = frozenset(("MMB", "RMB"))


def _number(value: str | float) -> float:
    value = float(value)
    if not math.isfinite(value):
        raise ValueError(_("Invalid XtMapper coordinate."))
    return value


def _format(value: float) -> str:
    return f"{_number(value):.3f}".rstrip("0").rstrip(".")


def _flag(token: str) -> bool:
    return {"1": True, "0": False}[token]


def _key(token: str) -> str:
    if not token.startswith("KEY_") or len(token) == 4:
        raise ValueError
    return token[4:]


@dataclass(frozen=True, slots=True)
class Screen:
    width: int
    height: int

    def __post_init__(self):
        if not all(type(v) is int and 0 < v <= 2**31 - 1 for v in (self.width, self.height)):
            raise ValueError(_("Android screen size is unavailable."))

    @property
    def scale(self) -> int:
        return min(self.width, self.height)

    def point(self, x: str, y: str, pivot: float = 0) -> Point:
        return (_number(x) + pivot) / self.width, (_number(y) + pivot) / self.height

    def pixels(self, point: Point, dx: float = 0, dy: float = 0) -> str:
        x, y = point
        return f"{_format(x * self.width - dx)} {_format(y * self.height - dy)}"


def _decode_control(tokens: list[str], screen: Screen, macros: Mapping[str, str]) -> Control:
    point = screen.point
    # Exact patterns matter. XtMapper's own parser silently skips some malformed
    # lines, which would otherwise disappear on save or reach GTK with missing keys.
    match tokens:
        case [code, x, y, offset] if code.startswith("KEY_"):
            pivot = _number(offset)
            return Tap((point(x, y, pivot),), keys=(_key(code),), offset=pivot)
        case ["DPAD" | "DPAD_UDLR", left, top, radius, x, y, w, h, up, down, west, east]:
            # Android also stores the widget bounds. The centre and radius
            # drive input, so rebuild the bounds when the layout is scaled.
            _number(left)
            _number(top)
            if int(w) < 0 or int(h) < 0:
                raise ValueError(_("Invalid XtMapper coordinate."))
            keys = (_key(up), _key(down), _key(west), _key(east))
            return DPad((point(x, y),), radius=_number(radius) / screen.scale, keys=keys)
        case ["SWIPE_KEY", a, x, y, b, u, v]:
            return Swipe((point(x, y), point(u, v)), keys=(a, b))
        case ["SHIFT_KEY", a, x, y, b, u, v, *duration] if len(duration) <= 1:
            return Shift(
                (point(x, y), point(u, v)),
                keys=(a, b),
                duration=int(duration[0]) if duration else -1,
            )
        case ["MOUSE_RIGHT", x, y]:
            return RightClick((point(x, y),))
        case ["MOUSE_WALK", x, y, radius]:
            return MouseWalk((point(x, y),), radius=_number(radius) / screen.scale)
        case ["CAMERA", x, y, sx, sy, toggle, trigger]:
            return Camera(
                (point(x, y),),
                sensitivity_x=_number(sx),
                sensitivity_y=_number(sy),
                keys=(_key(trigger),),
                toggle=_flag(toggle),
            )
        case ["MOUSE_AIM", x, y, limit, w, h, u, v, *extra] if len(extra) in (0, 3):
            sx, sy, nonlinear = extra or ("1", "1", "0")
            return MouseAim(
                (point(x, y), point(u, v)),
                sensitivity_x=_number(sx),
                sensitivity_y=_number(sy),
                limited=_flag(limit),
                extent=point(w, h),
                nonlinear=_flag(nonlinear),
            )
        case ["MACRO", name, key]:
            points, delays = [], []
            for sample in macros[name].rstrip(";").split(";"):
                x, y, delay = sample.split()
                points.append(point(x, y))
                delays.append(int(delay))
            return Macro(tuple(points), keys=("" if key == "null" else key,), delays=tuple(delays))
    raise ValueError(_("Unsupported XtMapper control."))


def _encode_control(control: Control, screen: Screen, macros: dict[str, str]) -> str:
    point = screen.pixels
    first = control.points[0]
    pos = point(first)
    keys = control.keys
    match control:
        case Tap(offset=pivot):
            origin = point(first, pivot, pivot)
            return f"KEY_{keys[0]} {origin} {_format(pivot)}"
        case DPad():
            radius = control.radius * screen.scale
            corner = point(first, radius, radius)
            side = round(radius * 2)
            tag = "DPAD_UDLR" if keys == DPADS[1] else "DPAD"
            codes = " ".join("KEY_" + k for k in keys)
            return f"{tag} {corner} {_format(radius)} {pos} {side} {side} {codes}"
        case Paired():
            tag = "SHIFT_KEY" if isinstance(control, Shift) else "SWIPE_KEY"
            line = f"{tag} {keys[0]} {pos} {keys[1]} {point(control.points[1])}"
            if isinstance(control, Shift) and control.duration >= 0:
                line += f" {control.duration}"
            return line
        case RightClick():
            return f"MOUSE_RIGHT {pos}"
        case MouseWalk():
            return f"MOUSE_WALK {pos} {_format(control.radius * screen.scale)}"
        case Camera():
            return (
                f"CAMERA {pos} {_format(control.sensitivity_x)} "
                f"{_format(control.sensitivity_y)} {int(control.toggle)} KEY_{keys[0]}"
            )
        case MouseAim():
            return (
                f"MOUSE_AIM {pos} {int(control.limited)} {point(control.extent)} "
                f"{point(control.points[1])} {_format(control.sensitivity_x)} "
                f"{_format(control.sensitivity_y)} {int(control.nonlinear)}"
            )
        case Macro():
            data = "".join(f"{point(p)} {ms};" for p, ms in zip(control.points, control.delays))
            # Recordings are shared by all profiles. A changed path gets a new
            # content-based ID, so editing a copy cannot modify the source.
            name = "wdh_" + hashlib.sha256(data.encode()).hexdigest()[:32]
            if name in macros:
                raise ValueError(_("Remove duplicate XtMapper controls before saving."))
            macros[name] = data
            return f"MACRO {name} {keys[0]}"
    raise ValueError(_("Unsupported XtMapper control."))


class ProfileCodec:
    def __init__(self, labels: Mapping[int, str]):
        self._physical = frozenset(labels.values())

    def _valid_key(self, key: str, *, mouse=False) -> bool:
        return key in self._physical or (mouse and key in MOUSE_KEYS)

    def _validate(self, profile: Profile, *, saving: bool) -> None:
        if set(profile.shortcuts) != set(Shortcut) or any(
            key and not self._valid_key(key, mouse=shortcut is Shortcut.AIM)
            for shortcut, key in profile.shortcuts.items()
        ):
            raise ValueError(_("Invalid XtMapper shortcut."))

        counts: dict[type[Control], int] = {}
        for control in profile.controls:
            kind = type(control)
            counts[kind] = counts.get(kind, 0) + 1
            if kind.limit and counts[kind] > kind.limit:
                raise ValueError(_("This control is already at XtMapper’s limit."))
            self._validate_control(control, saving=saving)

    def _validate_control(self, control: Control, *, saving: bool):
        if saving and (error := control.binding_error()):
            raise ValueError(error[1])
        for key in control.keys:
            if not self._valid_key(key, mouse=isinstance(control, Camera)):
                if not saving and not key and isinstance(control, Macro):
                    # The Android editor permits an unbound recording.
                    continue
                raise ValueError(_("XtMapper does not recognize this physical key."))
        if any(not 0 <= value <= 1 for p in control.points for value in p):
            raise ValueError(_("Invalid XtMapper coordinate."))
        if isinstance(control, Radial) and not 0 < control.radius <= 1:
            raise ValueError(_("Invalid XtMapper coordinate."))
        if isinstance(control, MouseMotion) and not (
            0.1 <= control.sensitivity_x <= 5 and 0.1 <= control.sensitivity_y <= 5
        ):
            raise ValueError(_("Invalid XtMapper settings."))
        if isinstance(control, MouseAim) and any(not 0 <= v <= 1 for v in control.extent):
            raise ValueError(_("Invalid XtMapper coordinate."))
        if isinstance(control, Shift) and not -1 <= control.duration <= 2**31 - 1:
            raise ValueError(_("Invalid XtMapper settings."))
        if isinstance(control, Macro) and (
            len(control.points) < 2 or any(not 0 <= ms <= 2**31 - 1 for ms in control.delays)
        ):
            raise ValueError(_("Draw a path for the recording."))

    def decode(self, package: str, data: dict, resolution: Size) -> Profile:
        lines = data.get("lines")
        if (
            isinstance(lines, list)
            and lines
            and (PHYSICAL not in lines or f"APPLICATION {package}" not in lines)
        ):
            raise ValueError(_("This XtMapper profile needs physical Wayland keys."))
        try:
            options = Options(**data["options"])
            if not isinstance(lines, list) or len(set(lines)) != len(lines):
                raise ValueError
            if not lines:
                result = Profile(options=options)
            else:
                result = self._layout(package, lines, options, data["macros"], resolution)
            self._validate(result, saving=False)
            return result
        except (AttributeError, TypeError, ValueError, KeyError, OverflowError) as exc:
            raise ValueError(
                _("Could not read the XtMapper layout. No keys were changed.")
            ) from exc

    @staticmethod
    def _layout(package, lines, options, macros, resolution):
        screen = None
        shortcuts = {}
        controls = []
        recordings = set()
        for line in lines:
            if line in ("ENABLED", PHYSICAL, f"APPLICATION {package}"):
                continue
            match line.split():
                case ["SCREENSIZE", width, height] if screen is None:
                    screen = Screen(int(width), int(height))
                case ["WAYDROID_SHORTCUT", name, key]:
                    shortcut = Shortcut[name]
                    if shortcut in shortcuts:
                        raise ValueError
                    shortcuts[shortcut] = "" if key == "-" else _key(key)
                case ["MACRO", name, key]:
                    if name in recordings:
                        raise ValueError
                    recordings.add(name)
                    controls.append(["MACRO", name, key])
                case tokens:
                    controls.append(tokens)

        # Rebinding in Android may preserve a profile without SCREENSIZE.
        # In that case XtMapper uses unscaled display pixels.
        layout: tuple[Control, ...] = ()
        if controls:
            display = screen or Screen(*resolution)
            layout = tuple(_decode_control(tokens, display, macros) for tokens in controls)
        return Profile(
            layout,
            options,
            MappingProxyType(shortcuts),
        )

    def encode(self, profile: Profile, resolution: Size) -> dict:
        screen = Screen(*resolution)
        self._validate(profile, saving=True)
        lines = [PHYSICAL, f"SCREENSIZE {screen.width} {screen.height}"]
        macros: dict[str, str] = {}
        lines.extend(_encode_control(c, screen, macros) for c in profile.controls)
        if len(lines) != len(set(lines)):
            raise ValueError(_("Remove duplicate XtMapper controls before saving."))
        for shortcut in Shortcut:
            key = profile.shortcuts[shortcut]
            lines.append(f"WAYDROID_SHORTCUT {shortcut.name} " + ("KEY_" + key if key else "-"))
        return dict(lines=lines, macros=macros, options=asdict(profile.options))
