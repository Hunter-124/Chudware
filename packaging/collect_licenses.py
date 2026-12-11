#!/usr/bin/env python3
"""Gather the licence texts of everything the Windows installer carries into one folder.

Run with the release Python, whose installed packages are the ones inside the sidecars:

    collect_licenses.py --build-dir build/windows-occt --host-build-dir host/build-win \\
        --cef-dir <CEF SDK> --out <host bin>/licenses

Fails if the licence of a component that must be present is missing.
"""

from __future__ import annotations

import argparse
import importlib.metadata
import re
import shutil
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
LICENSE_NAME = re.compile(r"^(licen[cs]e|copying|notice|thirdpartynotices|occt_lgpl_exception)", re.I)
SOURCE_SUFFIXES = {".py", ".pyc", ".c", ".h", ".cpp", ".hpp", ".js", ".ts"}
# The only members of the OCCT third-party pack the installer ships.
OCCT_PACK = ("ffmpeg", "freeimage", "freetype", "jemalloc", "openvr", "tbb")
REQUIRED = ("cef", "opencascade", "freeimage", "freetype", "tbb", "ffmpeg", "jemalloc", "openvr",
            "lib3mf", "onnxruntime", "imgui", "glfw", "eigen", "opennurbs", "python/numpy")
# Upstream's OCCT pack and lib3mf archive leave these texts out, so they are kept here.
REPO_TEXTS = REPO / "packaging" / "licenses"


def copy_texts(source: Path, out: Path, *, recursive: bool = False) -> None:
    for path in sorted(source.rglob("*") if recursive else source.glob("*")):
        if path.is_file() and LICENSE_NAME.match(path.name) and path.suffix.lower() not in SOURCE_SUFFIXES:
            out.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, out / path.name)


def dependency_name(directory: Path) -> str:
    return re.sub(r"(-git-[0-9a-f]+|-src|-\d[\d.]*.*|-vc14.*)$", "", directory.name).lower()


def collect(build_dir: Path, host_build_dir: Path, cef_dir: Path, out: Path) -> None:
    if out.exists():
        shutil.rmtree(out)
    for root in (build_dir / "_deps", build_dir / "authenticated-source", host_build_dir / "_deps"):
        for directory in sorted(root.glob("*")):
            if directory.is_dir():
                copy_texts(directory, out / dependency_name(directory))
    occt = build_dir / "authenticated-sdk" / "occt"
    for directory in sorted([*occt.glob("opencascade-*"), *occt.glob("3rdparty-*/*")]):
        name = dependency_name(directory)
        if name in OCCT_PACK or name == "opencascade":
            copy_texts(directory, out / name)
            for text in directory.glob("license-*.txt"):  # FreeImage's naming
                (out / name).mkdir(parents=True, exist_ok=True)
                shutil.copyfile(text, out / name / text.name)
    (out / "cef").mkdir(parents=True, exist_ok=True)
    for name in ("LICENSE.txt", "CREDITS.html"):
        shutil.copyfile(cef_dir / name, out / "cef" / name)
    for directory in sorted(REPO_TEXTS.iterdir()):
        shutil.copytree(directory, out / directory.name, dirs_exist_ok=True)
    for name, source in (("glad", "extern/glad"), ("earcut", "extern/mapbox"), ("fonts", "assets/fonts")):
        copy_texts(REPO / source, out / name)
    shutil.copyfile(REPO / "assets/fonts/OFL.txt", out / "fonts" / "OFL.txt")
    for package in importlib.metadata.distributions():
        name = re.sub(r"[^a-z0-9]+", "-", (package.metadata["Name"] or "unknown").lower())
        for entry in package.files or ():
            path = Path(str(package.locate_file(entry)))
            if (LICENSE_NAME.match(entry.name) and path.is_file()
                    and entry.suffix.lower() not in SOURCE_SUFFIXES
                    and "_vendor" not in entry.parts):
                target = out / "python" / name
                target.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, target / entry.name)
    missing = [name for name in REQUIRED if not any((out / name).glob("*"))]
    if missing:
        raise SystemExit(f"no licence text found for: {', '.join(missing)}")
    print(f"collected {sum(p.is_file() for p in out.rglob('*'))} licence texts into {out}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("--build-dir", "--host-build-dir", "--cef-dir", "--out"):
        parser.add_argument(option, type=Path, required=True)
    args = parser.parse_args()
    collect(args.build_dir, args.host_build_dir, args.cef_dir, args.out)


if __name__ == "__main__":
    main()
