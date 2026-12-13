"""Manage extension-owned user units alongside the overlay transaction."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from gettext import gettext as _
from pathlib import PurePosixPath

from waydroid_helper.extensions.models import SystemdUserHooks

OVERLAY = PurePosixPath("/var/lib/waydroid/overlay")


@dataclass(frozen=True)
class UnitState:
    path: str
    file_state: str
    active: bool


class SystemdUserTransaction:
    def __init__(
        self,
        incoming: SystemdUserHooks,
        outgoing: tuple[str, ...],
        run: Callable[[list[str]], Awaitable[list[str]]],
    ) -> None:
        self.incoming = incoming
        self.outgoing = outgoing
        self.run = run
        self.previous: dict[str, UnitState] = {}
        self.started = False

    async def _command(self, action: str, *args: str) -> list[str]:
        return await self.run(["systemctl", "--user", action, *args])

    async def _unregister(self, names: list[str]) -> None:
        await self._command("stop", "--", *names)
        await self._command("disable", "--", *names)

    async def _state(self, name: str) -> UnitState:
        lines = await self._command(
            "show", "--property=FragmentPath,UnitFileState,ActiveState", "--", name
        )
        values = dict(line.split("=", 1) for line in lines if "=" in line)
        fragment = values["FragmentPath"]
        if fragment:
            fragment, = await self.run(["readlink", "-m", "--", fragment])
        return UnitState(
            path=fragment,
            file_state=values["UnitFileState"],
            active=values["ActiveState"] == "active",
        )

    async def deactivate_previous(self) -> None:
        paths = dict.fromkeys((*self.outgoing, *self.incoming.paths))
        previous: dict[str, UnitState] = {}
        for relative in paths:
            path = OVERLAY / relative
            state = await self._state(path.name)
            if state.path == str(path):
                if relative not in self.outgoing:
                    raise RuntimeError(
                        _("The user unit {0} is already installed outside this extension. Remove it with its original installer first.").format(path.name)
                    )
                previous[path.name] = state
            elif state.path and relative in self.incoming.paths:
                raise RuntimeError(
                    _("The systemd user unit {0} already points to {1}.").format(
                        path.name, state.path
                    )
                )
        self.previous = previous
        if previous:
            await self._unregister(list(previous))

    async def activate(self) -> None:
        if self.started or not self.incoming.paths:
            return
        self.started = True
        if self.incoming.link:
            await self._command("link", "--", *(str(OVERLAY / path) for path in self.incoming.link))
        if self.incoming.enable:
            await self._command(
                "enable", "--now", "--", *(str(OVERLAY / path) for path in self.incoming.enable)
            )

    async def deactivate_incoming(self) -> None:
        if not self.started:
            return
        registered: list[str] = []
        for relative in self.incoming.paths:
            path = OVERLAY / relative
            if (await self._state(path.name)).path == str(path):
                registered.append(path.name)
        if registered:
            await self._unregister(registered)
        self.started = False

    async def restore(self) -> None:
        await self.deactivate_incoming()
        for action, state_name in (("link", "linked"), ("enable", "enabled")):
            for runtime in ((), ("--runtime",)):
                wanted = f"{state_name}-runtime" if runtime else state_name
                paths = [state.path for state in self.previous.values() if state.file_state == wanted]
                if paths:
                    await self._command(action, *runtime, "--", *paths)
        active = [name for name, state in self.previous.items() if state.active]
        if active:
            await self._command("start", "--", *active)
