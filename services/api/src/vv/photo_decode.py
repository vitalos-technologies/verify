"""Decodes one photo from standard input and writes a new JPEG to standard output.

Runs as a program of its own (vv.photos), because a file from outside can be made to keep a decoder busy for hours.
Here it has no secrets, no database, little memory and a few seconds. Exit codes: 3 not a usable photo, 4 too large,
5 too small.
"""

import io
import resource
import sys

MAX_PIXELS = 25_000_000
MAX_SIDE = 2400  # enough to read small print on a document
MIN_SIDE = 300
MAX_SCANS = 64  # an ordinary progressive JPEG has about ten
CPU_SECONDS = 6
MEMORY = 768 * 1024 * 1024


def main() -> int:
    resource.setrlimit(resource.RLIMIT_CPU, (CPU_SECONDS, CPU_SECONDS))
    resource.setrlimit(resource.RLIMIT_AS, (MEMORY, MEMORY))
    from PIL import Image, ImageOps
    data = sys.stdin.buffer.read()
    if data.startswith(b"\xff\xd8") and data.count(b"\xff\xda") > MAX_SCANS:  # in a PNG these bytes mean nothing
        return 3
    try:
        with Image.open(io.BytesIO(data), formats=("JPEG", "PNG")) as image:
            if image.width * image.height > MAX_PIXELS:
                return 4
            if min(image.size) < MIN_SIDE or max(image.size) > 5 * min(image.size):
                return 5
            image.load()
            try:
                upright = ImageOps.exif_transpose(image)
            except Exception:  # noqa: BLE001 - damaged camera data is no reason to refuse a good photo
                upright = image
            if upright.mode.startswith("I"):  # 16-bit grey would turn white
                upright = upright.convert("I").point(lambda v: v / 256).convert("L")
            upright = upright.convert("RGB")
    except Exception:  # noqa: BLE001
        return 3
    upright.thumbnail((MAX_SIDE, MAX_SIDE))
    out = io.BytesIO()
    Image.frombytes("RGB", upright.size, upright.tobytes()).save(out, "JPEG", quality=90)
    sys.stdout.buffer.write(out.getvalue())
    return 0


if __name__ == "__main__":
    sys.exit(main())
