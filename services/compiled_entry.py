#!/usr/bin/env python3
"""Release-only entrypoint for the compiled worker and MCP sidecars."""
from __future__ import annotations

import argparse
import os
import shutil
from pathlib import Path


def _prune_stale_extractions() -> None:
    """Remove the unpacked copies older builds of this sidecar left in the cache.

    The release build unpacks into <cache>/Chudware/sidecars/<name>/<build> (see
    packaging/windows/build_sidecars.ps1), so each update leaves the previous build's
    copy behind. A copy still in use by a running older process is skipped: on Windows
    the rename fails while any of its files is open.
    """
    if "__compiled__" not in globals():
        return
    own = Path(__file__).resolve().parent
    if own.parent.parent.name != "sidecars" or own.parent.parent.parent.name != "Chudware":
        return
    try:
        siblings = [p for p in own.parent.iterdir() if p.is_dir() and p != own]
    except OSError:
        return
    for stale in siblings:
        doomed = stale.with_name(f"{stale.name}.removing-{os.getpid()}")
        try:
            stale.rename(doomed)
        except OSError:
            continue
        shutil.rmtree(doomed, ignore_errors=True)


def main() -> None:
    _prune_stale_extractions()
    parser = argparse.ArgumentParser(description="Start a compiled Chudware service sidecar.")
    parser.add_argument("--module", required=True, choices=(
        "worker", "mcp", "services.reveng.gaussian_jobs", "services.vision.gaussian_pipeline",
        "services.sim.job_worker",
    ))
    args, remaining = parser.parse_known_args()
    if args.module == "services.reveng.gaussian_jobs":
        from services.reveng.gaussian_jobs import main as supervise

        supervise(remaining)
        return
    if args.module == "services.vision.gaussian_pipeline":
        from services.vision.gaussian_pipeline import main as reconstruct

        raise SystemExit(reconstruct(remaining))
    if args.module == "services.sim.job_worker":
        from services.sim.job_worker import main as run_job

        # job_worker.main takes a full argv (program name, then the job id), exactly as
        # ``python -m services.sim.job_worker <job_id>`` hands it sys.argv.
        raise SystemExit(run_job(["services.sim.job_worker", *remaining]))
    if remaining:
        parser.error("unrecognized arguments: " + " ".join(remaining))

    if args.module == "worker":
        from services.worker_main import serve

        serve()
        return

    from services.mcp.server import main as serve_mcp

    serve_mcp()


if __name__ == "__main__":
    main()
