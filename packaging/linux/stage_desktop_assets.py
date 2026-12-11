"""Stage Chudware's desktop metadata into a ``share`` directory.

    python3 stage_desktop_assets.py --share DIR --version V --date YYYY-MM-DD

Writes the application icons, the document icons, the .step+ MIME type and the AppStream
metadata. The AppImage, .deb, .rpm and tarball all get them from here, so a software
center shows the same thing whichever one was installed. Stdlib only, and a pure function
of its arguments and the repository.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
MIME_ICON = "application-vnd.chudware.stepplus"
METAINFO = "com.chudware.Chudware.metainfo.xml"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def ico_pngs(path: Path) -> dict[int, bytes]:
    """``{size: png}`` for an .ico whose entries are PNGs, as assets/make_logo.py writes.

    doc.ico already holds the document icon drawn natively at every size."""
    raw = path.read_bytes()
    entries: dict[int, bytes] = {}
    for index in range(int.from_bytes(raw[4:6], "little")):
        entry = raw[6 + index * 16:22 + index * 16]
        length = int.from_bytes(entry[8:12], "little")
        offset = int.from_bytes(entry[12:16], "little")
        data = raw[offset:offset + length]
        if not data.startswith(PNG_MAGIC):
            raise SystemExit(f"error: {path} has an entry that is not a PNG")
        entries[entry[0] or 256] = data
    return entries


def metainfo(version: str, date: str) -> str:
    # AppStream orders versions like Debian: '~' sorts a prerelease before its release.
    values = {
        "@VERSION@": version.replace("-", "~"),
        "@RAW_VERSION@": version,
        "@DATE@": date,
        "@TYPE@": "development" if "-" in version else "stable",
    }
    text = (HERE / "chudware.metainfo.xml").read_text(encoding="utf-8")
    for key, value in values.items():
        text = text.replace(key, value)
    return text


def _write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    os.chmod(path, 0o644)


def stage(share: Path, version: str, date: str) -> None:
    hicolor = share / "icons/hicolor"
    for source in sorted((REPO / "assets/appicon").glob("*.png")):
        size = int(source.stem)
        _write(hicolor / f"{size}x{size}/apps/chudware.png", source.read_bytes())
    for size, data in sorted(ico_pngs(REPO / "assets/doc.ico").items()):
        _write(hicolor / f"{size}x{size}/mimetypes/{MIME_ICON}.png", data)
    _write(share / "mime/packages/chudware.xml", (HERE / "chudware-mime.xml").read_bytes())
    _write(share / "metainfo" / METAINFO, metainfo(version, date).encode("utf-8"))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--share", type=Path, required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--date", required=True)
    args = parser.parse_args()
    stage(args.share, args.version, args.date)
    return 0


if __name__ == "__main__":
    sys.exit(main())
