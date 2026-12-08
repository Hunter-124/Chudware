"""Print the Nuitka flags that keep third-party packages as bytecode.

The release sidecars compile Chudware's own Python to C. Their dependency closure is
more than ten times larger than that code, and compiling it too takes hours without
protecting anything: it is published open source. One flag per installed top-level
package is printed, one per line, for the interpreter this runs under:

    --noinclude-custom-mode=<package>:bytecode

First-party code is not installed into site-packages, so it is never listed.

Compiled code has `importlib.metadata.version("x")` resolved at build time; bytecode asks
at run time. Each installed distribution's METADATA and entry_points.txt are therefore
copied into the directory given as the only argument, and one more flag ships that
directory beside the modules, where importlib.metadata looks for it:

    --include-data-dir=<directory>=.

Packages in `_LAZY_SUBMODULES` also get `--include-package=<package>`.

(`--include-distribution-metadata` refuses a distribution whose package is not compiled
in, and one flag per file overflows the Windows command line.)
"""
from __future__ import annotations

import shutil
import site
import sys
from pathlib import Path

# Packages Nuitka's anti-bloat plugin already assigns a mode to; a package holds one mode.
_ANTI_BLOAT = {"setuptools", "pkg_resources", "pytest", "_pytest", "unittest", "IPython",
               "dask", "numba", "pydoc", "pip", "wheel", "Cython", "nuitka"}

# Packages that import their own submodules by name at run time (a module __getattr__ over
# importlib), which Nuitka's import scan cannot follow; they are included whole.
_LAZY_SUBMODULES = ("langchain_core",)


def top_level_packages() -> list[str]:
    names: set[str] = set()
    for root in map(Path, site.getsitepackages()):
        if not root.is_dir():
            continue
        for entry in root.iterdir():
            if entry.is_dir() and (entry / "__init__.py").is_file():
                names.add(entry.name)
            elif entry.is_file() and entry.suffix == ".py":
                names.add(entry.stem)
    return sorted(n for n in names if n.isidentifier() and n not in _ANTI_BLOAT)


def stage_metadata(staging: Path) -> int:
    count = 0
    for root in map(Path, site.getsitepackages()):
        for info in sorted(root.glob("*.dist-info")):
            for name in ("METADATA", "entry_points.txt"):
                if (info / name).is_file():
                    (staging / info.name).mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(info / name, staging / info.name / name)
                    count += 1
    return count


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: nuitka_bytecode_flags.py <metadata-staging-directory>", file=sys.stderr)
        return 2
    packages = top_level_packages()
    staging = Path(argv[1]).resolve()
    if not packages or not stage_metadata(staging):
        print("no installed packages found in site-packages", file=sys.stderr)
        return 1
    for name in packages:
        print(f"--noinclude-custom-mode={name}:bytecode")
    for name in _LAZY_SUBMODULES:
        if name in packages:
            print(f"--include-package={name}")
    print(f"--include-data-dir={staging}=.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
