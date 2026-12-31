"""Photos an applicant sends for a check by hand.

Every photo is decoded and written again as a new JPEG. That drops hidden data such as the place where it was taken,
and means that a reviewer's browser only ever opens a file that we made.
"""

from __future__ import annotations

import io
import threading
import warnings

from PIL import Image, ImageOps

from vv.errors import ApiError

MAX_BYTES = 10 * 1024 * 1024
MAX_PIXELS = 25_000_000
MAX_SIDE = 2400  # enough to read small print on a document
MIN_SIDE = 300
_FORMATS = ("JPEG", "PNG")
_decoding = threading.BoundedSemaphore(2)  # a decoded photo can take 75 MB; tasks are small


def clean(data: bytes) -> bytes:
    bad = ApiError(422, "photo_invalid", "Use a JPEG or PNG photo.")
    if not data:
        raise bad
    with _decoding, warnings.catch_warnings():
        warnings.simplefilter("error")  # Pillow only warns about very large images
        try:
            with Image.open(io.BytesIO(data), formats=_FORMATS) as image:
                if image.width * image.height > MAX_PIXELS:
                    raise ApiError(422, "photo_too_large", "This photo is too large. Take it again.")
                if min(image.size) < MIN_SIDE:
                    raise ApiError(422, "photo_too_small", "This photo is too small to read. Take it again.")
                upright = ImageOps.exif_transpose(image).convert("RGB")
        except ApiError:
            raise
        except Exception:  # noqa: BLE001 - any trouble with a file from outside means: not a usable photo
            raise bad from None
        upright.thumbnail((MAX_SIDE, MAX_SIDE))
        out = io.BytesIO()
        Image.frombytes("RGB", upright.size, upright.tobytes()).save(out, "JPEG", quality=90)
    return out.getvalue()
