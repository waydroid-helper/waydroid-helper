"""Edit XtMapper's physical Wayland profiles, independent of Helper layouts.

Points are fractions of the Android image. Only the wire format uses Android
pixels. The native profile stores subscriptions and recorded paths separately.
"""

from dataclasses import dataclass, field, replace
from gettext import gettext as _
import hashlib
import math

PHYSICAL = "KEY_SEMANTICS 1 PHYSICAL_EVDEV"
SHORTCUTS = {"PAUSE": "P", "EDITOR": "E", "SWITCH": "S", "BLOCK": "B", "AIM": "", "GRAVE_AIM": ""}
LIMITS = {"dpad": 3, "right": 1, "aim": 1, "camera": 1, "walk": 1}
DPADS = (("W", "S", "A", "D"), ("UP", "DOWN", "LEFT", "RIGHT"), ("I", "K", "J", "L"))
PAIR_TAGS = {"swipe": "SWIPE_KEY", "shift": "SHIFT_KEY"}
NAMES = {
    "tap": _("Tap"),
    "dpad": _("D-pad"),
    "swipe": _("Two-way swipe"),
    "shift": _("Shift key"),
    "aim": _("Mouse aim"),
    "fire": _("Left click"),
    "right": _("Right click"),
    "camera": _("Camera"),
    "walk": _("Mouse walk"),
    "macro": _("Record macro"),
}


def _number(value):
    value = float(value)
    if not math.isfinite(value):
        raise ValueError(_("Invalid XtMapper coordinate."))
    return value


def _format(value):
    return f"{_number(value):.3f}".rstrip("0").rstrip(".")


@dataclass
class Control:
    kind: str
    points: list[tuple[float, float]]
    keys: list[str] = field(default_factory=list)
    radius: float = 0.115
    sensitivity_x: float = 1.0
    sensitivity_y: float = 1.0
    toggle: bool = True
    limited: bool = True
    extent: tuple[float, float] = (0.13, 0.18)
    nonlinear: bool = False
    duration: int = -1
    delays: list[int] = field(default_factory=list)
    tap_offset: float = 0.0

    def binding_error(self):
        for i, key in enumerate(self.keys):
            # XtMapper can use the right mouse button alone for aiming.
            if not key and self.kind == "aim":
                continue
            if not key:
                return i, _("Bind a key to “%s” before saving.") % NAMES[self.kind]
            if key in self.keys[:i]:
                return i, _("Assign distinct keys to each position in “%s”.") % NAMES[self.kind]
        return None

    def translate(self, index, dx, dy):
        # A recorded gesture keeps its shape. Paired endpoints and the
        # aim/fire pair can be moved independently.
        ids = range(len(self.points)) if index is None or self.kind == "macro" else [index]
        xs, ys = zip(*(self.points[i] for i in ids))
        dx = max(-min(xs), min(1 - max(xs), dx))
        dy = max(-min(ys), min(1 - max(ys), dy))
        for i in ids:
            x, y = self.points[i]
            self.points[i] = x + dx, y + dy


