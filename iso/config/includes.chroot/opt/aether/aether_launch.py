#!/usr/bin/env python3
"""
Aether launcher: start the newest good copy of the app.

  /opt/aether                 the copy inside the ISO (always works)
  <USB>/aether-app/<version>  an online update (aether_update.py)

The update is used only when it is newer than the ISO copy, not marked bad,
and complete.  If it exits with an error within START_GRACE seconds it is
written to <USB>/aether-app/bad.txt and the ISO copy starts instead, so a bad
update can never leave the laptop on a black screen.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

BAKED = Path("/opt/aether")
START_GRACE = 90
sys.path.insert(0, str(BAKED))

try:
    import aether_update as up  # type: ignore
except Exception:  # pragma: no cover - the ISO always has it
    up = None  # type: ignore


def blackbox(data_dir: Path, event: str, **fields) -> None:
    try:
        rep = data_dir / "Aether_Reports" if data_dir.name != "Aether_Reports" else data_dir
        rep.mkdir(parents=True, exist_ok=True)
        rec = {"t": time.strftime("%Y-%m-%dT%H:%M:%S"), "event": event, **fields}
        with open(rep / "blackbox.jsonl", "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass


def data_dir() -> Path:
    run_file = Path("/run/aether/data_dir")
    for _ in range(20):  # aether-data.service mounts the USB at boot
        if run_file.exists():
            break
        time.sleep(0.5)
    try:
        return Path(run_file.read_text(encoding="utf-8").strip() or "/root/Aether_Reports")
    except Exception:
        return Path("/root/Aether_Reports")


def pick(data: Path):
    baked_v = up.read_version(BAKED) if up else ""
    if not up:
        return BAKED, baked_v, False
    root = up.updates_root(data)
    cur = up._current(root)
    cand = root / cur if cur else None
    if (cand and cand.is_dir() and cur not in up.bad_versions(root)
            and up.read_version(cand) == cur
            and all((cand / f).is_file() for f in up.REQUIRED)
            and up.parse_version(cur) > up.parse_version(baked_v)):
        return cand, cur, True
    return BAKED, baked_v, False


def run(folder: Path, version: str, iso_version: str) -> int:
    env = dict(os.environ, AETHER_APP_DIR=str(folder), AETHER_APP_VERSION=version,
               AETHER_ISO_VERSION=iso_version)
    return subprocess.call([sys.executable, str(folder / "aether_diag.py")], env=env)


def main() -> int:
    data = data_dir()
    iso_v = up.read_version(BAKED) if up else ""
    folder, version, is_update = pick(data)
    blackbox(data, "launch", app=version, iso=iso_v, from_update=is_update)
    t0 = time.monotonic()
    rc = run(folder, version, iso_v)
    if is_update and rc != 0 and time.monotonic() - t0 < START_GRACE:
        root = up.updates_root(data)
        try:
            with open(root / "bad.txt", "a", encoding="utf-8") as fh:
                fh.write(version + "\n")
        except Exception:
            pass
        blackbox(data, "update_failed_fallback", app=version, rc=rc)
        rc = run(BAKED, iso_v, iso_v)
    return rc


if __name__ == "__main__":
    sys.exit(main())
