"""Worker targets for dispatcher tests. Importable by spawned and forkserver workers."""

from __future__ import annotations

import os
import time
from multiprocessing.connection import Connection
from typing import Any

from cleanroom.models import FileAnalysis


def misbehaving_worker(conn: Connection, user_rules: list[dict[str, Any]], memory_mb: Any) -> None:
    """Crashes on crash.txt, hangs on hang.txt, answers everything else instantly."""
    while True:
        try:
            msg = conn.recv()
        except (EOFError, OSError):
            return
        if msg is None:
            return
        name, _data = msg
        if name == "crash.txt":
            os._exit(11)
        if name == "hang.txt":
            time.sleep(60)
        conn.send(("ok", FileAnalysis(format="text", findings=[], hits=[], notes=[name]).to_dict()))
