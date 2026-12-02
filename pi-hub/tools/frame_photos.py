"""Send photos to the wall frame. Resizing happens here on the PC so the Pi only serves small files.

    python frame_photos.py C:\\path\\to\\photos [more files or folders...]
    python frame_photos.py --list
    python frame_photos.py --remove name.jpg

Each photo is rotated per EXIF, scaled to cover 1280x800 (the frame's screen), saved as JPEG q85
with all metadata stripped (no GPS), then copied to ~/Pictures/frame on the Pi with scp.
"""
import argparse
import hashlib
import os
import re
import shlex
import subprocess
import sys
import tempfile

from PIL import Image, ImageOps

HOST = os.environ.get("HOME_PI", "pi@raspberrypi.local")  # your Pi's SSH login
REMOTE_DIR = "Pictures/frame"
SCREEN = (1280, 800)
EXTS = (".jpg", ".jpeg", ".png", ".webp", ".heic", ".gif", ".bmp")


def collect(paths):
    for p in paths:
        if os.path.isdir(p):
            for root, _, files in os.walk(p):
                for f in sorted(files):
                    if f.lower().endswith(EXTS):
                        yield os.path.join(root, f)
        elif p.lower().endswith(EXTS):
            yield p


def shrink(src, out_dir):
    with Image.open(src) as im:
        im = ImageOps.exif_transpose(im).convert("RGB")
        # Cover the screen: scale so both sides are >= the screen, never upscale.
        scale = min(1.0, max(SCREEN[0] / im.width, SCREEN[1] / im.height))
        if scale < 1.0:
            im = im.resize((round(im.width * scale), round(im.height * scale)), Image.LANCZOS)
        # Stable name from content, so re-sending the same photo overwrites instead of duplicating.
        with open(src, "rb") as f:
            name = hashlib.sha1(f.read()).hexdigest()[:12] + ".jpg"
        dst = os.path.join(out_dir, name)
        im.save(dst, "JPEG", quality=85, optimize=True, progressive=True)  # no exif= : metadata dropped
    return dst


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("paths", nargs="*")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--remove", metavar="NAME")
    a = ap.parse_args()
    if a.list:
        return subprocess.call(["ssh", HOST, "ls -lh ~/%s" % REMOTE_DIR])
    if a.remove:
        # The remote side is one shell string, so a name like "x;reboot" would run a second command. Allow
        # only plain photo file names and quote the argument as well.
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._ -]*", a.remove):
            sys.exit("give a plain file name from --list")
        return subprocess.call(["ssh", HOST, "rm -v ~/%s/%s" % (REMOTE_DIR, shlex.quote(a.remove))])
    files = list(collect(a.paths))
    if not files:
        sys.exit("no photos found")
    with tempfile.TemporaryDirectory() as tmp:
        out = []
        for f in files:
            try:
                out.append(shrink(f, tmp))
                print("ok   %s" % f)
            except Exception as e:
                print("skip %s (%s)" % (f, e))
        if out:
            subprocess.check_call(["ssh", HOST, "mkdir -p ~/%s" % REMOTE_DIR])
            subprocess.check_call(["scp", "-q"] + out + ["%s:%s/" % (HOST, REMOTE_DIR)])
            print("sent %d photo(s); the frame picks them up within 5 minutes" % len(out))


if __name__ == "__main__":
    sys.exit(main())
