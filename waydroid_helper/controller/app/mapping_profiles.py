"""Local per-device mapping profiles and the lifetime of a single edit session."""

from __future__ import annotations

import json
import re
from copy import deepcopy
from dataclasses import dataclass
from gettext import gettext as _
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import uuid4

from waydroid_helper.controller.bindings import binding_conflicts, encode_rows, layout_bindings
from waydroid_helper.controller.widgets.spec import EditingContext, SPECS
from waydroid_helper.build_features import GAMEPAD
from waydroid_helper.util.log import logger
from waydroid_helper.util.storage import write_json_atomic


if TYPE_CHECKING:
    from waydroid_helper.controller.app.window import MappingWindow


class ProfileLibrary:
    INPUTS = ("keyboard", "gamepad") if GAMEPAD else ("keyboard",)

    def __init__(self, root: Path, package: str, kind: str, shortcuts=None):
        if (
            kind not in self.INPUTS
            or not re.fullmatch(r"[\w.]+", package)
            or package in (".", "..")
        ):
            raise ValueError("Invalid mapping profile scope")
        self.kind = kind
        self.shortcuts = shortcuts
        self.folder = root / package / kind

    write = staticmethod(write_json_atomic)

    def path(self, ident):
        if not re.fullmatch("[a-f0-9]{32}", ident):
            raise ValueError("Invalid profile identifier")
        return self.folder / (ident + ".json")

    def read(self, ident):
        return self.validate(json.loads(self.path(ident).read_text(encoding="utf-8")))

    @staticmethod
    def validate(data):
        layout_bindings(data)
        return data

    def entries(self):
        entries = []
        for path in self.folder.glob("*.json"):
            try:
                data = self.read(path.stem)
                info = data["profile"]
                if not isinstance(info["name"], str):
                    raise ValueError("Invalid profile name")
                entries.append((path.stem, info["name"], bool(info.get("pinned"))))
            except (KeyError, ValueError, TypeError, OSError):
                logger.warning("Unreadable mapping profile %s", path, exc_info=True)
        return sorted(entries, key=lambda p: (not p[2], p[1].casefold(), p[0]))

    def save(self, name, layout, ident=None, pinned=False):
        if not name.strip():
            raise ValueError(_("Enter a profile name"))
        ident = ident or uuid4().hex
        rows = layout_bindings(layout)
        context = EditingContext(self.kind)
        for item, bindings in zip(layout["widgets"], rows):
            if not supports_control(self.kind, item["type"]) or any(
                not context.accepts(key.name) for combos in bindings.values()
                for combo in combos for key in combo
            ):
                raise ValueError(_("This profile belongs to the other input device"))
        issues = binding_conflicts(rows, self.shortcuts)
        if issues:
            raise ValueError(next(iter(issues.values())))
        info = dict(
            layout.get("profile", {}),
            name=name.strip(),
            pinned=bool(pinned),
            input=self.kind,
        )
        data = dict(layout, profile=info)
        self.write(self.path(ident), data)
        return ident

    def select(self, ident):
        if ident is not None:
            self.read(ident)
        self.write(self.folder / "active", ident)

    def active(self):
        try:
            ident = json.loads((self.folder / "active").read_text(encoding="utf-8"))
            return ident if ident and self.path(ident).is_file() else None
        except FileNotFoundError:
            return None
        except (ValueError, TypeError, OSError):
            logger.warning(
                "Unreadable profile selection in %s", self.folder, exc_info=True
            )
            return None


def supports_control(kind, control):
    spec = SPECS.get(control)
    return kind in spec.inputs if spec else kind == "keyboard"


def layout_for_input(data, kind):
    """Read old mixed JSON layouts without assigning foreign keys to this device."""
    rows = layout_bindings(data)
    declared = data.get("profile", {}).get("input")
    if declared and declared != kind:
        raise ValueError(_("This profile belongs to the other input device"))
    result = deepcopy(data)
    context = EditingContext(kind)
    widgets = []
    for item, bindings in zip(result["widgets"], rows):
        if kind == "gamepad" and item["type"] == "skillcasting":
            # The old widget already used its placed diameter for the guest
            # touch range. Keep that geometry and binding, and discard only
            # settings that described the mouse projection and cast timing.
            item["type"] = "gamepadskillcasting"
            item["config"] = {k: v for k, v in item.get("config", {}).items()
                              if k in ("show_hint", "hint_note")}
        elif kind == "gamepad" and item["type"] == "cancelcasting":
            item["type"] = "gamepadcancelcasting"
        if not supports_control(kind, item["type"]):
            continue
        local = {
            name: {combo for combo in combos if all(context.accepts(k.name) for k in combo)}
            for name, combos in bindings.items()
        }
        if local != bindings:
            if not any(local.values()):
                continue
            for field in ("text", "default_keys", "binding_rows", "direction_keys"):
                item.pop(field, None)
            item.update(encode_rows(SPECS[item["type"]], local))
        widgets.append(item)
    if data["widgets"] and not widgets:
        raise ValueError(_("This layout has no controls for this input device"))
    result["widgets"] = widgets
    return result


