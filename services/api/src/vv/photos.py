"""Photos an applicant sends for a check by hand.

Every photo is decoded and written again as a new JPEG (photo_decode.py, a separate process with hard limits). That
drops hidden data such as the place where it was taken, and a reviewer's browser only ever opens a file that we made.
"""

from __future__ import annotations

import subprocess
import sys
import threading
from pathlib import Path

from vv.errors import ApiError

MAX_BYTES = 10 * 1024 * 1024
SECONDS = 10
_PROGRAM = str(Path(__file__).with_name("photo_decode.py"))
_slots = threading.BoundedSemaphore(2)
_ANSWERS = {4: ("photo_too_large", "This photo is too large. Take it again."),
            5: ("photo_too_small", "This photo is too small to read. Take it again.")}


def clean(data: bytes) -> bytes:
    if not _slots.acquire(timeout=5):
        raise ApiError(503, "photos_busy", "Busy at the moment. Try again in a few seconds.", {"Retry-After": "5"})
    try:
        # -I and an empty environment: the program sees neither our settings nor our secrets.
        done = subprocess.run([sys.executable, "-I", _PROGRAM], input=data, capture_output=True,  # noqa: S603
                              timeout=SECONDS, env={}, check=False)
        code, jpeg = done.returncode, done.stdout
    except subprocess.TimeoutExpired:
        code, jpeg = 3, b""
    finally:
        _slots.release()
    if code == 0 and jpeg.startswith(b"\xff\xd8"):
        return jpeg
    raise ApiError(422, *_ANSWERS.get(code, ("photo_invalid", "Use a JPEG or PNG photo.")))
