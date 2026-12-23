#!/usr/bin/env python3
"""
Network driver pack for Windows, kept on the USB by Aether itself.

drivers.json lists official Wi-Fi/LAN packages (Microsoft Update Catalog) with
their size and SHA-256.  While a laptop is online, Aether downloads the missing
ones in the background from Microsoft's own server to:

    <USB>/Drivers/*.cab                 the packages (about 62 MB in total)
    <USB>/Drivers/drivers.json          the list
    <USB>/Drivers/install_drivers.ps1   installs only what a laptop is missing
    <USB>/Install-Drivers.cmd           double-click in Windows

It also adds one first-logon step to <USB>/ventoy/autounattend-win11.xml, so a
fresh Windows gets its Wi-Fi/LAN driver by itself.  No new ISO is needed.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import urllib.request
import xml.dom.minidom
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

URL_PREFIX = "https://catalog.s.download.windowsupdate.com/"
FREE_MARGIN = 300 * 1024 * 1024
UA = "Aether-Updater"
STEP_MARK = "install_drivers.ps1"
STEP = """
        <SynchronousCommand wcm:action="add">
          <Order>2</Order>
          <Description>PRIZERO: install missing network drivers from the USB</Description>
          <CommandLine>powershell -NoProfile -ExecutionPolicy Bypass -Command "foreach($d in (Get-PSDrive -PSProvider FileSystem)){$f=Join-Path $d.Root 'Drivers\\install_drivers.ps1'; if(Test-Path $f){&amp; $f -FromSetup; break}}"</CommandLine>
        </SynchronousCommand>"""


def usb_root(data_dir: Path) -> Optional[Path]:
    """The Ventoy data partition, or None when reports are not on our USB."""
    base = Path(data_dir)
    if base.name == "Aether_Reports":
        base = base.parent
    return base if (base / "ventoy").is_dir() else None


def load_list(path: Path) -> List[Dict[str, Any]]:
    out = []
    for p in json.loads(path.read_text(encoding="utf-8"))["packages"]:
        if (not re.match(r"^[a-z0-9-]+\.cab$", str(p["file"])) or not str(p["url"]).startswith(URL_PREFIX)
                or not re.match(r"^[0-9a-f]{64}$", str(p["sha256"])) or not 0 < int(p["size"]) < 60_000_000):
            raise ValueError(f"bad driver entry: {p.get('file')}")
        out.append(p)
    return out


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def _put(dst: Path, data: bytes) -> bool:
    if dst.is_file() and dst.read_bytes() == data:
        return False
    tmp = dst.with_name(dst.name + ".new")
    tmp.write_bytes(data)
    os.replace(tmp, dst)
    return True


def add_setup_step(xml_path: Path) -> bool:
    """Add the driver step after Order 1.  Anything unexpected: leave the file alone."""
    if not xml_path.is_file():
        return False
    raw = xml_path.read_bytes()
    text = raw.decode("utf-8")
    if STEP_MARK in text:
        return False
    block = re.search(r"<FirstLogonCommands>(.*?)</FirstLogonCommands>", text, re.S)
    if not block or block.group(1).count("<SynchronousCommand") != 1:
        return False
    end = block.start(1) + block.group(1).index("</SynchronousCommand>") + len("</SynchronousCommand>")
    step = STEP.replace("\n", "\r\n") if "\r\n" in text else STEP
    new = (text[:end] + step + text[end:]).encode("utf-8")
    xml.dom.minidom.parseString(new)
    return _put(xml_path, new)


def _download(p: Dict[str, Any], dst: Path, timeout: float) -> None:
    part = dst.with_name(dst.name + ".part")
    have = part.stat().st_size if part.is_file() else 0
    if have >= p["size"]:
        part.unlink()
        have = 0
    head = {"User-Agent": UA}
    if have:
        head["Range"] = f"bytes={have}-"
    with urllib.request.urlopen(urllib.request.Request(p["url"], headers=head), timeout=timeout) as r:
        resume = have > 0 and r.status == 206
        done = have if resume else 0
        with open(part, "ab" if resume else "wb") as f:
            while True:
                b = r.read(1 << 18)
                if not b:
                    break
                done += len(b)
                if done > p["size"]:
                    break
                f.write(b)
            f.flush()
            os.fsync(f.fileno())
    if done < p["size"]:
        raise OSError(f"{dst.name}: connection cut at {done} of {p['size']}")
    if done != p["size"] or _sha(part) != p["sha256"]:
        part.unlink()
        raise ValueError(f"{dst.name}: sha256 mismatch")
    os.replace(part, dst)


def install_files(app_dir: Path, root: Path) -> bool:
    """Scripts, list and the Windows setup step (works offline)."""
    app, drv = Path(app_dir), root / "Drivers"
    load_list(app / "drivers.json")
    drv.mkdir(exist_ok=True)
    changed = _put(drv / "drivers.json", (app / "drivers.json").read_bytes())
    changed |= _put(drv / STEP_MARK, (app / STEP_MARK).read_bytes())
    changed |= _put(root / "Install-Drivers.cmd", (app / "Install-Drivers.cmd").read_bytes())
    changed |= add_setup_step(root / "ventoy" / "autounattend-win11.xml")
    return changed


def missing(root: Path) -> List[Dict[str, Any]]:
    drv = root / "Drivers"
    return [p for p in load_list(drv / "drivers.json")
            if not (drv / p["file"]).is_file() or (drv / p["file"]).stat().st_size != p["size"]]


def download_missing(root: Path, timeout: float = 30.0, log: Optional[Callable[..., None]] = None) -> int:
    """Returns how many packages were downloaded; raises OSError while offline (call again to resume)."""
    log = log or (lambda *a, **k: None)
    todo = missing(root)
    need = sum(int(p["size"]) for p in todo)
    if todo and shutil.disk_usage(root).free < need + FREE_MARGIN:
        raise ValueError(f"USB is full: {need // 1000000} MB needed for drivers")
    bad = []
    for p in todo:
        try:
            _download(p, root / "Drivers" / p["file"], timeout)
            log("driver_downloaded", file=p["file"], mb=round(p["size"] / 1e6, 1))
        except ValueError as exc:  # one bad file must not stop the others
            bad.append(str(exc))
    if bad:
        raise ValueError("; ".join(bad))
    return len(todo)
