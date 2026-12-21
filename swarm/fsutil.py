"""Small file helpers that behave the same on Linux, macOS and Windows."""
from __future__ import annotations

import os
import time


def replace_retry(src, dst, tries: int = 10, delay: float = 0.2) -> None:
    """os.replace that waits out a reader holding the destination open.

    Windows refuses to replace a file another process has open (PermissionError), and the dashboard's web server reads
    state.json every few seconds. The writer simply tries again a moment later; after `tries` attempts the error is raised.
    """
    for i in range(tries):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if i == tries - 1:
                raise
            time.sleep(delay)