@dataclass
class Profile:
    package: str
    revision: str
    options: dict
    controls: list[Control] = field(default_factory=list)
    shortcuts: dict = field(default_factory=lambda: SHORTCUTS.copy())

    def snapshot(self):
        # Point tuples, labels and sample times are immutable. Avoid a recursive
        # copy of thousands of samples on the GTK thread when creating history.
        controls = [
            replace(c, points=c.points.copy(), keys=c.keys.copy(), delays=c.delays.copy())
            for c in self.controls
        ]
        return replace(
            self, options=self.options.copy(), controls=controls, shortcuts=self.shortcuts.copy()
        )

    def can_add(self, kind):
        count = sum(c.kind == ("aim" if kind == "fire" else kind) for c in self.controls)
        if kind == "fire":
            return count == 1
        return kind not in LIMITS or count < LIMITS[kind]

    def place(self, kind, x, y):
        if not self.can_add(kind):
            raise ValueError(_("This control is already at XtMapper’s limit."))
        if kind == "fire":
            aim = next(c for c in self.controls if c.kind == "aim")
            aim.points[1] = (x, y)
            return aim
        control = Control(kind, [(x, y)])
        if kind == "dpad":
            used = {tuple(c.keys) for c in self.controls if c.kind == "dpad"}
            control.keys = list(next(preset for preset in DPADS if preset not in used))
        elif kind in PAIR_TAGS:
            control.points.append((x, y))
            control.keys = ["", ""]
        elif kind == "aim":
            control.points.append((x + (0.15 if x < 0.75 else -0.15), y))
            control.keys = [self.shortcuts["AIM"] or "F6"]
        elif kind in ("tap", "macro", "camera"):
            control.keys = [""]
        self.controls.append(control)
        return control

    @classmethod
    def load(cls, package, data, resolution=(0, 0)):
        result = cls(package, data["revision"], data["options"].copy())
        lines = data["lines"]
        if not lines:
            return result
        if PHYSICAL not in lines or f"APPLICATION {package}" not in lines:
            raise ValueError(_("This XtMapper profile needs physical Wayland keys."))
        try:
            # XtMapper's “Rebind a copy” preserves profiles without SCREENSIZE.
            # The Android service uses unscaled display pixels in that case.
            w, h = resolution
            for line in lines:
                if line.startswith("SCREENSIZE "):
                    _tag, width, height = line.split()
                    w, h = int(width), int(height)
                elif line.startswith("WAYDROID_SHORTCUT "):
                    _tag, name, key = line.split()
                    result.shortcuts[name] = "" if key == "-" else key.removeprefix("KEY_")
            for line in lines:
                if line in ("ENABLED", PHYSICAL) or line.startswith(
                    ("APPLICATION ", "SCREENSIZE ", "WAYDROID_SHORTCUT ")
                ):
                    continue
                if min(w, h) <= 0:
                    raise ValueError
                result.controls.append(result._control(line.split(), data["macros"], w, h))
        except (IndexError, ValueError, KeyError) as exc:
            raise ValueError(
                _("Could not read the XtMapper layout. No keys were changed.")
            ) from exc
        return result

    def _control(self, tokens, macros, w, h):
        def point(i):
            return _number(tokens[i]) / w, _number(tokens[i + 1]) / h

        tag = tokens[0]
        if tag.startswith("KEY_") and len(tokens) == 4:
            offset = _number(tokens[3])
            x, y = point(1)
            return Control("tap", [(x + offset / w, y + offset / h)], [tag[4:]], tap_offset=offset)
        if tag in ("DPAD", "DPAD_UDLR"):
            return Control(
                "dpad",
                [point(4)],
                [s.removeprefix("KEY_") for s in tokens[8:12]],
                radius=_number(tokens[3]) / min(w, h),
            )
        if tag in PAIR_TAGS.values():
            return Control(
                "shift" if tag == "SHIFT_KEY" else "swipe",
                [point(2), point(5)],
                [tokens[1], tokens[4]],
                duration=int(tokens[7]) if len(tokens) == 8 else -1,
            )
        if tag == "MOUSE_RIGHT":
            return Control("right", [point(1)])
        if tag == "MOUSE_WALK":
            return Control("walk", [point(1)], radius=_number(tokens[3]) / min(w, h))
        if tag == "CAMERA":
            return Control(
                "camera",
                [point(1)],
                [tokens[6].removeprefix("KEY_")],
                sensitivity_x=_number(tokens[3]),
                sensitivity_y=_number(tokens[4]),
                toggle=tokens[5] == "1",
            )
        if tag == "MOUSE_AIM":
            return Control(
                "aim",
                [point(1), point(6)],
                [self.shortcuts["AIM"]],
                limited=tokens[3] == "1",
                extent=point(4),
                sensitivity_x=_number(tokens[8]) if len(tokens) == 11 else 1,
                sensitivity_y=_number(tokens[9]) if len(tokens) == 11 else 1,
                nonlinear=len(tokens) == 11 and tokens[10] == "1",
            )
        if tag == "MACRO":
            path = [p.split() for p in macros[tokens[1]].split(";") if p]
            if len(path) < 2:
                raise ValueError
            return Control(
                "macro",
                [(_number(p[0]) / w, _number(p[1]) / h) for p in path],
                [tokens[2]],
                delays=[int(p[2]) for p in path],
            )
        raise ValueError

    def export(self, width, height):
        if min(width, height) <= 0:
            raise ValueError(_("Android screen size is unavailable."))
        lines = [PHYSICAL, f"SCREENSIZE {width} {height}"]
        paths = {}
        shortcuts = self.shortcuts.copy()

        def point(pair):
            return f"{_format(pair[0] * width)} {_format(pair[1] * height)}"

        for control in self.controls:
            kind, keys = control.kind, control.keys
            if error := control.binding_error():
                raise ValueError(error[1])
            p = point(control.points[0])
            radius = control.radius * min(width, height)
            if kind == "tap":
                # The Android editor saves the frame origin and its pivot.
                # Injection adds that pivot to both axes, even after scaling.
                offset = control.tap_offset
                x, y = control.points[0]
                origin = point((x - offset / width, y - offset / height))
                line = f"KEY_{keys[0]} {origin} {_format(offset)}"
            elif kind == "dpad":
                x, y = control.points[0]
                corner = point((x - radius / width, y - radius / height))
                side = round(radius * 2)
                tag = "DPAD_UDLR" if tuple(keys) == DPADS[1] else "DPAD"
                codes = " ".join("KEY_" + k for k in keys)
                line = f"{tag} {corner} {_format(radius)} {p} {side} {side} {codes}"
            elif kind in PAIR_TAGS:
                line = f"{PAIR_TAGS[kind]} {keys[0]} {p} {keys[1]} {point(control.points[1])}"
                if kind == "shift" and control.duration >= 0:
                    line += f" {control.duration}"
            elif kind == "right":
                line = f"MOUSE_RIGHT {p}"
            elif kind == "walk":
                line = f"MOUSE_WALK {p} {_format(radius)}"
            elif kind == "camera":
                line = (
                    f"CAMERA {p} {_format(control.sensitivity_x)} "
                    f"{_format(control.sensitivity_y)} {int(control.toggle)} KEY_{keys[0]}"
                )
            elif kind == "aim":
                shortcuts["AIM"] = keys[0]
                line = (
                    f"MOUSE_AIM {p} {int(control.limited)} {point(control.extent)} "
                    f"{point(control.points[1])} {_format(control.sensitivity_x)} "
                    f"{_format(control.sensitivity_y)} {int(control.nonlinear)}"
                )
            elif kind == "macro":
                if len(control.points) < 2 or len(control.points) != len(control.delays):
                    raise ValueError(_("Draw a path for the recording."))
                data = "".join(
                    f"{point(pos)} {ms};" for pos, ms in zip(control.points, control.delays)
                )
                # Recordings are shared by all XtMapper profiles. Editing a
                # path creates a new ID without changing any other bindings.
                ident = "wdh_" + hashlib.sha256(data.encode()).hexdigest()[:32]
                paths[ident] = data
                line = f"MACRO {ident} {keys[0]}"
            else:
                raise ValueError(_("Unsupported XtMapper control."))
            if line in lines or (
                kind == "macro" and any(old.startswith(f"MACRO {ident} ") for old in lines)
            ):
                raise ValueError(_("Remove duplicate XtMapper controls before saving."))
            lines.append(line)
        for name, key in shortcuts.items():
            lines.append(f"WAYDROID_SHORTCUT {name} " + ("KEY_" + key if key else "-"))
        return dict(
            action="put",
            package=self.package,
            revision=self.revision,
            lines=lines,
            macros=paths,
            options=self.options,
        )
