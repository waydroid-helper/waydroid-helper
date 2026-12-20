"""Coordinate the profile write with XtMapper's in-process preference cache."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Callable

from waydroid_helper.util.log import logger

from .repository import ImportResult, ProfileChanged, ProfileRepository, Snapshot
from .service import XtMapperService


@dataclass(frozen=True, slots=True)
class Installation:
    # A successful write stays successful even if Android fails to restart.
    write: ImportResult | Exception
    running: bool
    restart_error: Exception | None


@dataclass(frozen=True, slots=True)
class XtMapperDevice:
    """Both clients belong to one ADB transport for the lifetime of this connection."""

    service: XtMapperService
    profiles: ProfileRepository

    @classmethod
    def connect(cls, serial: str) -> XtMapperDevice:
        return cls(XtMapperService(serial), ProfileRepository(serial))

    async def install(
        self, source: Snapshot, payload: bytes, *, should_resume: Callable[[], bool]
    ) -> Installation:
        if await self.service.current_user() != source.user:
            raise ProfileChanged()

        write: ImportResult | Exception
        restart_error = None
        stopped = running = False
        try:
            await self.service.begin_stop(source.user)
            # Only the app caches SharedPreferences. The old Wayland launcher
            # can finish stopping while the importer validates and writes.
            reply, shutdown = await asyncio.gather(
                self.profiles.commit(payload),
                self.service.wait_stopped(),
                return_exceptions=True,
            )
            stopped = shutdown is None
            if not stopped:
                logger.warning("XtMapper launcher shutdown: %s", shutdown)
            if isinstance(reply, BaseException):
                raise reply
            write = reply
        except Exception as error:
            write = error
        finally:
            # begin_stop itself can fail after killing the app. Always recover
            # that case, and preserve any write error if recovery also fails.
            if should_resume():
                try:
                    running = await self.service.resume(stopped=stopped)
                except Exception as error:
                    restart_error = error

        return Installation(write, running, restart_error)
