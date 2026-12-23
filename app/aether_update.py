#!/usr/bin/env python3
"""
Aether online app update.

The ISO carries a copy of the app in /opt/aether.  When the laptop is online,
Aether asks GitHub for the latest release's app-version.json and, if it is
newer than the running app, downloads the small app bundle
(aether-app.tar.gz, Python files only), checks its SHA-256, test-compiles it
and unpacks it on the USB data partition:

    <USB>/aether-app/<version>/   the files
    <USB>/aether-app/current      the version to start next time
    <USB>/aether-app/bad.txt      versions that crashed at start (never used again)

The launcher (aether_launch.py) starts the newest good copy at the next boot
and falls back to the ISO copy if the update fails to start.  Drivers and
system packages still need a new ISO: raise app/MIN_ISO, and Update-Aether.cmd on
Windows then fetches the ISO instead of the small bundle.
"""
from __future__ import annotations

import hashlib
import json
import os
import py_compile
import re
import shutil
import tarfile
import tempfile
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, Optional

REPO = "prizero666/aether-usb"
MANIFEST_URL = "https://github.com/{repo}/releases/latest/download/app-version.json"
ASSET_URL = "https://github.com/{repo}/releases/download/{version}/{file}"
REQUIRED = ("aether_diag.py", "aether_hw.py", "aether_qr.py", "VERSION")
MAX_BUNDLE = 10 * 1024 * 1024
UA = "Aether-Updater"


def parse_version(v: Any) -> int:
    """'v0.1.32' -> 32.  Anything unreadable is 0 (never newer)."""
    m = re.match(r"^v?0\.1\.(\d+)$", str(v or "").strip())
    return int(m.group(1)) if m else 0


def read_version(folder: Path) -> str:
    try:
        return (folder / "VERSION").read_text(encoding="utf-8").strip()
    except Exception:
        return ""


def updates_root(data_dir: Path) -> Path:
    base = Path(data_dir)
    if base.name == "Aether_Reports":
        base = base.parent
    return base / "aether-app"


def bad_versions(root: Path) -> set:
    try:
        return {l.strip() for l in (root / "bad.txt").read_text(encoding="utf-8").splitlines() if l.strip()}
    except Exception:
        return set()


def _get(url: str, timeout: float, limit: int) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read(limit + 1)
    if len(data) > limit:
        raise ValueError("download too large")
    return data


def _safe_extract(tar_bytes: bytes, dest: Path) -> None:
    with tempfile.NamedTemporaryFile(delete=False) as tf:
        tf.write(tar_bytes)
        tmp = tf.name
    try:
        with tarfile.open(tmp, "r:gz") as tar:
            for m in tar.getmembers():
                name = m.name
                if not m.isfile() or "/" in name.strip("./") or name.startswith("/") or ".." in name:
                    raise ValueError(f"unexpected entry in bundle: {name}")
                if not re.match(r"^[A-Za-z0-9_.-]+$", Path(name).name):
                    raise ValueError(f"bad file name in bundle: {name}")
                f = tar.extractfile(m)
                if f is None:
                    continue
                (dest / Path(name).name).write_bytes(f.read())
    finally:
        os.unlink(tmp)


def check_and_download(data_dir: Path, running_version: str, iso_version: str = "",
                       repo: str = REPO, timeout: float = 20.0,
                       log: Optional[Callable[..., None]] = None) -> Dict[str, Any]:
    """Returns {'status': 'up_to_date'|'ready'|'skipped', ...}; raises on network errors."""
    log = log or (lambda *a, **k: None)
    root = updates_root(data_dir)
    manifest = json.loads(_get(MANIFEST_URL.format(repo=repo), timeout, 64 * 1024).decode("utf-8"))
    latest = str(manifest.get("version") or "")
    have = max(parse_version(running_version), parse_version(read_version(root / (_current(root) or "_"))))
    if parse_version(latest) <= have:
        return {"status": "up_to_date", "latest": latest}
    if latest in bad_versions(root):
        return {"status": "skipped", "latest": latest, "reason": "marked bad"}
    min_iso = str(manifest.get("min_iso") or "")
    if min_iso and iso_version and parse_version(iso_version) < parse_version(min_iso):
        return {"status": "skipped", "latest": latest, "reason": f"needs ISO {min_iso}"}

    file = str(manifest.get("file") or "aether-app.tar.gz")
    want = str(manifest.get("sha256") or "").lower()
    if not re.match(r"^[0-9a-f]{64}$", want) or not re.match(r"^[A-Za-z0-9_.-]+$", file):
        raise ValueError("bad manifest")
    blob = _get(ASSET_URL.format(repo=repo, version=latest, file=file), timeout * 3, MAX_BUNDLE)
    got = hashlib.sha256(blob).hexdigest()
    if got != want:
        raise ValueError(f"sha256 mismatch ({got[:12]} != {want[:12]})")

    root.mkdir(parents=True, exist_ok=True)
    stage = root / f".{latest}.tmp"
    final = root / latest
    shutil.rmtree(stage, ignore_errors=True)
    stage.mkdir(parents=True)
    try:
        _safe_extract(blob, stage)
        for req in REQUIRED:
            if not (stage / req).is_file():
                raise ValueError(f"bundle missing {req}")
        if read_version(stage) != latest:
            raise ValueError("bundle VERSION does not match the release")
        for py in stage.glob("*.py"):
            py_compile.compile(str(py), cfile=str(Path(tempfile.gettempdir()) / (py.name + "c")), doraise=True)
        shutil.rmtree(final, ignore_errors=True)
        stage.rename(final)
    except Exception:
        shutil.rmtree(stage, ignore_errors=True)
        raise
    _write_current(root, latest)
    _prune(root, keep={latest, running_version})
    log("app_update_ready", version=latest, sha256=got[:16])
    return {"status": "ready", "latest": latest}


def refresh_windows_tool(app_dir: Path, data_dir: Path) -> bool:
    """Replace the USB's update_aether.ps1 with the copy in this update (old ones fetch the whole ISO)."""
    src = Path(app_dir) / "update_aether.ps1"
    dst = updates_root(data_dir).parent / "update_aether.ps1"
    if not src.is_file() or not dst.is_file():
        return False
    new = src.read_bytes()
    if new == dst.read_bytes():
        return False
    tmp = dst.with_name(dst.name + ".new")
    tmp.write_bytes(new)
    os.replace(tmp, dst)
    return True


def _current(root: Path) -> str:
    try:
        return (root / "current").read_text(encoding="utf-8").strip()
    except Exception:
        return ""


def _write_current(root: Path, version: str) -> None:
    tmp = root / "current.tmp"
    tmp.write_text(version + "\n", encoding="utf-8")
    os.replace(tmp, root / "current")


def _prune(root: Path, keep: set) -> None:
    try:
        for d in root.iterdir():
            if d.is_dir() and d.name not in keep:
                shutil.rmtree(d, ignore_errors=True)
    except Exception:
        pass