@dataclass
class ProfileEdit:
    ident: str | None
    name: str
    initial_name: str
    initial: dict
    previous: dict


class ProfileWorkspace:
    """One foreground application, one input family and at most one editor."""

    def __init__(self, root: Path, canvas: MappingWindow):
        self.canvas = canvas
        self.root = root
        self.package = "home"
        self.kind = self.preferred_input(self.package)
        self.edit: ProfileEdit | None = None

    def library(self, kind=None):
        return ProfileLibrary(self.root, self.package, kind or self.kind, self.canvas.shortcuts)

    def load_initial(self):
        lib = self.library()
        ident = lib.active()
        try:
            data = (
                layout_for_input(lib.read(ident), self.kind)
                if ident
                else {"widgets": []}
            )
            if self.canvas.restore_layout(data) != len(data["widgets"]):
                raise ValueError(_("Could not load every control in this profile"))
        except (ValueError, OSError, TypeError, KeyError):
            logger.exception(
                "Could not restore %s profile for %s", self.kind, self.package
            )
            self.canvas.restore_layout({"widgets": []})

    def preferred_input(self, package):
        # Profiles use the Android package name, not the transient task ID.
        # Two tasks of one app therefore share selection across relaunches.
        path = ProfileLibrary(self.root, package, "keyboard").folder.parent / "input"
        try:
            kind = json.loads(path.read_text(encoding="utf-8"))
            if kind in ProfileLibrary.INPUTS:
                return kind
        except FileNotFoundError:
            pass
        except (ValueError, OSError):
            logger.warning(
                "Could not read input device selection for %s", package, exc_info=True
            )
        return "keyboard"

    def switch(self, package, kind=None):
        if self.edit:
            return False
        selected = kind or self.preferred_input(package)
        if (package, selected) == (self.package, self.kind):
            return False
        library = ProfileLibrary(self.root, package, selected)
        if kind is not None:
            ProfileLibrary.write(library.folder.parent / "input", kind)
        self.package, self.kind = package, selected
        self.load_initial()
        return True

    def apply(self, ident):
        if self.edit:
            return
        lib = self.library()
        data = layout_for_input(lib.read(ident), self.kind)
        previous = self.canvas.capture_layout()
        try:
            if self.canvas.restore_layout(data) != len(data["widgets"]):
                raise ValueError(_("Could not load every control in this profile"))
            lib.select(ident)
        except Exception:
            self.canvas.restore_layout(previous)
            raise

    def begin_edit(self, new=False, ident=None):
        if self.edit:
            return
        lib = self.library()
        previous = self.canvas.capture_layout()
        target = None if new else ident or lib.active()
        if target:
            data = layout_for_input(lib.read(target), self.kind)
            name = data["profile"]["name"]
            if ident is not None and self.canvas.restore_layout(data) != len(data["widgets"]):
                self.canvas.restore_layout(previous)
                raise ValueError(_("Could not load every control in this profile"))
        else:
            names = {entry[1] for entry in lib.entries()}
            number = 1
            while _("Custom profile (%d)") % number in names:
                number += 1
            name = _("Custom profile (%d)") % number
            if new:
                self.canvas.restore_layout({"widgets": []})
        self.edit = ProfileEdit(target, name, name, self.canvas.capture_layout(), previous)

    def dirty(self):
        return self.edit is not None and (
            self.edit.name != self.edit.initial_name
            or self.canvas.capture_layout()["widgets"] != self.edit.initial["widgets"]
        )

    def finish(self, save):
        edit = self.edit
        if edit is None:
            return
        if save and self.dirty():
            lib = self.library()
            previous_file = lib.read(edit.ident) if edit.ident else None
            info = previous_file["profile"] if previous_file else {}
            layout = dict(self.canvas.capture_layout(), profile=info)
            ident = lib.save(edit.name, layout, edit.ident, info.get("pinned", False))
            if lib.active() != ident:
                # Saving the document and selecting it update separate files.
                # Roll back the document when selection fails so Retry cannot
                # create duplicates and Cancel still restores the original.
                try:
                    lib.select(ident)
                except (OSError, ValueError):
                    if previous_file is None:
                        lib.path(ident).unlink()
                    else:
                        lib.write(lib.path(ident), previous_file)
                    raise
        elif not save or not edit.ident:
            self.canvas.restore_layout(edit.previous)
        elif edit.ident:
            self.library().select(edit.ident)
        self.edit = None
