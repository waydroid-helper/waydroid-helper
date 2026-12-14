"""Atomic writes for application-owned JSON files."""

import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any


def write_json_atomic(path: Path, data: Any) -> None:
    """Publish a complete file or leave the previous version untouched.

    Multiple windows can update the same file. Give each writer a private
    staging file in the destination directory so the final rename is atomic
    and stays on one filesystem. Portal exports use their own Gio streams.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        try:
            json.dump(data, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
            stream.close()
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)
