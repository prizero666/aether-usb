"""Test results kept on the USB while the technician is still working.

Field ask 23/12: a laptop often needs a BIOS change in the middle of the test.
Each finished test is written straight away under the laptop's serial number,
so after the restart only the missing tests are left to do.
"""
from __future__ import annotations

import errno
import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

KEEP = ("Passed", "Failed")
NO_SERIAL = {"", "N/A", "NA", "NONE", "UNKNOWN", "DEFAULT STRING", "TO BE FILLED BY O.E.M.",
             "SYSTEM SERIAL NUMBER", "0", "INVALID", "NOT SPECIFIED"}


def _file(folder: Path, specs: Dict[str, Any]) -> Optional[Path]:
    serial = str((specs.get("device") or {}).get("serial") or "").strip().upper()
    if serial in NO_SERIAL:
        return None  # two laptops without a serial must never share results
    return Path(folder) / "progress" / (re.sub(r"[^A-Z0-9_-]+", "_", serial)[:60] + ".json")


def _parts(specs: Dict[str, Any]) -> Dict[str, List[str]]:
    """What the disk and battery results belong to: another part = test it again."""
    disks = (specs.get("storage") or {}).get("disks") or []
    bats = (specs.get("battery") or {}).get("batteries") or []
    return {"Storage": sorted(f"{d.get('serial')}|{d.get('model')}|{d.get('size')}" for d in disks),
            "Battery": sorted(f"{b.get('serial')}|{b.get('design_wh')}" for b in bats)}


LOST = {errno.EIO, errno.ENODEV, errno.ENXIO, errno.ESHUTDOWN, errno.EROFS, errno.ENOTCONN, errno.ESTALE}


def usb_lost(folder: Path) -> bool:
    """True when the USB stopped answering (pulled out, loose, or a bad port).

    A real write is needed: after a disconnect Linux still lists cached files.
    A full USB or any other problem is not a lost USB."""
    probe = Path(folder) / ".alive"
    try:
        with open(probe, "w", encoding="utf-8") as fh:
            fh.write(datetime.now().isoformat())
            fh.flush()
            os.fsync(fh.fileno())
        return False
    except OSError as e:
        return e.errno in LOST


def save(folder: Path, specs: Dict[str, Any], results: Dict[str, str], notes: Dict[str, str],
         exterior: str = "", exterior_note: str = "") -> bool:
    path = _file(folder, specs)
    done = {k: v for k, v in results.items() if v in KEEP}
    if path is None or not (done or exterior):
        return False
    data = {"v": 1, "model": str((specs.get("device") or {}).get("model") or ""),
            "saved_at": datetime.now().strftime("%Y-%m-%d %H:%M"), "results": done,
            "notes": {k: v for k, v in notes.items() if k in done or k == "Exterior"},
            "exterior": exterior, "exterior_note": exterior_note, "parts": _parts(specs)}
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)
    return True


def load(folder: Path, specs: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    path = _file(folder, specs)
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path else None
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("model") != str((specs.get("device") or {}).get("model") or ""):
        return None
    results = {k: v for k, v in (data.get("results") or {}).items() if v in KEEP}
    now, then = _parts(specs), data.get("parts") or {}
    for key in ("Storage", "Battery"):
        if key in results and now[key] != then.get(key):
            results.pop(key)
    if not results and not data.get("exterior"):
        return None
    data["results"] = results
    data["notes"] = {k: v for k, v in (data.get("notes") or {}).items() if k in results or k == "Exterior"}
    return data


def clear(folder: Path, specs: Dict[str, Any]) -> None:
    path = _file(folder, specs)
    try:
        if path:
            path.unlink()
    except OSError:
        pass
