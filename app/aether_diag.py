#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
AETHER DIAGNOSTICS 2.0  -  PRIZERO laptop intake station
========================================================

A dependency-light, bootable-Linux friendly hardware intake app.

What it does
------------
1. Reads the real hardware (DMI, CPU, RAM, NVMe/SATA SMART, EDID panel,
   battery, TPM, Secure Boot, Windows OEM key, radios, camera, USB).
2. Runs guided interactive tests (screen, keyboard, touchpad, audio, camera,
   Wi-Fi, Bluetooth, USB, battery/charger).
3. Produces a JSON + HTML report and a QR code that a phone / intake system
   can scan to pre-fill a product or repair ticket.
4. Optionally POSTs the report to an HTTP endpoint (your store system).
5. Can be run headless with --scan or --demo for testing.

Run on the live USB:
    python3 /opt/aether/aether_diag.py

Useful flags:
    --scan          print hardware JSON and exit
    --demo          generate a sample report + QR (no hardware needed)
    --no-gui        with --demo / --scan
    --config PATH   use a specific aether_config.json
    --reset         ignore the saved "already completed" state (always on)

The app is intentionally written for Python 3.9+ and Tk 8.6, with no
third-party Python packages.  It is designed to run as root on the live USB.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import queue
import re
import shutil
import tempfile
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
import wave
import zlib
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import tkinter as tk
from tkinter import ttk, font

try:
    import aether_hw as hw
    import aether_boot as aboot
    import aether_progress as aprog
except Exception:  # allows running from a different cwd
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import aether_hw as hw  # type: ignore
    import aether_boot as aboot  # type: ignore
    import aether_progress as aprog  # type: ignore

try:
    import aether_qr as aqr
except Exception:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import aether_qr as aqr  # type: ignore

APP_NAME = "AETHER DIAGNOSTICS"
def _read_app_version() -> str:
    for d in (os.environ.get("AETHER_APP_DIR"), str(Path(__file__).resolve().parent)):
        try:
            v = (Path(d) / "VERSION").read_text(encoding="utf-8").strip() if d else ""
            if v:
                return v
        except Exception:
            pass
    return "dev"


APP_VERSION = _read_app_version()
STORE_NAME = "PRIZERO ELECTRONICS"
BRAND = "#F97316"
BG = "#0B1220"
BG2 = "#111C2E"
BG3 = "#1B2A44"
TEXT = "#E5E7EB"
MUTED = "#94A3B8"
GREEN = "#22C55E"
RED = "#EF4444"
YELLOW = "#F59E0B"
BLUE = "#38BDF8"
FONT = "DejaVu Sans"

STEP_ORDER = [
    ("LCD", "LCD / Screen", True),
    ("Keyboard", "Keyboard", True),
    ("Touchpad", "Touchpad", True),
    ("Speakers", "Speakers", False),
    ("Microphone", "Microphone", False),
    ("Webcam", "Webcam", False),
    ("FaceIR", "Face / IR camera", False),
    ("Fingerprint", "Fingerprint reader", False),
    ("Touchscreen", "Touchscreen", False),
    ("Wi-Fi", "Wi-Fi", False),
    ("Bluetooth", "Bluetooth", False),
    ("USB", "USB ports", False),
    ("Storage", "Hard disk health", True),
    ("Battery", "Battery & Charger", True),
    ("Exterior", "Outside condition", True),
]

DEFAULT_CONFIG: Dict[str, Any] = {
    "store_name": STORE_NAME,
    "technician": "",
    "api_url": "",
    "api_token": "",
    "qr_base_url": "",
    "upload_enabled": False,
    "auto_start": True,
    "fullscreen": True,
    "currency": "EGP",
    "min_battery_health": 70,
    "require_webcam": False,
    "require_bluetooth": False,
    "include_windows_key": True,
    "qr_ecc": "M",
    "max_qr_version": 24,
    "data_dir": "",
    "report_lang": "both",
    "windows_label": "Windows 11",
    "reboot_command": "systemctl reboot",
    "notes": "",
    # Store Wi-Fi: Aether joins it at start so the report uploads by itself.
    "wifi_ssid": "",
    "wifi_password": "",
    # Online app update from the GitHub release (aether_update.py).
    "auto_update": True,
    # Windows network drivers kept on the USB (aether_drivers.py).
    "driver_pack": True,
}



def gpu_rows(gpu: Dict[str, Any]) -> List[Tuple[str, str, str]]:
    """One row per card, like Task Manager: (Arabic label, English label, text)."""
    cards = (gpu or {}).get("cards") or []
    if not cards:
        return [("كرت الشاشة", "GPU", (gpu or {}).get("summary") or "")]
    rows = []
    for c in cards:
        if not c.get("vendor"):
            rows.append(("كرت الشاشة", "GPU", c.get("name") or ""))
        elif c.get("kind") == "integrated":
            rows.append(("كرت الشاشة (داخلي)", "GPU (integrated)", f'{c.get("name")} — shared memory'))
        else:
            mem = c.get("memory") or "memory unknown"
            if c.get("confirm"):
                mem += " (confirm)"
            rows.append(("كرت الشاشة (خارجي)", "GPU (dedicated)", f'{c.get("name")} — {mem}'))
    return rows

def wifi_autoconnect(cfg: Dict[str, Any]) -> None:
    ssid = str(cfg.get("wifi_ssid") or "").strip()
    if not ssid or not which("nmcli"):
        return

    def worker() -> None:
        run_cmd(["rfkill", "unblock", "wifi"], timeout=5)
        run_cmd(["nmcli", "radio", "wifi", "on"], timeout=5)
        out = ""
        for attempt in range(24):  # the card can take minutes to come up after boot (L340: ~3 min)
            time.sleep(10)
            run_cmd(["nmcli", "dev", "wifi", "rescan"], timeout=8)
            cmd = ["nmcli", "--wait", "25", "dev", "wifi", "connect", ssid]
            pw = str(cfg.get("wifi_password") or "")
            if pw:
                cmd += ["password", pw]
            out = run_cmd(cmd, timeout=35)
            if "successfully" in out.lower():
                bb("wifi_autoconnect", ok=True, attempt=attempt + 1)
                return
        bb("wifi_autoconnect", ok=False, error=out[-300:])
    threading.Thread(target=worker, daemon=True).start()


def wifi_connect_once(cfg: Dict[str, Any]) -> bool:
    ssid = str(cfg.get("wifi_ssid") or "").strip()
    if not ssid or not which("nmcli"):
        return False
    run_cmd(["nmcli", "radio", "wifi", "on"], timeout=5)
    run_cmd(["nmcli", "dev", "wifi", "rescan"], timeout=8)
    cmd = ["nmcli", "--wait", "25", "dev", "wifi", "connect", ssid]
    pw = str(cfg.get("wifi_password") or "")
    if pw:
        cmd += ["password", pw]
    out = run_cmd(cmd, timeout=35)
    ok = "successfully" in out.lower()
    bb("wifi_reconnect", ok=ok, error="" if ok else out[-200:])
    return ok


# ---------------------------------------------------------------------------
# generic helpers
# ---------------------------------------------------------------------------

def is_linux() -> bool:
    return sys.platform.startswith("linux")


def is_root() -> bool:
    try:
        return os.geteuid() == 0
    except Exception:
        return False


def now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def safe_name(s: str, fallback: str = "UNKNOWN") -> str:
    s = re.sub(r"[^A-Za-z0-9._-]+", "_", (s or "").strip())
    return s.strip("_") or fallback


def fmt_size(n: Optional[int]) -> str:
    return hw.human_bytes(n)


def run_cmd(args: Any, timeout: float = 10.0) -> str:
    return hw.run(args, timeout=timeout)


def which(name: str) -> bool:
    return shutil.which(name) is not None


# ---------------------------------------------------------------------------
# config + data directory
# ---------------------------------------------------------------------------

def script_dir() -> Path:
    return Path(__file__).resolve().parent


def load_config(explicit: Optional[str] = None) -> Dict[str, Any]:
    cfg = dict(DEFAULT_CONFIG)
    candidates: List[Path] = []
    if explicit:
        candidates.append(Path(explicit))
    env = os.environ.get("AETHER_CONFIG")
    if env:
        candidates.append(Path(env))
    candidates += [
        Path("/mnt/aether-data/aether_config.json"),
        Path("/run/aether/aether_config.json"),
        Path("/opt/aether/aether_config.json"),
        script_dir() / "aether_config.json",
        Path.home() / "aether_config.json",
    ]
    seen = set()
    for p in candidates:
        try:
            key = str(p.resolve())
        except Exception:
            key = str(p)
        if key in seen:
            continue
        seen.add(key)
        if p.is_file():
            try:
                # utf-8-sig tolerates a BOM added by Windows Notepad.
                data = json.loads(p.read_text(encoding="utf-8-sig"))
                if isinstance(data, dict):
                    cfg.update(data)
                    cfg["_config_path"] = str(p)
                    break
            except Exception:
                pass
    return cfg


def _writable_dir(p: Path) -> bool:
    try:
        p.mkdir(parents=True, exist_ok=True)
        test = p / ".aether_write_test"
        test.write_text("ok", encoding="utf-8")
        test.unlink(missing_ok=True)
        return True
    except Exception:
        return False


def find_data_dir(cfg: Dict[str, Any]) -> Path:
    """Find a persistent, writable place for reports (prefer the USB)."""
    candidates: List[Path] = []
    if cfg.get("data_dir"):
        candidates.append(Path(str(cfg["data_dir"])))
    try:
        run_file = Path("/run/aether/data_dir")
        if run_file.is_file():
            p = Path(run_file.read_text().strip())
            if p:
                candidates.append(p)
    except Exception:
        pass
    # Only treat these as persistent if they are actual mount points.  The
    # live system creates /mnt/aether-data as a plain directory even when no
    # USB data partition was found; writing there would lose reports on reboot.
    for p in (Path("/mnt/aether-data"), Path("/media/aether"), Path("/run/media/aether")):
        try:
            if os.path.ismount(p):
                candidates.append(p)
        except Exception:
            pass
    # Ventoy / labels
    for label in ("Ventoy", "AETHER-DATA", "AETHER", "PZ-DATA"):
        for base in (Path("/mnt") / label, Path("/media") / label):
            try:
                if os.path.ismount(base):
                    candidates.append(base)
            except Exception:
                pass
    # Common auto-mount roots, one or two levels deep.
    for root in (Path("/media"), Path("/run/media")):
        if root.is_dir():
            try:
                for child in sorted(root.iterdir()):
                    if child.is_dir():
                        candidates.append(child)
                        try:
                            for sub in sorted(child.iterdir()):
                                if sub.is_dir():
                                    candidates.append(sub)
                        except Exception:
                            pass
            except Exception:
                pass

    for base in candidates:
        report_dir = base / "Aether_Reports" if base.name != "Aether_Reports" else base
        if _writable_dir(report_dir):
            return report_dir

    fallback = Path.home() / "Aether_Reports"
    fallback.mkdir(parents=True, exist_ok=True)
    return fallback


# ---------------------------------------------------------------------------
# report / QR / upload
# ---------------------------------------------------------------------------

def grade_from_score(score: int) -> str:
    return "A" if score >= 90 else "B" if score >= 78 else "C" if score >= 65 else "D" if score >= 50 else "F"


def condition_from_grade(grade: str) -> str:
    return {"A": "used", "B": "used", "C": "used", "D": "for_parts", "F": "for_parts"}.get(grade, "used")


def compute_score(specs: Dict[str, Any], results: Dict[str, str]) -> Tuple[int, List[str]]:
    score = 100
    notes: List[str] = []
    required = {k for k, _, req in STEP_ORDER if req}

    for name, res in results.items():
        if res == "Failed":
            if name in required:
                score -= 20
                notes.append(f"{name} failed")
            else:
                score -= 6
                notes.append(f"{name} failed")
        elif res in ("Skipped", "Error"):
            score -= 2 if name not in required else 4
            notes.append(f"{name} {res.lower()}")

    bat = specs.get("battery", {}) or {}
    health = bat.get("health_percent")
    if health is not None:
        if health < 50:
            score -= 25
            notes.append(f"Battery health {health}%")
        elif health < 60:
            score -= 18
            notes.append(f"Battery health {health}%")
        elif health < 70:
            score -= 10
            notes.append(f"Battery health {health}%")
        elif health < 80:
            score -= 4
            notes.append(f"Battery health {health}%")

    storage = specs.get("storage", {}) or {}
    if "disks" in storage and not storage.get("disks"):
        score -= 30
        why = storage.get("hidden_reason")
        if why == "RAID_RST":
            notes.append("No disk visible: BIOS storage mode is RAID On (Intel RST). "
                         "Switch SATA/NVMe Operation to AHCI for the test, then set it back")
        elif why == "VMD":
            notes.append("No disk visible: Intel VMD is on in BIOS. Turn VMD off for the test, then back on")
        else:
            notes.append("No internal disk found (removed, dead, or hidden by RAID/RST in BIOS)")
    elif storage.get("health") == "Failed":
        score -= 30
        notes.append("SMART health failed")
    elif storage.get("health") == "Warning":
        score -= 8
        why = "; ".join(w for d in (storage.get("disks") or []) for w in ((d.get("smart") or {}).get("warnings") or []))
        notes.append("SMART warning" + (f" — {why} (disk weakening, plan a replacement)" if why else ""))

    life = storage.get("life_percent")
    if isinstance(life, int) and life < 50:
        score -= 5 if life >= 20 else 12
        notes.append(f"SSD life left {life}% (wear)")

    score = max(0, min(100, score))
    return score, notes


def verdict_from(score: int, results: Dict[str, str]) -> str:
    critical_fail = any(results.get(k) == "Failed" for k in ("LCD", "Keyboard", "Storage"))
    if critical_fail or score < 45:
        return "PARTS / REPAIR"
    if score < 68:
        return "NEEDS REPAIR"
    if any(results.get(k) == "Failed" for k in ("Touchpad", "Battery")):
        return "NEEDS REPAIR"
    return "READY FOR SALE"


def make_report(specs: Dict[str, Any], results: Dict[str, str], cfg: Dict[str, Any],
                notes: str = "", report_id: Optional[str] = None,
                exterior: str = "") -> Dict[str, Any]:
    serial = str(specs.get("device", {}).get("serial") or "UNKNOWN")
    rid = report_id or f"AETH-{datetime.now().strftime('%Y%m%d-%H%M%S')}-{safe_name(serial[-6:])}"
    score, reasons = compute_score(specs, results)
    grade = grade_from_score(score)
    verdict = verdict_from(score, results)
    st = specs.get("storage", {}) or {}
    if verdict == "READY FOR SALE" and (st.get("health") == "Failed" or ("disks" in st and not st.get("disks"))):
        verdict = "NEEDS REPAIR"
    report = {
        "schema": "aether.intake.v1",
        "app": {"name": APP_NAME, "version": APP_VERSION},
        "id": rid,
        "created_at": now_iso(),
        "store": cfg.get("store_name", STORE_NAME),
        "technician": cfg.get("technician", ""),
        "notes": notes or cfg.get("notes", ""),
        "device": specs.get("device", {}),
        "specs": {
            "cpu": specs.get("cpu", {}),
            "ram": specs.get("ram", {}),
            "storage": specs.get("storage", {}),
            "gpu": specs.get("gpu", {}),
            "screen": specs.get("screen", {}),
            "battery": specs.get("battery", {}),
            "security": specs.get("security", {}),
            "inputs": specs.get("inputs", {}),
            "radios": specs.get("radios", {}),
            "audio": specs.get("audio", {}),
            "usb": specs.get("usb", []),
        },
        "tests": results,
        "score": score,
        "grade": grade,
        # A / B / C chosen by the technician after looking at the outside of the laptop.
        "exterior_grade": exterior or None,
        "verdict": verdict,
        "reasons": reasons,
        "title": specs.get("title", ""),
        # Ready-to-use fields for a PRIZERO-style product draft / repair ticket.
        "prizero": {
            "title": specs.get("title", ""),
            "brand": specs.get("device", {}).get("brand", ""),
            "serial": serial,
            "cpu": specs.get("cpu", {}).get("model", ""),
            "ram": specs.get("ram", {}).get("summary", ""),
            "storage": specs.get("storage", {}).get("summary", ""),
            "gpu": specs.get("gpu", {}).get("summary", ""),
            "screen": specs.get("screen", {}).get("summary", ""),
            "battery": specs.get("battery", {}).get("summary", ""),
            "condition": condition_from_grade(grade),
            "grade": grade,
            "score": score,
            "verdict": verdict,
        },
    }
    if not cfg.get("include_windows_key", True):
        report["specs"]["security"]["windows_oem_key"] = ""
    return report


QR_TEST_CODES = {"LCD": "lcd", "Keyboard": "kb", "Touchpad": "tp", "Speakers": "spk", "Microphone": "mic",
                 "Webcam": "cam", "FaceIR": "ir", "Fingerprint": "fp", "Touchscreen": "ts",
                 "Wi-Fi": "wifi", "Bluetooth": "bt", "USB": "usb", "Storage": "hdd", "Battery": "bat"}


def compact_qr_payload(report: Dict[str, Any], cfg: Dict[str, Any]) -> str:
    d = report.get("device", {})
    s = report.get("specs", {})
    payload = {
        "v": 1,
        "id": report.get("id"),
        "sn": d.get("serial"),
        "brand": d.get("brand"),
        "model": d.get("model"),
        "cpu": s.get("cpu", {}).get("model"),
        "gen": s.get("cpu", {}).get("generation"),
        "ram": s.get("ram", {}).get("summary"),
        "ssd": s.get("storage", {}).get("summary"),
        "gpu": s.get("gpu", {}).get("summary"),
        "screen": s.get("screen", {}).get("summary"),
        "bat": s.get("battery", {}).get("health_percent"),
        "dlife": s.get("storage", {}).get("life_percent"),
        "dhealth": s.get("storage", {}).get("health"),
        "grade": report.get("grade"),
        "ext": report.get("exterior_grade") or None,
        "score": report.get("score"),
        "verdict": report.get("verdict"),
        # Test results ride in the QR too, so the intake system gets them even
        # when the laptop has no internet to upload (field test 9/12).
        "t": {QR_TEST_CODES.get(k, k): (str(v)[:1] or "?") for k, v in (report.get("tests") or {}).items()},
        "disk": s.get("storage", {}).get("hidden_reason") or None,
        "bfull": (s.get("battery", {}).get("batteries") or [{}])[0].get("full_wh"),
        "bdes": (s.get("battery", {}).get("batteries") or [{}])[0].get("design_wh"),
        "bcyc": (s.get("battery", {}).get("batteries") or [{}])[0].get("cycle_count") or None,
        "kbl": s.get("inputs", {}).get("keyboard_backlight"),
        # short notes only: a long one would push the QR past the size a phone can read
        "tn": {k: str(v)[:70] for k, v in (report.get("test_notes") or {}).items()} or None,
        "fpr": s.get("inputs", {}).get("fingerprint") or None,
        "irc": s.get("radios", {}).get("ir_camera") or None,
        "touch": s.get("inputs", {}).get("touchscreen"),
    }
    payload = {k: v for k, v in payload.items() if v not in (None, "", {})}
    js = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
    base = str(cfg.get("qr_base_url") or "").strip()
    if base:
        blob = base64.urlsafe_b64encode(zlib.compress(js.encode("utf-8"), 9)).decode("ascii").rstrip("=")
        sep = "&" if "?" in base else "?"
        return f"{base}{sep}d={blob}"
    return js


def count_qr_payload(specs: Dict[str, Any], cfg: Dict[str, Any]) -> str:
    """Stock count (24/12): who the laptop is and what is inside it, nothing else, so the
    QR stays small and quick to scan. Same field names as the report QR."""
    d, st = specs.get("device", {}) or {}, specs.get("storage", {}) or {}
    payload = {
        "v": 1, "k": "count", "at": now_iso(),
        "sn": d.get("serial"), "brand": d.get("brand"), "model": d.get("model"),
        "cpu": (specs.get("cpu", {}) or {}).get("model"),
        "ram": (specs.get("ram", {}) or {}).get("summary"),
        "ssd": st.get("summary"), "disk": st.get("hidden_reason") or None,
        "dlife": st.get("life_percent"), "dhealth": st.get("health"),
        "nodisk": 1 if "disks" in st and not st.get("disks") else None,
        "gpu": (specs.get("gpu", {}) or {}).get("summary"),
        "bat": (specs.get("battery", {}) or {}).get("health_percent"),
    }
    js = json.dumps({k: v for k, v in payload.items() if v not in (None, "", {})},
                    separators=(",", ":"), ensure_ascii=False)
    base = str(cfg.get("qr_base_url") or "").strip()
    if not base:
        return js
    blob = base64.urlsafe_b64encode(zlib.compress(js.encode("utf-8"), 9)).decode("ascii").rstrip("=")
    return f"{base}{'&' if '?' in base else '?'}d={blob}"


def make_qr_png(report: Dict[str, Any], cfg: Dict[str, Any], path: Path) -> Tuple[Path, str, int]:
    payload = compact_qr_payload(report, cfg)
    ecc = str(cfg.get("qr_ecc", "M")).upper()
    matrix, version = aqr.make_qr(payload, ecc=ecc)
    maxv = int(cfg.get("max_qr_version", 24) or 24)
    if version > maxv:
        # Keep the code easy to scan on a phone: drop everything except the
        # identity + grading fields.
        d = report.get("device", {}) or {}
        payload = json.dumps({
            "v": 1, "id": report.get("id"), "sn": d.get("serial"),
            "grade": report.get("grade"), "ext": report.get("exterior_grade"), "score": report.get("score"),
            "verdict": report.get("verdict"),
        }, separators=(",", ":"), ensure_ascii=False)
        matrix, version = aqr.make_qr(payload, ecc=ecc)
    # Fit the QR on the summary screen and keep it printable: 420-480 px.
    n = len(matrix)
    scale = max(3, min(10, 460 // (n + 8)))
    aqr.save_png(str(path), matrix, scale=scale, border=4)
    return path, payload, version


def html_escape(x: Any) -> str:
    return (str(x) .replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


def write_reports(report: Dict[str, Any], report_dir: Path, cfg: Dict[str, Any],
                  snapshot: Optional[Path] = None) -> Dict[str, Path]:
    report_dir.mkdir(parents=True, exist_ok=True)
    rid = safe_name(report.get("id", "report"))
    json_path = report_dir / f"{rid}.json"
    html_path = report_dir / f"{rid}.html"
    qr_path = report_dir / f"{rid}_qr.png"

    qr_file, payload, qr_version = make_qr_png(report, cfg, qr_path)
    report["qr"] = {"payload": payload, "version": qr_version, "file": str(qr_file)}
    json_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    qr_b64 = base64.b64encode(qr_file.read_bytes()).decode("ascii")
    snap_b64 = ""
    if snapshot and snapshot.is_file():
        try:
            snap_b64 = base64.b64encode(snapshot.read_bytes()).decode("ascii")
        except Exception:
            snap_b64 = ""

    s = report.get("specs", {})
    d = report.get("device", {})
    tests = report.get("tests", {})
    verdict = report.get("verdict", "")
    vcolor = GREEN if verdict == "READY FOR SALE" else (YELLOW if "REPAIR" in verdict else RED)
    score = report.get("score", 0)

    def row(label_ar: str, label_en: str, value: Any) -> str:
        if value in (None, "", "N/A", [], {}):
            value = "—"
        return (f"<tr><td class='k'><span class='ar'>{html_escape(label_ar)}</span>"
                f"<span class='en'>{html_escape(label_en)}</span></td>"
                f"<td class='v'>{html_escape(value)}</td></tr>")

    def tnum(x: Any, unit: str = "") -> str:
        return "—" if x is None else f"{x}{unit}"

    tests_html = []
    for k, v in tests.items():
        color = GREEN if v == "Passed" else (YELLOW if v == "Skipped" else MUTED if v == "Not present" else RED)
        note = (report.get("test_notes") or {}).get(k)
        tests_html.append(
            f"<div class='test'><span>{html_escape(k)}"
            + (f"<br><small style='color:{YELLOW}'>{html_escape(note)}</small>" if note else "") + "</span>"
            f"<b style='color:{color}'>{html_escape(v)}</b></div>"
        )

    bat = s.get("battery", {}) or {}
    disks = (s.get("storage", {}) or {}).get("disks", []) or []
    disk_html = ""
    for disk in disks:
        sm = disk.get("smart", {}) or {}
        disk_html += (
            "<div class='disk'>"
            f"<b>{html_escape(disk.get('device'))}</b> · {html_escape(disk.get('size'))} "
            f"{html_escape(disk.get('kind'))} · {html_escape(disk.get('model') or '')}<br>"
            f"SMART: <b>{html_escape(disk.get('health'))}</b>"
            + (f" ({html_escape(', '.join(sm.get('warnings') or []))})" if sm.get('warnings') else "") + " · "
            f"Hours: {tnum(sm.get('power_on_hours'))} · Cycles: {tnum(sm.get('power_cycles'))} · "
            f"Temp: {tnum(sm.get('temperature_c'), '°C')} · Life left: {tnum(sm.get('life_percent'), '%')}"
            "</div>"
        )
    if not disk_html:
        disk_html = "<div class='disk'>No internal disk detected.</div>"

    security = s.get("security", {}) or {}
    tpm = security.get("tpm", {}) or {}
    key = security.get("windows_oem_key") or "—"

    html = f"""<!doctype html>
<html lang="ar" dir="rtl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html_escape(report.get('id'))} · {html_escape(d.get('brand'))} {html_escape(d.get('model'))}</title>
<style>
:root {{ color-scheme: dark; }}
* {{ box-sizing: border-box; }}
body {{ margin:0; padding:24px; background:{BG}; color:{TEXT};
       font-family: "Segoe UI", Tahoma, Arial, sans-serif; }}
.wrap {{ max-width: 1050px; margin: 0 auto; }}
.head {{ display:flex; justify-content:space-between; align-items:flex-start; gap:20px;
         border-bottom:3px solid {BRAND}; padding-bottom:16px; margin-bottom:20px; }}
h1 {{ margin:0; font-size:26px; color:{BRAND}; letter-spacing:1px; }}
h2 {{ margin:22px 0 8px; font-size:17px; color:{BRAND}; }}
.sub {{ color:{MUTED}; font-size:13px; margin-top:4px; }}
.badge {{ padding:10px 16px; border-radius:10px; font-weight:800; color:#08111f;
          background:{vcolor}; white-space:nowrap; }}
.score {{ font-size:34px; font-weight:900; color:{vcolor}; }}
.grid {{ display:grid; grid-template-columns: 1fr 300px; gap:18px; }}
.card {{ background:{BG2}; border:1px solid {BG3}; border-radius:12px; padding:16px; margin:12px 0; }}
table {{ width:100%; border-collapse:collapse; }}
td {{ padding:7px 8px; border-bottom:1px solid {BG3}; vertical-align:top; }}
td.k {{ width:44%; color:{MUTED}; }}
td.v {{ font-weight:600; direction:ltr; text-align:left; }}
.ar {{ display:block; }}
.en {{ display:block; font-size:11px; color:{MUTED}; direction:ltr; text-align:right; }}
.test {{ display:flex; justify-content:space-between; padding:8px 4px; border-bottom:1px solid {BG3}; }}
.disk {{ background:{BG3}; border-radius:8px; padding:10px; margin:8px 0; font-size:13px; line-height:1.6; }}
.qr {{ text-align:center; }}
.qr img {{ width:260px; height:260px; image-rendering:pixelated; background:white; padding:8px; border-radius:8px; }}
.snap {{ width:100%; border-radius:8px; margin-top:10px; }}
.foot {{ margin-top:24px; color:{MUTED}; font-size:12px; text-align:center; }}
.kv {{ font-size:13px; color:{MUTED}; }}
@media print {{ body {{ background:#fff; color:#111; }} .card {{ background:#fff; border-color:#ddd; }}
  .disk {{ background:#f3f4f6; }} .head {{ border-color:#F97316; }} }}
</style></head><body><div class="wrap">
<div class="head">
  <div>
    <h1>AETHER · PRIZERO INTAKE</h1>
    <div class="sub">{html_escape(report.get('id'))} · {html_escape(report.get('created_at'))}</div>
    <div class="sub">{html_escape(d.get('brand'))} {html_escape(d.get('model'))} · SN {html_escape(d.get('serial'))}</div>
    <div class="sub">Technician: {html_escape(report.get('technician') or '—')}</div>
  </div>
  <div style="text-align:center">
    <div class="score">{score}<span style="font-size:15px">/100</span></div>
    <div class="badge">{html_escape(verdict)}</div>
    <div class="sub">Grade {html_escape(report.get('grade'))} · Outside {html_escape(report.get('exterior_grade') or '—')}</div>
  </div>
</div>

<div class="grid">
<div>
  <div class="card"><h2>المواصفات / Specifications</h2><table>
  {row('الماركة','Brand',d.get('brand'))}
  {row('الموديل','Model',d.get('model'))}
  {row('السيريال','Serial',d.get('serial'))}
  {row('المعالج','CPU',s.get('cpu',{}).get('model'))}
  {row('الجيل','CPU generation',s.get('cpu',{}).get('generation'))}
  {row('الرام','RAM',s.get('ram',{}).get('summary'))}
  {row('التخزين','Storage',s.get('storage',{}).get('summary'))}
  {''.join(row(a, e, t) for a, e, t in gpu_rows(s.get('gpu', {})))}
  {row('الشاشة','Screen',s.get('screen',{}).get('summary'))}
  {row('البطارية','Battery',bat.get('summary'))}
  {row('صحة البطارية','Battery health',tnum(bat.get('health_percent'),'%'))}
  {row('عدد الدورات','Battery cycles',bat.get('batteries',[{}])[0].get('cycle_count') if bat.get('batteries') else None)}
  {row('البيوس','BIOS',d.get('bios'))}
  {row('نوع الجهاز','Chassis',d.get('chassis'))}
  {row('Secure Boot','Secure Boot',security.get('secure_boot'))}
  {row('TPM','TPM',tpm.get('summary'))}
  {row('مفتاح ويندوز','Windows OEM key',key)}
  {row('الكاميرا','Camera',', '.join((s.get('radios',{}) or {}).get('cameras',[]) or []))}
  {row('Wi-Fi','Wi-Fi',', '.join((s.get('radios',{}) or {}).get('wifi',[]) or []))}
  {row('Bluetooth','Bluetooth',', '.join((s.get('radios',{}) or {}).get('bluetooth',[]) or []))}
  </table></div>

  <div class="card"><h2>الأقراص / Storage health</h2>{disk_html}</div>
  <div class="card"><h2>الاختبارات / Tests</h2>{''.join(tests_html)}</div>
  {f'<div class="card"><h2>ملاحظات / Notes</h2><p>{html_escape(report.get("notes"))}</p></div>' if report.get('notes') else ''}
</div>

<div>
  <div class="card qr"><h2>QR</h2><img src="data:image/png;base64,{qr_b64}" alt="QR">
  <div class="kv" style="margin-top:8px">امسح الكود لإدخال المواصفات في النظام<br>Scan to pre-fill the intake system</div></div>
  {f'<div class="card"><h2>صورة الكاميرا / Camera</h2><img class="snap" src="data:image/jpeg;base64,{snap_b64}"></div>' if snap_b64 else ''}
  <div class="card"><h2>الملخص / Summary</h2>
    <div class="kv">Grade: <b>{html_escape(report.get('grade'))}</b></div>
    <div class="kv">الحالة الخارجية / Outside condition: <b>{html_escape(report.get('exterior_grade') or '—')}</b>
      {html_escape((report.get('test_notes') or {}).get('Exterior') or '')}</div>
    <div class="kv">Score: <b>{score}</b></div>
    <div class="kv">Verdict: <b>{html_escape(verdict)}</b></div>
    <div class="kv">Reasons: {html_escape(', '.join(report.get('reasons', [])) or '—')}</div>
  </div>
</div>
</div>
<div class="foot">Generated by {html_escape(APP_NAME)} {APP_VERSION} · {html_escape(report.get('store'))}</div>
</div></body></html>"""
    html_path.write_text(html, encoding="utf-8")
    return {"json": json_path, "html": html_path, "qr": qr_file}


# ---------------------------------------------------------------------------
# black box: every step and every error, one JSON line each, on the USB
# (<data>/Aether_Reports/blackbox.jsonl). The last lines also go inside the
# report, so an upload / QR-less failure can be diagnosed without photos.
# ---------------------------------------------------------------------------

BLACKBOX: Dict[str, Any] = {"path": None, "tail": []}


def _boot_id() -> str:
    try:
        return Path("/proc/sys/kernel/random/boot_id").read_text().strip()[:8]
    except Exception:
        return "noboot"


BOOT_ID = _boot_id()


def bb(kind: str, **data: Any) -> None:
    rec = {"t": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"), "boot": BOOT_ID, "kind": kind}
    for k, v in data.items():
        rec[k] = v if isinstance(v, (int, float, bool, type(None))) else str(v)[:2000]
    tail = BLACKBOX["tail"]
    tail.append(rec)
    del tail[:-200]
    path = BLACKBOX.get("path") or Path("/root/Aether_Reports/blackbox.jsonl")
    try:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
    except Exception:
        pass


# ---------------------------------------------------------------------------
# clock: laptops stored without power lose their clock (field 22/12: 13 of 13
# laptops showing April never uploaded — HTTPS rejects a date months in the past)
# ---------------------------------------------------------------------------

CLOCK: Dict[str, Any] = {}
_CLOCK_LOCK = threading.Lock()
CLOCK_FLOOR = 1796083200  # 1 Dec 2026: no answer older than this app can be right
TIME_URLS = ("http://connectivitycheck.gstatic.com/generate_204", "http://www.google.com/",
             "http://deb.debian.org/")


def network_time(timeout: float = 5.0) -> Optional[float]:
    """Time from the Date header over plain HTTP (HTTPS cannot work before the clock is right)."""
    import http.client
    from email.utils import parsedate_to_datetime
    from urllib.parse import urlsplit
    for url in TIME_URLS:
        u = urlsplit(url)
        conn = http.client.HTTPConnection(u.hostname or "", u.port or 80, timeout=timeout)
        try:
            conn.request("HEAD", u.path or "/", headers={"User-Agent": "Aether"})
            ts = parsedate_to_datetime(conn.getresponse().getheader("Date") or "").timestamp()
            if ts >= CLOCK_FLOOR:
                return ts
        except Exception:
            pass
        finally:
            conn.close()
    return None


def _write_rtc(ts: float) -> bool:
    """Save the time in the laptop's own clock so the next boot starts right."""
    try:
        import fcntl
        import struct
        g = time.gmtime(ts)
        with open("/dev/rtc0", "rb") as fh:
            fcntl.ioctl(fh, 0x4024700A, struct.pack("9i", g.tm_sec, g.tm_min, g.tm_hour, g.tm_mday,
                                                     g.tm_mon - 1, g.tm_year - 1900, 0, 0, 0))
        return True
    except Exception:
        return False


def fix_clock() -> bool:
    """Correct a clock that is more than a day behind.  True when it was changed.

    Only forward: Tk timers follow the wall clock, so moving it back would freeze the window.
    """
    if not is_linux() or not is_root():
        return False
    with _CLOCK_LOCK:
        if CLOCK.get("checked"):
            return False
        ts = network_time()
        if ts is None:
            return False
        CLOCK["checked"] = True
        off = ts - time.time()
        if off < -86400:
            CLOCK["ahead_days"] = round(-off / 86400)
            bb("clock_ahead", days=CLOCK["ahead_days"])
            return False
        if off <= 86400:
            return False
        was = now_iso()
        try:
            time.clock_settime(time.CLOCK_REALTIME, ts)
        except Exception as e:
            CLOCK.pop("checked", None)
            bb("clock_fix", ok=False, error=str(e)[:200])
            return False
        CLOCK.update(fixed=True, was=was, offset=off)
        bb("clock_fix", ok=True, was=was, days=round(off / 86400), rtc=_write_rtc(ts))
        return True


def correct_report_time(report: Dict[str, Any]) -> None:
    """A report built before the clock was fixed still carries the old date; its id stays (it is in the QR)."""
    if not CLOCK.get("fixed") or report.get("clock"):
        return
    try:
        made = datetime.strptime(str(report.get("created_at")), "%Y-%m-%dT%H:%M:%S")
        report["clock"] = {"was_wrong": True, "was": CLOCK["was"]}
        if (datetime.now() - made).total_seconds() > 86400:
            report["created_at"] = datetime.fromtimestamp(made.timestamp() + CLOCK["offset"]).strftime("%Y-%m-%dT%H:%M:%S")
    except Exception:
        pass


# --- reports that never reached the store ---------------------------------

def _sent_file(report_dir: Path) -> Path:
    return Path(report_dir) / "uploaded.txt"


def sent_ids(report_dir: Path) -> set:
    try:
        return {l.strip() for l in _sent_file(report_dir).read_text(encoding="utf-8").splitlines() if l.strip()}
    except Exception:
        return set()


def mark_sent(report_dir: Path, report_id: Any) -> None:
    try:
        with open(_sent_file(report_dir), "a", encoding="utf-8") as fh:
            fh.write(f"{report_id}\n")
    except Exception:
        pass


def resend_pending(report_dir: Path, cfg: Dict[str, Any], skip: str = "") -> int:
    """Send saved reports that are not in uploaded.txt.  Stops at the first failure."""
    if not cfg.get("upload_enabled"):
        return 0
    done, sent = sent_ids(report_dir), 0
    for f in sorted(Path(report_dir).glob("AETH-*.json")):
        try:
            rep = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        rid = str(rep.get("id") or "")
        serial = str((rep.get("device") or {}).get("serial") or "")
        if rep.get("schema") != "aether.intake.v1" or not rid or rid in done or rid == skip or serial.startswith("DEMO"):
            continue
        res = _upload_report(dict(rep, resent=True), cfg)
        if not res or not res.get("ok"):
            bb("resend", ok=False, report_id=rid, error=str((res or {}).get("error"))[:200])
            break
        mark_sent(report_dir, rid)
        sent += 1
    if sent:
        bb("resend", ok=True, count=sent)
    return sent


def upload_report(report: Dict[str, Any], cfg: Dict[str, Any], timeout: float = 15.0) -> Optional[Dict[str, Any]]:
    if cfg.get("upload_enabled"):
        fix_clock()
        correct_report_time(report)
    res = _upload_report(report, cfg, timeout)
    if res is not None and res.get("error") and str(cfg.get("wifi_ssid") or "").strip():
        # some cards (Realtek 8821CE) drop the link minutes after boot — reconnect once and retry
        bb("upload_retry", error=str(res.get("error"))[:200])
        wifi_connect_once(cfg)
        fix_clock()
        correct_report_time(report)
        res = _upload_report(report, cfg, timeout)
    if res is not None:
        bb("upload", ok=bool(res.get("ok", True)) and not res.get("error"), error=res.get("error"),
           url_set=bool(cfg.get("api_url")), token_set=bool(str(cfg.get("api_token") or "").strip()))
    return res


def _upload_report(report: Dict[str, Any], cfg: Dict[str, Any], timeout: float = 15.0) -> Optional[Dict[str, Any]]:
    # field 16/12: api_url was left empty in the USB config, so nothing was ever sent —
    # qr_base_url points to the same aether-intake endpoint
    url = str(cfg.get("api_url") or cfg.get("qr_base_url") or "").strip()
    if not url or not cfg.get("upload_enabled"):
        if cfg.get("upload_enabled"):
            bb("upload", ok=False, error="no api_url / qr_base_url in config")
        return None
    try:
        body = json.dumps(report, ensure_ascii=False).encode("utf-8")
        headers = {
            "Content-Type": "application/json; charset=utf-8",
            "User-Agent": f"Aether/{APP_VERSION}",
            "X-Aether-Id": str(report.get("id", "")),
        }
        token = str(cfg.get("api_token") or "").strip()
        if token:
            headers["X-Aether-Token"] = token
        req = urllib.request.Request(url, data=body, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
        try:
            return json.loads(raw)
        except Exception:
            return {"ok": True, "raw": raw}
    except Exception as e:
        return {"ok": False, "error": str(e)}


# ---------------------------------------------------------------------------
# base test window
# ---------------------------------------------------------------------------

def free_all_keys() -> None:
    """Take every shortcut away from the window manager (field 24/12: Print Screen
    in the keyboard test opened a "scrot" error).  Its shortcuts also hide the key
    from the keyboard test, so an Alt+F4 or Alt+Tab must do nothing here."""
    try:
        src = Path("/etc/xdg/openbox/rc.xml").read_text(encoding="utf-8")
        out = re.sub(r"<keyboard>.*?</keyboard>", "<keyboard></keyboard>", src, flags=re.S)
        dst = Path.home() / ".config" / "openbox" / "rc.xml"
        if "<keyboard></keyboard>" not in out:
            return
        if not dst.is_file() or dst.read_text(encoding="utf-8") != out:
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_text(out, encoding="utf-8")
        subprocess.run(["openbox", "--reconfigure"], capture_output=True, timeout=5)
    except Exception:
        bb("openbox_config_error", error=traceback.format_exc(limit=2))


def fit_scale(sw: int, sh: int) -> float:
    """1.0 on a normal screen, less when the laptop runs in a low resolution."""
    return max(0.5, min(1.0, sw / 1340, sh / 720)) if sw < 1280 or sh < 720 else 1.0


def popup_frame(win: tk.Toplevel) -> None:
    """Small question window: our own heading and border instead of the window
    manager's title bar (its text is cut on some laptops). Closing is by the
    buttons, so every window that uses this needs one."""
    win.configure(bg=BG, highlightthickness=2, highlightbackground=BRAND, highlightcolor=BRAND)
    try:
        win.attributes("-type", "splash")
    except Exception:
        pass


class TestWindow(tk.Toplevel):
    """Modal test window with Pass / Fail / Skip result buttons."""

    def __init__(self, parent: "AetherApp", title: str, size: str = "900x620"):
        super().__init__(parent)
        self.parent = parent
        self.result = "Skipped"
        self.title(title)
        self.configure(bg=BG)
        w, h = (int(v) for v in size.split("x"))
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        w, h = min(w, sw), min(h, sh - 24)  # the title bar needs room too
        self.geometry(f"{w}x{h}")
        self.minsize(min(700, w), min(480, h))
        self.transient(parent)
        self.attributes("-topmost", True)
        self.protocol("WM_DELETE_WINDOW", lambda: self.finish("Skipped"))
        self.update_idletasks()
        # centre
        try:
            w, h = self.winfo_width(), self.winfo_height()
            x = (self.winfo_screenwidth() - w) // 2
            y = (self.winfo_screenheight() - h) // 2
            self.geometry(f"+{max(0,x)}+{max(0,y)}")
        except Exception:
            pass
        self.bind("<Escape>", lambda e: self.finish("Skipped"))
        self.after(50, self._grab)

    def _grab(self) -> None:
        try:
            self.lift()
            self.focus_force()
            self.grab_set()
        except Exception:
            pass

    def header(self, title: str, subtitle: str = "") -> ttk.Frame:
        f = ttk.Frame(self, padding=(18, 14, 18, 8))
        f.pack(fill="x")
        ttk.Label(f, text=title, style="TestTitle.TLabel").pack(anchor="w")
        if subtitle:
            ttk.Label(f, text=subtitle, style="Muted.TLabel").pack(anchor="w", pady=(3, 0))
        return f

    def footer(self, extra: Optional[tk.Widget] = None) -> ttk.Frame:
        f = ttk.Frame(self, padding=12)
        f.pack(side="bottom", fill="x")
        ttk.Button(f, text="PASS  ✓", style="Pass.TButton",
                   command=lambda: self.finish("Passed")).pack(side="right", padx=4)
        ttk.Button(f, text="FAIL  ✕", style="Fail.TButton",
                   command=lambda: self.finish("Failed")).pack(side="right", padx=4)
        ttk.Button(f, text="SKIP", style="Skip.TButton",
                   command=lambda: self.finish("Skipped")).pack(side="right", padx=4)
        if extra is not None:
            extra.pack(side="left")
        if self.parent.can_redo():
            ttk.Button(f, text="↻ Redo earlier", style="Skip.TButton",
                       command=lambda: self.finish("Redo")).pack(side="left", padx=8)
        ttk.Button(f, text="■ Stop", style="Skip.TButton",
                   command=lambda: self.parent.stop_here(self)).pack(side="left", padx=4)
        return f

    def finish(self, result: str) -> None:
        self.result = result
        try:
            self.grab_release()
        except Exception:
            pass
        self.destroy()


# ---------------------------------------------------------------------------
# LCD test
# ---------------------------------------------------------------------------

class ScreenTestWindow(TestWindow):
    COLORS = ["black", "white", "#ff0000", "#00ff00", "#0000ff",
              "#00ffff", "#ff00ff", "#ffff00", "#808080"]

    def __init__(self, parent: "AetherApp"):
        super().__init__(parent, "LCD / Screen Test", "1000x700")
        self.attributes("-fullscreen", True)
        self.configure(cursor="none")
        self.idx = 0
        self.canvas = tk.Canvas(self, bg="black", highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Button-1>", lambda e: self.next())
        self.bind("<space>", lambda e: self.next())
        self.bind("<Return>", lambda e: self.next())
        self.bind("<Right>", lambda e: self.next())
        self.bind("<Escape>", lambda e: self.finish("Failed"))
        self.after(100, self.next)

    def next(self) -> None:
        if self.idx >= len(self.COLORS):
            self.ask_result()
            return
        color = self.COLORS[self.idx]
        self.canvas.configure(bg=color)
        fg = "black" if color in ("white", "#00ffff", "#ffff00", "#808080") else "white"
        self.canvas.delete("all")
        w = self.winfo_screenwidth()
        h = self.winfo_screenheight()
        self.canvas.create_text(w // 2, h // 2 - 30,
                                text=f"COLOR {self.idx + 1} / {len(self.COLORS)}",
                                fill=fg, font=(FONT, 28, "bold"))
        self.canvas.create_text(w // 2, h // 2 + 30,
                                text="Click / SPACE = next   •   ESC = fail",
                                fill=fg, font=(FONT, 15))
        self.canvas.create_text(w - 30, h - 25, text="AETHER", fill=fg,
                                font=(FONT, 11), anchor="se")
        self.idx += 1

    def ask_result(self) -> None:
        # draw a normal-looking panel with buttons instead of a native dialog
        # The colour screens hide the pointer; it must come back here, or the
        # technician cannot see PASS / FAIL (field test 9/12).
        self.configure(cursor="")
        self.canvas.configure(bg=BG, cursor="hand2")
        for seq in ("<space>", "<Return>", "<Right>"):
            self.unbind(seq)
        self.bind("<Escape>", lambda e: None)
        for key in ("p", "P"):
            self.bind(f"<KeyPress-{key}>", lambda e: self.finish("Passed"))
        for key in ("f", "F"):
            self.bind(f"<KeyPress-{key}>", lambda e: self.finish("Failed"))
        self.canvas.delete("all")
        w = self.winfo_screenwidth()
        h = self.winfo_screenheight()
        self.canvas.create_text(w // 2, h // 2 - 110, text="SCREEN CHECK",
                                fill=BRAND, font=(FONT, 30, "bold"))
        self.canvas.create_text(
            w // 2, h // 2 - 45,
            text="Were all colors uniform?\nNo lines, banding, dead or stuck pixels?",
            fill=TEXT, font=(FONT, 18), justify="center")
        self.canvas.create_text(w // 2, h // 2 + 20,
                                text="Click PASS if the panel is clean, FAIL if not.   (keyboard: P = pass, F = fail)",
                                fill=MUTED, font=(FONT, 14))
        self._btn(w // 2 - 180, h // 2 + 90, "PASS  ✓", GREEN, "Passed")
        self._btn(w // 2 + 180, h // 2 + 90, "FAIL  ✕", RED, "Failed")

    def _btn(self, x: int, y: int, text: str, color: str, result: str) -> None:
        r = 58
        oval = self.canvas.create_oval(x - r, y - r, x + r, y + r, fill=color, outline="")
        label = self.canvas.create_text(x, y, text=text, fill="#08111f", font=(FONT, 17, "bold"))
        for item in (oval, label):
            self.canvas.tag_bind(item, "<Button-1>", lambda e: self.finish(result))


# ---------------------------------------------------------------------------
# keyboard test
# ---------------------------------------------------------------------------

class KeyboardTestWindow(TestWindow):
    def __init__(self, parent: "AetherApp"):
        super().__init__(parent, "Keyboard Test", "1280x720")
        self.keys: Dict[str, tk.Label] = {}
        self.pressed: set = set()
        self.header("KEYBOARD TEST", "Press every key once (Space, Enter and Esc too). Green = detected. "
                                     "Then click PASS / FAIL with the touchpad or a mouse.")
        small = parent.low_res < 1
        body = ttk.Frame(self, padding=4 if small else 12)
        body.pack(fill="both", expand=True)

        alpha_rows = [
            [("Esc", "Escape", 1), ("F1", "F1", 1), ("F2", "F2", 1), ("F3", "F3", 1),
             ("F4", "F4", 1), ("F5", "F5", 1), ("F6", "F6", 1), ("F7", "F7", 1),
             ("F8", "F8", 1), ("F9", "F9", 1), ("F10", "F10", 1), ("F11", "F11", 1),
             ("F12", "F12", 1)],
            [("`", "grave", 1), ("1", "1", 1), ("2", "2", 1), ("3", "3", 1), ("4", "4", 1),
             ("5", "5", 1), ("6", "6", 1), ("7", "7", 1), ("8", "8", 1), ("9", "9", 1),
             ("0", "0", 1), ("-", "minus", 1), ("=", "equal", 1), ("Backspace", "BackSpace", 2)],
            [("Tab", "Tab", 2), ("Q", "q", 1), ("W", "w", 1), ("E", "e", 1), ("R", "r", 1),
             ("T", "t", 1), ("Y", "y", 1), ("U", "u", 1), ("I", "i", 1), ("O", "o", 1),
             ("P", "p", 1), ("[", "bracketleft", 1), ("]", "bracketright", 1),
             ("\\", "backslash", 1)],
            [("Caps", "Caps_Lock", 2), ("A", "a", 1), ("S", "s", 1), ("D", "d", 1),
             ("F", "f", 1), ("G", "g", 1), ("H", "h", 1), ("J", "j", 1), ("K", "k", 1),
             ("L", "l", 1), (";", "semicolon", 1), ("'", "apostrophe", 1), ("Enter", "Return", 2)],
            [("Shift", "Shift_L", 2), ("Z", "z", 1), ("X", "x", 1), ("C", "c", 1),
             ("V", "v", 1), ("B", "b", 1), ("N", "n", 1), ("M", "m", 1), (",", "comma", 1),
             (".", "period", 1), ("/", "slash", 1), ("Shift", "Shift_R", 2)],
            [("Ctrl", "Control_L", 2), ("Win", "Super_L", 1), ("Alt", "Alt_L", 1),
             ("Space", "space", 6), ("Alt", "Alt_R", 1), ("Menu", "Menu", 1),
             ("Win", "Super_R", 1), ("Ctrl", "Control_R", 2)],
        ]
        nav = [[("Ins", "Insert", 1), ("Del", "Delete", 1), ("Home", "Home", 1),
                ("End", "End", 1), ("PgUp", "Prior", 1), ("PgDn", "Next", 1)],
               [("↑", "Up", 1), ("←", "Left", 1), ("↓", "Down", 1), ("→", "Right", 1)]]
        num = [[("Num", "Num_Lock", 1), ("/", "KP_Divide", 1), ("*", "KP_Multiply", 1),
                ("-", "KP_Subtract", 1)],
               [("7", "KP_7", 1), ("8", "KP_8", 1), ("9", "KP_9", 1), ("+", "KP_Add", 1)],
               [("4", "KP_4", 1), ("5", "KP_5", 1), ("6", "KP_6", 1)],
               [("1", "KP_1", 1), ("2", "KP_2", 1), ("3", "KP_3", 1), ("Enter", "KP_Enter", 1)],
               [("0", "KP_0", 2), (".", "KP_Decimal", 1)]]

        def grid(frame: ttk.Frame, rows: List[list]) -> None:
            for r, row in enumerate(rows):
                c = 0
                for txt, ks, span in row:
                    lab = tk.Label(frame, text=txt, bg="#24344d", fg=TEXT, width=span * 4,
                                   height=2, relief="raised", bd=1, font=(FONT, 10, "bold"))
                    lab.grid(row=r, column=c, columnspan=span, padx=1, pady=1, sticky="nsew")
                    self.keys[ks.lower()] = lab
                    c += span

        left = ttk.Frame(body)
        left.pack(side="left", anchor="n")
        grid(left, alpha_rows)
        mid = ttk.Frame(body)
        mid.pack(side="left", anchor="n", padx=6 if small else 18)
        grid(mid, nav)
        right = ttk.Frame(body)
        right.pack(side="left", anchor="n")
        grid(right, num)

        self.status = ttk.Label(self, text="0 keys detected", style="Muted.TLabel")
        self.status.pack(anchor="w", padx=18, pady=(0, 4))
        extra = ttk.Button(self, text="Fail untested keys", style="Skip.TButton",
                           command=self.fail_missing)
        foot = self.footer(extra)
        # Space / Enter used to press the focused button (SKIP) and Esc skipped
        # the test (field test 9/12). Here every key is only a key: buttons never
        # take keyboard focus and Esc does nothing; finish with the mouse/touchpad.
        for b in list(foot.winfo_children()) + [extra]:
            try:
                b.configure(takefocus=False)
            except Exception:
                pass
        self.unbind("<Escape>")
        self.bind("<KeyPress>", self.on_press)
        self.after(100, self.focus_force)

    def on_press(self, event: tk.Event) -> str:
        self.focus_set()  # keep focus on the window, never on a button
        k = str(event.keysym).lower()
        # Num Lock off: the numpad sends navigation keysyms - count them as the digit keys
        k = {"kp_home": "kp_7", "kp_up": "kp_8", "kp_prior": "kp_9", "kp_left": "kp_4", "kp_begin": "kp_5",
             "kp_right": "kp_6", "kp_end": "kp_1", "kp_down": "kp_2", "kp_next": "kp_3",
             "kp_insert": "kp_0", "kp_delete": "kp_decimal"}.get(k, k)
        if k in self.keys:
            self.keys[k].configure(bg=GREEN, fg="#08111f")
            self.pressed.add(k)
        self.status.configure(text=f"{len(self.pressed)} / {len(self.keys)} keys detected")
        return "break"

    def fail_missing(self) -> None:
        missing = [k for k in self.keys if k not in self.pressed]
        if missing:
            self.finish("Failed")
        else:
            self.finish("Passed")


# ---------------------------------------------------------------------------
# touchpad test
# ---------------------------------------------------------------------------

class TouchpadTestWindow(TestWindow):
    """Checklist of touchpad actions.  Clicks and two-finger scroll come from
    X11; pinch and swipe come from `libinput debug-events` (we run as root),
    because X11 core events have no pinch."""

    ITEMS = [
        ("move", "Move the pointer", True),
        ("left", "Left click / one-finger tap", True),
        ("right", "Right click / two-finger tap", True),
        ("scroll_v", "Two-finger scroll up AND down", True),
        ("scroll_h", "Two-finger scroll left / right", False),
        ("zoom_in", "Pinch: zoom in (fingers apart)", False),
        ("zoom_out", "Pinch: zoom out (fingers together)", False),
        ("swipe", "Three/four-finger swipe", False),
    ]

    def __init__(self, parent: "AetherApp"):
        super().__init__(parent, "Touchpad Test", "900x640")
        self.header("TOUCHPAD TEST", "Do every action below on the touchpad. Each line turns green when detected.")
        info = parent.specs.get("inputs", {}).get("touchpad", "Unknown") if parent.specs else "Unknown"
        ttk.Label(self, text=f"Detected device: {info}", style="Muted.TLabel").pack(anchor="w", padx=18)
        body = ttk.Frame(self, padding=(18, 8))
        body.pack(fill="both", expand=True)
        left = ttk.Frame(body)
        left.pack(side="left", fill="y", padx=(0, 12))
        self.done: Dict[str, bool] = {}
        self.rows: Dict[str, tk.Label] = {}
        for key, text, req in self.ITEMS:
            lab = tk.Label(left, text=f"○  {text}" + ("" if req else "  (if supported)"),
                           bg=BG, fg=MUTED, font=(FONT, 12), anchor="w")
            lab.pack(fill="x", pady=3)
            self.rows[key] = lab
        self.canvas = tk.Canvas(body, bg=BG2, highlightbackground=BG3, highlightthickness=2)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.canvas.create_text(20, 20, anchor="nw", fill=MUTED, font=(FONT, 13),
                                text="Do the actions here")
        self._scroll_seen = set()
        self._last = None
        self._moved = 0.0
        for seq in ("<Motion>", "<B1-Motion>"):
            self.canvas.bind(seq, self.on_move)
        self.canvas.bind("<Button-1>", lambda e: self._tick("left", e))
        self.canvas.bind("<Button-3>", lambda e: self._tick("right", e))
        self.canvas.bind("<Button-2>", lambda e: self._tick("right", e))
        self.canvas.bind("<Button-4>", lambda e: self._scroll("up"))
        self.canvas.bind("<Button-5>", lambda e: self._scroll("down"))
        for btn, d in ((6, "left"), (7, "right")):
            try:  # not every Tk build accepts buttons > 5
                self.canvas.bind(f"<Button-{btn}>", lambda e, d=d: self._scroll(d))
            except tk.TclError:
                pass
        self.canvas.bind("<Shift-Button-4>", lambda e: self._scroll("left"))
        self.canvas.bind("<Shift-Button-5>", lambda e: self._scroll("right"))
        self.status = ttk.Label(self, text="Waiting for touchpad input...", style="Muted.TLabel")
        self.status.pack(anchor="w", padx=18)
        self.footer()
        self.proc: Optional[subprocess.Popen] = None
        self._q: "queue.Queue[str]" = queue.Queue()
        self._start_gestures()
        self.after(150, self._poll)

    # ---- X11 side
    def on_move(self, event: tk.Event) -> None:
        if self._last:
            self._moved += ((event.x - self._last[0]) ** 2 + (event.y - self._last[1]) ** 2) ** 0.5
        self._last = (event.x, event.y)
        if event.state & 0x100:
            self.canvas.create_oval(event.x - 3, event.y - 3, event.x + 3, event.y + 3, fill=BRAND, outline="")
        if self._moved > 300:
            self._tick("move")

    def _tick(self, key: str, event: Optional[tk.Event] = None) -> None:
        if event is not None:
            col = GREEN if key == "left" else BLUE
            self.canvas.create_oval(event.x - 9, event.y - 9, event.x + 9, event.y + 9, outline=col, width=3)
        if self.done.get(key):
            return
        self.done[key] = True
        text = next(t for k, t, _ in self.ITEMS if k == key)
        self.rows[key].configure(text=f"✓  {text}", fg=GREEN)
        bb("touchpad_action", action=key)
        need = [k for k, _, r in self.ITEMS if r and not self.done.get(k)]
        self.status.configure(text="All basic actions work. Press PASS." if not need
                              else f"Still needed: {', '.join(need)}")

    def _scroll(self, d: str) -> None:
        self._scroll_seen.add(d)
        if {"up", "down"} <= self._scroll_seen:
            self._tick("scroll_v")
        if self._scroll_seen & {"left", "right"}:
            self._tick("scroll_h")

    # ---- libinput side (pinch / swipe / finger scroll)
    def _start_gestures(self) -> None:
        if not which("libinput"):
            bb("touchpad_libinput_missing")
            return
        cmd = ["libinput", "debug-events"]
        if which("stdbuf"):
            cmd = ["stdbuf", "-oL"] + cmd
        try:
            self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                         text=True, bufsize=1)
        except Exception as e:
            bb("touchpad_libinput_error", error=str(e))
            return

        def reader() -> None:
            try:
                for line in self.proc.stdout:  # type: ignore[union-attr]
                    if "GESTURE_" in line or "SCROLL_FINGER" in line:
                        self._q.put(line)
            except Exception:
                pass
        threading.Thread(target=reader, daemon=True).start()

    _SCALE = re.compile(r"\)\s+([0-9]+\.[0-9]+)\s+@")

    def _poll(self) -> None:
        if not self.winfo_exists():
            return
        pinch_scale = getattr(self, "_pinch_scale", None)
        while True:
            try:
                line = self._q.get_nowait()
            except queue.Empty:
                break
            if "GESTURE_PINCH_UPDATE" in line:
                m = self._SCALE.search(line)
                if m:
                    pinch_scale = float(m.group(1))
            elif "GESTURE_PINCH_END" in line:
                if pinch_scale:
                    if pinch_scale > 1.12:
                        self._tick("zoom_in")
                    elif pinch_scale < 0.9:
                        self._tick("zoom_out")
                pinch_scale = None
            elif "GESTURE_SWIPE_BEGIN" in line:
                self._tick("swipe")
            elif "POINTER_SCROLL_FINGER" in line:
                m = re.search(r"vert\s+(-?[0-9.]+)", line)
                if m and float(m.group(1)) != 0:
                    self._scroll("up" if float(m.group(1)) < 0 else "down")
                m = re.search(r"horiz\s+(-?[0-9.]+)", line)
                if m and float(m.group(1)) != 0:
                    self._scroll("left" if float(m.group(1)) < 0 else "right")
        self._pinch_scale = pinch_scale
        self.after(100, self._poll)

    def finish(self, result: str) -> None:
        if self.proc and self.proc.poll() is None:
            try:
                self.proc.terminate()
            except Exception:
                pass
        missing = [k for k, _, _ in self.ITEMS if not self.done.get(k)]
        bb("touchpad_result", result=result, done=sorted(self.done), missing=missing)
        super().finish(result)


# ---------------------------------------------------------------------------
# audio test
# ---------------------------------------------------------------------------

def mic_sources(scontents: str) -> List[Tuple[str, str]]:
    """Mic inputs of one card that exclude each other, built-in first.

    Realtek codecs expose them either as capture switches in one exclusive
    group ("cap" on one turns the others off) or as an "Input Source" enum.
    Returns [(kind, name)], kind = "switch" | "enum".  Field log 9/12
    (Latitude 7410): we ended on "Headset Mic", so the built-in mic was off.
    """
    found: List[Tuple[str, str]] = []
    for block in re.split(r"(?=^Simple mixer control )", scontents, flags=re.M):
        m = re.match(r"Simple mixer control '([^']+)',(\d+)", block)
        if not m:
            continue
        name, idx = m.group(1), m.group(2)
        caps = re.search(r"Capabilities:(.*)", block)
        if caps and "cswitch-exclusive" in caps.group(1):
            found.append(("switch", f"{name},{idx}" if idx != "0" else name))
        elif name == "Input Source":
            items = re.search(r"Items:(.*)", block)
            for it in re.findall(r"'([^']+)'", items.group(1) if items else ""):
                if ("enum", it) not in found:
                    found.append(("enum", it))

    def rank(src: Tuple[str, str]) -> int:
        n = src[1].lower()
        if "internal" in n or "digital" in n or "dmic" in n:
            return 0
        if n.startswith("mic"):
            return 1
        if "headset" in n:
            return 2
        return 3 if "mic" in n else 4           # Line / Stereo Mix / CD last
    return sorted((x for x in found if "mix" not in x[1].lower()), key=rank)


def mic_signal(raw: bytes, channels: int = 2, rate: int = 48000) -> Tuple[float, float]:
    """(loudest 100 ms, quietest 100 ms) RMS of the best channel, DC removed."""
    import struct
    vals = struct.unpack("<" + "h" * (len(raw) // 2), raw[:len(raw) // 2 * 2])
    win = rate // 10
    best = (0.0, 0.0)
    for ch in range(channels):
        part = vals[ch::channels][win * 2:]     # skip the switch-on click
        rms = []
        for k in range(0, len(part) - win + 1, win):
            w = part[k:k + win:4]
            mean = sum(w) / len(w)
            rms.append((sum((x - mean) ** 2 for x in w) / len(w)) ** 0.5)
        if rms and max(rms) > best[0]:
            best = (max(rms), min(rms))
    return best


def mic_heard(loud: float, quiet: float) -> bool:
    """Clear level, or a quiet mic (AMD DMIC has no gain) that follows the voice."""
    return loud >= 164 or (loud >= 12 and loud >= 4 * max(quiet, 1.0))


class AudioTestWindow(TestWindow):
    """mode="speakers": tone left then right.  mode="mic": record 3 s, show
    the level, play it back.  Separate tests so a laptop with good speakers
    and a dead mic is reported correctly (field test 9/12, Latitude 7410)."""

    def __init__(self, parent: "AetherApp", mode: str = "speakers"):
        self.mode = mode
        super().__init__(parent, "Speakers Test" if mode == "speakers" else "Microphone Test", "780x560")
        self.parent = parent
        if mode == "speakers":
            self.header("SPEAKERS TEST", "Play each side. Tick a box if that speaker is silent, crackles or is weak.")
        else:
            self.header("MICROPHONE TEST", "Press Record and talk for 3 seconds, then play it back.")
        self.wav_path = parent.report_dir / "mic_test.wav"
        self.tone_path = parent.report_dir / "tone_test.wav"
        self.tone_l = parent.report_dir / "tone_left.wav"
        self.tone_r = parent.report_dir / "tone_right.wav"
        self._make_tone()
        self._make_tone(self.tone_l, "L")
        self._make_tone(self.tone_r, "R")
        self.proc: Optional[subprocess.Popen] = None
        self.status = ttk.Label(self, text="Ready.", style="SpecValue.TLabel")
        self.status.pack(anchor="w", padx=18, pady=8)
        row = ttk.Frame(self, padding=(18, 4))
        row.pack(fill="x")
        if mode == "speakers":
            ttk.Button(row, text="◀ LEFT speaker", style="Action.TButton",
                       command=lambda: self.play_tone(self.tone_l, "LEFT")).pack(side="left", padx=4)
            ttk.Button(row, text="RIGHT speaker ▶", style="Action.TButton",
                       command=lambda: self.play_tone(self.tone_r, "RIGHT")).pack(side="left", padx=4)
            ttk.Button(row, text="▶ Both (left → right)", style="Action.TButton",
                       command=self.play_tone).pack(side="left", padx=4)
            bad = ttk.Frame(self, padding=(18, 10))
            bad.pack(fill="x")
            self.bad_l = tk.BooleanVar(value=False)
            self.bad_r = tk.BooleanVar(value=False)
            for var, txt in ((self.bad_l, "Left speaker is bad / weak / crackles"),
                             (self.bad_r, "Right speaker is bad / weak / crackles")):
                tk.Checkbutton(bad, text=txt, variable=var, bg=BG, fg=TEXT, selectcolor=BG2,
                               activebackground=BG, activeforeground=TEXT,
                               font=(FONT, 12)).pack(anchor="w", pady=2)
        else:
            self.live_btn = ttk.Button(row, text="● Live mic", style="Action.TButton",
                                       command=self.toggle_live)
            self.live_btn.pack(side="left", padx=4)
            ttk.Button(row, text="● Record 3s", style="Action.TButton",
                       command=self.record).pack(side="left", padx=4)
            ttk.Button(row, text="▶ Play recording", style="Action.TButton",
                       command=self.play_recording).pack(side="left", padx=4)
        self.level = ttk.Progressbar(self, maximum=100)
        self.mic_level = 0.0          # 0..100, written by the capture threads
        self.mic_peak = 0.0
        self.mic_try = 0              # which mic input to select (0 = built-in first)
        self.mic_choices = 1
        self.mic_source = ""
        self.streams: List[subprocess.Popen] = []
        self.live_on = False
        if mode == "mic":
            # a VU meter: 32 segments green -> yellow -> red, with a peak marker
            self.meter = tk.Canvas(self, height=90, bg=BG2, highlightthickness=0)
            self.meter.pack(fill="x", padx=18, pady=12)
            tk.Label(self, text="Talk, clap or tap near the mic — the bars should jump.",
                     bg=BG, fg=MUTED, font=(FONT, 11)).pack(anchor="w", padx=18)
            self.after(60, self._draw_meter)
        self.footer()

    # -- live microphone meter ------------------------------------------------
    def _capture_devices(self) -> List[str]:
        """Unmute capture and select ONE mic input per card (built-in first)."""
        def mix(card: str, *args: str) -> None:
            subprocess.run(["amixer", "-q", "-c", card, "sset", *args],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=4)
        listing = run_cmd(["arecord", "-l"], timeout=6)
        devs = re.findall(r"card (\d+):.*?device (\d+):", listing)
        chosen = {}
        self.mic_choices = 1
        for card in sorted({c for c, _ in devs}):
            sources = mic_sources(run_cmd(["amixer", "-c", card, "scontents"], timeout=6))
            exclusive = {n for k, n in sources if k == "switch"}
            for ctl in ("Capture", "Mic", "Internal Mic", "Dmic0", "Dmic1", "Mic Boost",
                        "Internal Mic Boost"):
                if ctl not in exclusive:
                    mix(card, ctl, "80%", "cap", "unmute")
            if sources:
                kind, name = sources[self.mic_try % len(sources)]
                if kind == "switch":
                    mix(card, name, "cap")
                else:
                    mix(card, "Input Source", name)
                chosen[card] = name
                self.mic_choices = max(self.mic_choices, len(sources))
        self.mic_source = " / ".join(chosen.values())
        bb("mic_setup", devices=listing[-600:], source=chosen, attempt=self.mic_try,
           controls=run_cmd(["amixer", "-c", devs[0][0], "scontents"], timeout=6)[-3000:] if devs else "")
        return [f"plughw:{c},{d}" for c, d in devs] or ["default"]

    def _stream(self, dev: str, seconds: Optional[float], sink: Optional[bytearray]) -> None:
        """Read raw 16-bit stereo from one device, update the shared level."""
        import struct
        cmd = ["arecord", "-q", "-D", dev, "-f", "S16_LE", "-r", "48000", "-c", "2", "-t", "raw"]
        if seconds:
            cmd += ["-d", str(int(seconds))]
        try:
            pr = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        except Exception:
            return
        self.streams.append(pr)
        chunk = 48000 * 2 * 2 // 20          # 50 ms
        try:
            while True:
                data = pr.stdout.read(chunk) if pr.stdout else b""
                if not data:
                    break
                if sink is not None:
                    sink.extend(data)
                n = len(data) // 2
                vals = struct.unpack("<" + "h" * n, data[:n * 2])
                part = vals[::4]                  # left channel, every 2nd frame
                other = vals[1::4]
                rms = 0.0
                for p in (part, other):
                    if p:
                        mean = sum(p) / len(p)
                        rms = max(rms, (sum((v - mean) ** 2 for v in p) / len(p)) ** 0.5)
                # dB scale (-66..-6 dBFS): speech on a quiet mic must still move the bars
                import math
                lvl = max(0.0, min(100.0, (20 * math.log10(max(rms, 1.0) / 32768) + 66) / 60 * 100))
                self.mic_level = max(self.mic_level * 0.6, lvl)
        except Exception:
            pass

    def _draw_meter(self) -> None:
        try:
            c = self.meter
            w = max(200, c.winfo_width())
            h = int(c["height"])
            c.delete("all")
            n = 32
            gap = 3
            seg = (w - gap * (n + 1)) / n
            lit = int(round(self.mic_level / 100 * n))
            self.mic_peak = max(self.mic_level, self.mic_peak - 1.2)
            peak = int(round(self.mic_peak / 100 * n))
            for i in range(n):
                x0 = gap + i * (seg + gap)
                col = GREEN if i < n * 0.6 else (YELLOW if i < n * 0.85 else RED)
                fill = col if i < lit else "#2a2f3a"
                hh = h * (0.35 + 0.65 * i / n)
                c.create_rectangle(x0, h - hh, x0 + seg, h, fill=fill, width=0)
            if peak > 0:
                x0 = gap + (peak - 1) * (seg + gap)
                c.create_rectangle(x0, 0, x0 + seg, 4, fill=TEXT, width=0)
            c.create_text(8, 10, anchor="w", fill=MUTED, font=(FONT, 10),
                          text=f"Mic level {int(self.mic_level)}%")
            self.mic_level *= 0.85                 # falls back when the sound stops
        except Exception:
            return
        self.after(60, self._draw_meter)

    def _stop_streams(self) -> None:
        for pr in self.streams:
            try:
                pr.terminate()
            except Exception:
                pass
        self.streams = []

    def toggle_live(self) -> None:
        if self.live_on:
            self.live_on = False
            self._stop_streams()
            self.live_btn.configure(text="● Live mic")
            self.status.configure(text="Live mic stopped.")
            return
        if not which("arecord"):
            self.status.configure(text="arecord not found. Install alsa-utils.")
            return
        self.live_on = True
        self.live_btn.configure(text="■ Stop live")
        self.status.configure(text="Live mic on — talk and watch the bars.")

        def go() -> None:
            for dev in self._capture_devices():
                threading.Thread(target=self._stream, args=(dev, None, None), daemon=True).start()
        threading.Thread(target=go, daemon=True).start()

    def _make_tone(self, path: Optional[Path] = None, side: str = "") -> None:
        try:
            import math
            import struct
            rate = 48000
            frames = bytearray()
            for i in range(rate * 2):
                # default: left 440 Hz for 1s, then right 660 Hz for 1s.
                # side "L"/"R": that side only, 2 s, a sweep so rattles are audible.
                t = i / rate
                if side:
                    f = 300 + 900 * t / 2
                    v = math.sin(2 * math.pi * f * t) * 0.45
                    l, r = (v, 0.0) if side == "L" else (0.0, v)
                else:
                    l = math.sin(2 * math.pi * 440 * t) * (0.35 if t < 1.0 else 0.0)
                    r = math.sin(2 * math.pi * 660 * t) * (0.35 if t >= 1.0 else 0.0)
                frames += struct.pack("<hh", int(l * 32767), int(r * 32767))
            with wave.open(str(path or self.tone_path), "wb") as w:
                w.setnchannels(2)
                w.setsampwidth(2)
                w.setframerate(rate)
                w.writeframes(bytes(frames))
        except Exception:
            pass

    def _speaker_device(self) -> Optional[str]:
        """The laptop's own speakers, not HDMI/DP. On gaming laptops (Dell G15
        5511, field test 13/12) card 0 is often the NVIDIA HDMI audio, so the
        default device played into a monitor that isn't there."""
        if getattr(self, "_spk_dev", None) is not None:
            return self._spk_dev or None
        out = run_cmd(["aplay", "-l"], timeout=6)
        devs = re.findall(r"card (\d+): ([^\n]*?), device (\d+): ([^\n]*)", out)
        good = [(c, d, f"{n} {dn}") for c, n, d, dn in devs
                if not re.search(r"HDMI|DisplayPort|\bDP\b|NVidia|NVIDIA", f"{n} {dn}", re.I)]
        good.sort(key=lambda x: 0 if re.search(r"Analog|ALC|Speaker|Headphone", x[2], re.I) else 1)
        dev = f"plughw:{good[0][0]},{good[0][1]}" if good else ""
        for card in sorted({c for c, _, _ in good}):
            for ctl in ("Master", "Speaker", "Headphone", "PCM", "Front", "Bass Speaker"):
                subprocess.run(["amixer", "-q", "-c", card, "sset", ctl, "90%", "unmute"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=4)
            subprocess.run(["amixer", "-q", "-c", card, "sset", "Auto-Mute Mode", "Disabled"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=4)
        bb("speaker_setup", devices=out[-800:], chosen=dev or "default",
           controls=run_cmd(["amixer", "-c", good[0][0], "scontents"], timeout=6)[-1200:] if good else "")
        self._spk_dev = dev
        return dev or None

    def _player(self) -> Optional[List[str]]:
        if which("aplay"):
            dev = self._speaker_device()
            return ["aplay", "-q"] + (["-D", dev] if dev else [])
        if which("paplay"):
            return ["paplay"]
        return None

    def play_tone(self, path: Optional[Path] = None, label: str = "") -> None:
        player = self._player()
        if not player:
            self.status.configure(text="No paplay/aplay found. Install alsa-utils.")
            return
        if self.proc and self.proc.poll() is None:
            try:
                self.proc.terminate()
            except Exception:
                pass
        self.status.configure(text=f"Playing {label or 'left, then right'}...")
        try:
            self.proc = subprocess.Popen(player + [str(path or self.tone_path)],
                                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception as e:
            self.status.configure(text=f"Playback error: {e}")

    def record(self) -> None:
        if not which("arecord"):
            self.status.configure(text="arecord not found. Install alsa-utils.")
            return
        if self.live_on:
            self.toggle_live()
            time.sleep(0.3)
        self.status.configure(text="Recording 3 seconds... talk now")
        self.update_idletasks()

        def worker() -> None:
            # Laptops (10th gen+ Intel) often have the built-in mic on a
            # separate PCM (SOF DMIC, e.g. hw:0,6), not the default one.
            # Record every capture device at once and keep the loudest.
            # Field test 9/12: the 7410 mic "failed" on the default device.
            try:
                targets = self._capture_devices()
                bufs = {dev: bytearray() for dev in targets}
                threads = [threading.Thread(target=self._stream, args=(dev, 3, bufs[dev]), daemon=True)
                           for dev in targets]
                for t in threads:
                    t.start()
                for t in threads:
                    t.join(timeout=10)
                self._stop_streams()
                results = []
                for i, dev in enumerate(targets):
                    out = self.wav_path.with_name(f"mic_test_{i}.wav")
                    with wave.open(str(out), "wb") as w:
                        w.setnchannels(2)
                        w.setsampwidth(2)
                        w.setframerate(48000)
                        w.writeframes(bytes(bufs[dev]))
                    loud, quiet = mic_signal(bytes(bufs[dev]))
                    results.append((loud, quiet, dev, bytes(bufs[dev]), out))
                results.sort(key=lambda x: (mic_heard(x[0], x[1]), x[0]), reverse=True)
                loud, quiet, dev, raw, out = results[0]
                heard = mic_heard(loud, quiet)
                if heard and loud < 1500:       # quiet mic: raise it so playback is audible
                    import array
                    gain = min(60.0, 3000 / loud)
                    boosted = array.array("h", (max(-32768, min(32767, int(v * gain)))
                                                for v in array.array("h", raw[:len(raw) // 2 * 2])))
                    with wave.open(str(out), "wb") as w:
                        w.setnchannels(2)
                        w.setsampwidth(2)
                        w.setframerate(48000)
                        w.writeframes(boosted.tobytes())
                pct = min(100, int(loud / 32768 * 400))
                shutil.copyfile(out, self.wav_path)
                bb("mic_devices", levels={x[2]: [round(x[0]), round(x[1])] for x in results},
                   chosen=dev, heard=heard, source=self.mic_source)
                self.after(0, lambda: self._record_done(pct, dev, heard))
            except Exception as e:
                msg = str(e)
                bb("mic_error", error=msg)
                self.after(0, lambda: self.status.configure(text=f"Recording failed: {msg}"))

        threading.Thread(target=worker, daemon=True).start()

    def _record_done(self, pct: int, dev: str = "", heard: bool = True) -> None:
        self.level["value"] = max(pct, 5) if heard else pct
        name = self.mic_source or dev
        if heard:
            self.status.configure(text=f"Recording OK ({name}). Play it back to confirm.")
        elif self.mic_choices > 1 and self.mic_try + 1 < self.mic_choices:
            self.mic_try += 1
            self.status.configure(
                text=f"Nothing heard on {name}. Switched to the next mic input: press Record and talk again.")
        else:
            self.mic_try = 0
            self.status.configure(text="Nothing heard on any mic input. Check the mic mute key (F4 / Fn), then try again.")

    def play_recording(self) -> None:
        if not self.wav_path.is_file():
            self.status.configure(text="No recording yet.")
            return
        player = self._player()
        if not player:
            return
        self.status.configure(text="Playing recording...")
        try:
            self.proc = subprocess.Popen(player + [str(self.wav_path)],
                                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception as e:
            self.status.configure(text=f"Playback error: {e}")

    def finish(self, result: str) -> None:
        self.live_on = False
        self._stop_streams()
        if self.proc and self.proc.poll() is None:
            try:
                self.proc.terminate()
            except Exception:
                pass
        if self.mode == "speakers":
            bad = [side for side, var in (("left", self.bad_l), ("right", self.bad_r)) if var.get()]
            if bad:
                self.parent.test_notes["Speakers"] = " + ".join(bad) + " speaker bad"
                if result == "Passed":
                    result = "Failed"
        super().finish(result)


# ---------------------------------------------------------------------------
# webcam test
# ---------------------------------------------------------------------------

class WebcamTestWindow(TestWindow):
    def __init__(self, parent: "AetherApp"):
        super().__init__(parent, "Webcam Test", "900x680")
        self.parent = parent
        self.header("WEBCAM TEST", "Open the live preview, then capture a snapshot for the report.")
        self.proc: Optional[subprocess.Popen] = None
        self.snapshot = parent.report_dir / f"webcam_{int(time.time())}.png"
        self.image_label = tk.Label(self, bg=BG2, fg=MUTED, text="No snapshot yet",
                                    font=(FONT, 14))
        self.image_label.pack(fill="both", expand=True, padx=18, pady=8)
        self.status = ttk.Label(self, text=self._device_text(), style="Muted.TLabel")
        self.status.pack(anchor="w", padx=18)
        row = ttk.Frame(self, padding=(18, 8))
        row.pack(fill="x")
        ttk.Button(row, text="▶ Live camera (start / stop)", style="Action.TButton",
                   command=self.preview).pack(side="left", padx=4)
        ttk.Button(row, text="Capture snapshot", style="Action.TButton",
                   command=self.capture).pack(side="left", padx=4)
        self.footer()

    def _device_text(self) -> str:
        cams = self.parent.specs.get("radios", {}).get("cameras", []) if self.parent.specs else []
        return "Camera: " + (", ".join(cams) if cams else "not detected by /sys")

    def _first_video(self) -> Optional[str]:
        vids = sorted(Path("/dev").glob("video*"))
        return str(vids[0]) if vids else None

    def preview(self) -> None:
        """Live picture inside this window (field ask 13/12: see quality and
        movement, not only a snapshot). ffmpeg streams PPM frames that Tk shows
        without extra libraries; without ffmpeg, fswebcam refreshes ~1 fps."""
        dev = self._first_video()
        if not dev:
            self.status.configure(text="No /dev/video* device found.")
            return
        if getattr(self, "live", False):
            self.live = False
            self._stop_live()
            self.status.configure(text="Live preview stopped.")
            return
        self.live = True
        self.frame_q: List[bytes] = []
        self.status.configure(text="Live preview on — move in front of the camera. Press again to stop.")
        threading.Thread(target=self._live_worker, args=(dev,), daemon=True).start()
        self.after(80, self._show_frame)

    def _stop_live(self) -> None:
        pr = getattr(self, "live_proc", None)
        if pr and pr.poll() is None:
            try:
                pr.terminate()
            except Exception:
                pass
        self.live_proc = None

    def _live_worker(self, dev: str) -> None:
        if which("ffmpeg"):
            cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "v4l2", "-i", dev,
                   "-vf", "fps=15,scale=640:-2", "-f", "image2pipe", "-vcodec", "ppm", "-"]
            try:
                self.live_proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                f = self.live_proc.stdout
                while self.live and f:
                    head = b""
                    while head.count(b"\n") < 3:          # "P6\nW H\n255\n"
                        ch = f.read(1)
                        if not ch:
                            raise EOFError
                        head += ch
                    parts = head.split()
                    w, h = int(parts[1]), int(parts[2])
                    body = f.read(w * h * 3)
                    if len(body) < w * h * 3:
                        raise EOFError
                    self.frame_q = [head + body]          # keep only the newest frame
                return
            except Exception as e:
                err = ""
                try:
                    err = (self.live_proc.stderr.read() or b"").decode(errors="ignore")[-300:] if self.live_proc else ""
                except Exception:
                    pass
                bb("webcam_live_error", error=str(e), ffmpeg=err)
        # fallback: snapshots in a loop
        tmp = Path("/tmp/aether_live.png")
        while self.live and which("fswebcam"):
            subprocess.run(["fswebcam", "-q", "-d", dev, "-r", "640x480", "--no-banner", "--png", "1",
                            str(tmp)], timeout=10, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if tmp.is_file():
                self.frame_q = [tmp.read_bytes()]

    def finish(self, result: str) -> None:
        self.live = False
        self._stop_live()
        super().finish(result)

    def _show_frame(self) -> None:
        if not getattr(self, "live", False):
            return
        if self.frame_q:
            data = self.frame_q.pop()
            try:
                if data[:2] in (b"P6", b"P5"):
                    # Tk 8.6 reads PPM only as raw bytes; base64 works for PNG/GIF only (field 16/12)
                    img = tk.PhotoImage(data=data, format="ppm")
                else:
                    import base64
                    img = tk.PhotoImage(data=base64.b64encode(data))
                self.image_label.configure(image=img, text="")
                self.image_label.image = img
            except Exception as e:
                if not getattr(self, "_frame_err_logged", False):
                    self._frame_err_logged = True
                    bb("webcam_frame_error", error=str(e)[:200], head=repr(data[:16]))
                    self.status.configure(text=f"Camera works but the preview can't be shown here ({e}). Use Capture snapshot.")
        self.after(60, self._show_frame)

    def capture(self) -> None:
        dev = self._first_video()
        if not dev:
            self.status.configure(text="No /dev/video* device found.")
            return
        self.status.configure(text="Capturing...")
        self.update_idletasks()
        ok = False
        # fswebcam is small and writes PNG directly, which Tk can display
        # without Pillow.  ffmpeg is the fallback if it is installed.
        if which("fswebcam"):
            for args in (
                ["fswebcam", "-d", dev, "-r", "1280x720", "--no-banner", "--png", "9",
                 str(self.snapshot)],
                ["fswebcam", "-d", dev, "-r", "1280x720", "--no-banner", str(self.snapshot)],
            ):
                try:
                    subprocess.run(args, timeout=15, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL)
                    if self.snapshot.is_file() and self.snapshot.stat().st_size > 1000:
                        ok = True
                        break
                except Exception:
                    pass
        if not ok and which("ffmpeg"):
            tries = [
                ["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "v4l2",
                 "-video_size", "1280x720", "-i", dev, "-frames:v", "1", "-y", str(self.snapshot)],
                ["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "v4l2",
                 "-i", dev, "-frames:v", "1", "-y", str(self.snapshot)],
            ]
            for cmd in tries:
                try:
                    subprocess.run(cmd, timeout=15, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL)
                    if self.snapshot.is_file() and self.snapshot.stat().st_size > 1000:
                        ok = True
                        break
                except Exception:
                    pass
        if ok:
            try:
                # Tk 8.6 reads JPEG on Linux if the image is valid; PNG is safer.
                from PIL import Image, ImageTk  # optional
                img = Image.open(self.snapshot)
                img.thumbnail((820, 480))
                self._imgtk = ImageTk.PhotoImage(img)
            except Exception:
                try:
                    self._imgtk = tk.PhotoImage(file=str(self.snapshot))
                except Exception:
                    self._imgtk = None
            if getattr(self, "_imgtk", None):
                self.image_label.configure(image=self._imgtk, text="")
            else:
                self.image_label.configure(text=f"Snapshot saved:\n{self.snapshot}")
            self.status.configure(text=f"Snapshot saved: {self.snapshot.name}")
        else:
            self.status.configure(text="Capture failed. Try the live preview or check the camera.")

    def finish(self, result: str) -> None:
        if self.proc and self.proc.poll() is None:
            try:
                self.proc.terminate()
            except Exception:
                pass
        super().finish(result)


# ---------------------------------------------------------------------------
# Wi-Fi / Bluetooth / USB
# ---------------------------------------------------------------------------

class RadioTestWindow(TestWindow):
    """Shared layout for Wi-Fi and Bluetooth: one big YES / NO line and a
    plain list of what was found, like the Windows panel.  The scan starts
    by itself; raw command output goes to the black box, not the screen.
    Field test 9/12: the technician could not tell from the raw bluetoothctl
    and nmcli output whether the card worked."""

    TITLE = ""
    WHAT = ""
    HINT = ""
    EMPTY = ""

    def __init__(self, parent: "AetherApp"):
        super().__init__(parent, f"{self.TITLE} Test", "860x620")
        self.header(f"{self.TITLE.upper()} TEST", self.HINT or f"Looking for nearby {self.WHAT}. "
                    "Turn on a phone's hotspot / Bluetooth nearby if the list stays empty.")
        self.banner = tk.Label(self, text="Checking...", bg=BG, fg=YELLOW,
                               font=(FONT, 22, "bold"), anchor="w")
        self.banner.pack(fill="x", padx=18, pady=(6, 0))
        self.sub = ttk.Label(self, text="", style="Muted.TLabel")
        self.sub.pack(anchor="w", padx=18)
        self.listbox = tk.Listbox(self, bg=BG2, fg=TEXT, font=(FONT, 13), relief="flat",
                                  highlightthickness=0, activestyle="none")
        self.listbox.pack(fill="both", expand=True, padx=18, pady=8)
        row = ttk.Frame(self, padding=(18, 4))
        row.pack(fill="x")
        self.again = ttk.Button(row, text="↻ Scan again", style="Action.TButton", command=self.start)
        self.again.pack(side="left", padx=4)
        self.footer()
        self.after(300, self.start)

    def start(self) -> None:
        self.again.configure(state="disabled")
        self.banner.configure(text="Checking...", fg=YELLOW)
        self.sub.configure(text=f"Scanning for {self.WHAT}, about 10 seconds...")
        self.listbox.delete(0, "end")

        def worker() -> None:
            try:
                card, items, detail = self.probe()
            except Exception as e:
                card, items, detail = None, [], f"error: {e}"
            try:
                self.after(0, lambda: self.show(card, items, detail))
            except Exception:
                pass  # window closed during the scan
        threading.Thread(target=worker, daemon=True).start()

    def probe(self) -> Tuple[Optional[str], List[str], str]:
        raise NotImplementedError

    def show(self, card: Optional[str], items: List[str], detail: str) -> None:
        try:
            if not self.winfo_exists():
                return
        except tk.TclError:
            return
        self.again.configure(state="normal")
        for it in items:
            self.listbox.insert("end", "  " + it)
        if card is None:
            self.banner.configure(text=f"✕  NO {self.TITLE.upper()} CARD FOUND", fg=RED)
            self.sub.configure(text=detail or "The card is missing, disabled in BIOS, or has no driver. Press FAIL.")
        elif items:
            self.banner.configure(text=f"✓  {self.TITLE.upper()} WORKS — {len(items)} found", fg=GREEN)
            self.sub.configure(text=f"{card}.  Press PASS.")
        else:
            self.banner.configure(text=f"?  CARD FOUND, NOTHING NEARBY", fg=YELLOW)
            self.sub.configure(text=self.EMPTY or f"Card: {card}. Turn on a phone's hotspot / Bluetooth "
                                    "and press Scan again.")
            self.listbox.insert("end", "  (nothing found yet)")
        bb(f"{self.TITLE.lower()}_scan", card=card, found=len(items), detail=detail[:1500])


class WifiTestWindow(RadioTestWindow):
    TITLE = "Wi-Fi"
    WHAT = "Wi-Fi networks"

    def probe(self) -> Tuple[Optional[str], List[str], str]:
        run_cmd(["rfkill", "unblock", "wifi"], timeout=5)
        ifaces = re.findall(r"Interface\s+(\S+)", run_cmd(["iw", "dev"], timeout=5))
        if not ifaces:
            return None, [], run_cmd(["rfkill", "list"], timeout=5)
        card = "Wi-Fi card " + ", ".join(ifaces)
        nets: Dict[str, int] = {}
        status = ""
        if which("nmcli"):
            run_cmd(["nmcli", "radio", "wifi", "on"], timeout=5)
            status = run_cmd(["nmcli", "device", "status"])
            run_cmd(["nmcli", "dev", "wifi", "rescan"], timeout=8)
            time.sleep(3)
            for line in run_cmd(["nmcli", "-t", "-f", "SIGNAL,SSID", "dev", "wifi", "list"], timeout=12).splitlines():
                sig, _, ssid = line.partition(":")
                ssid = ssid.replace("\\:", ":").strip()
                if ssid and sig.isdigit():
                    nets[ssid] = max(nets.get(ssid, 0), int(sig))
        if not nets:  # NetworkManager could not scan: ask the card directly
            for ifc in ifaces:
                run_cmd(["ip", "link", "set", ifc, "up"], timeout=5)
                out = run_cmd(["iw", "dev", ifc, "scan"], timeout=20)
                cur = None
                for line in out.splitlines():
                    m = re.search(r"signal: (-?[0-9.]+) dBm", line)
                    if m:
                        cur = min(100, max(0, 2 * (int(float(m.group(1))) + 100)))
                    m = re.search(r"SSID: (.+)", line)
                    if m and m.group(1).strip():
                        nets[m.group(1).strip()] = max(nets.get(m.group(1).strip(), 0), cur or 0)
        items = [f"{name}    {'▂▄▆█'[:max(1, min(4, sig // 25 + 1))]}  {sig}%"
                 for name, sig in sorted(nets.items(), key=lambda kv: -kv[1])]
        return card, items, status


class BluetoothTestWindow(RadioTestWindow):
    TITLE = "Bluetooth"
    WHAT = "Bluetooth devices"

    def probe(self) -> Tuple[Optional[str], List[str], str]:
        if not which("bluetoothctl"):
            return None, [], "bluetoothctl not installed"
        run_cmd(["rfkill", "unblock", "bluetooth"], timeout=5)
        show = run_cmd(["bluetoothctl", "show"], timeout=8)
        m = re.search(r"Controller ([0-9A-F:]{17})", show)
        if not m:
            return None, [], show[:400] or run_cmd(["rfkill", "list"], timeout=5)
        run_cmd(["bluetoothctl", "power", "on"], timeout=6)
        run_cmd(["bluetoothctl", "--timeout", "10", "scan", "on"], timeout=15)
        items = []
        for line in run_cmd(["bluetoothctl", "devices"], timeout=6).splitlines():
            mm = re.match(r"Device ([0-9A-F:]{17})\s*(.*)", line.strip())
            if mm:
                name = mm.group(2).strip()
                if not name or name.replace("-", ":") == mm.group(1):
                    name = f"(no name) {mm.group(1)}"
                items.append(name)
        items.sort(key=lambda n: n.startswith("(no name)"))
        return f"Bluetooth card {m.group(1)}", items, show


class TouchscreenTestWindow(TestWindow):
    """The whole panel is a grid: every square must turn green under a finger.
    Field request 23/12: cover the full screen, and three results — all of it
    works, some parts are dead, or no touch at all."""

    CELL = 110  # about 2 cm on a 14" Full HD panel

    def __init__(self, parent: "AetherApp"):
        super().__init__(parent, "Touchscreen Test", "980x680")
        self.attributes("-fullscreen", True)
        self.geometry(f"{self.winfo_screenwidth()}x{self.winfo_screenheight()}+0+0")
        self.cells: set = set()
        self.panel = False
        self._press: Optional[Tuple[int, int]] = None
        self._moved = False
        self.w = self.h = 0
        self.canvas = tk.Canvas(self, bg=BG2, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", self.on_size)
        self.canvas.bind("<Button-1>", self.on_down)
        self.canvas.bind("<B1-Motion>", self.on_touch)
        self.canvas.bind("<ButtonRelease-1>", self.on_up)
        for seq in ("<Escape>", "<Return>", "<space>"):
            self.bind(seq, lambda e: self.ask_result())

    # -- grid --
    def on_size(self, e: tk.Event) -> None:
        if (e.width, e.height) == (self.w, self.h):
            return
        self.w, self.h = e.width, e.height
        self.cols = max(8, round(self.w / self.CELL))
        self.rows = max(5, round(self.h / self.CELL))
        self.cells = set()
        self.ask_result() if self.panel else self.draw_grid()

    def _box(self, c: int, r: int, x0: float = 0, y0: float = 0, w: float = 0, h: float = 0) -> Tuple[float, ...]:
        w, h = w or self.w, h or self.h
        return (x0 + c * w / self.cols, y0 + r * h / self.rows,
                x0 + (c + 1) * w / self.cols, y0 + (r + 1) * h / self.rows)

    def draw_grid(self) -> None:
        self.panel = False
        self.canvas.configure(cursor="")
        self.canvas.delete("all")
        self.squares = {(c, r): self.canvas.create_rectangle(
            *self._box(c, r), fill=GREEN if (c, r) in self.cells else BG2, outline=BG3)
            for c in range(self.cols) for r in range(self.rows)}
        cx, cy = self.w // 2, self.h // 2
        self.canvas.create_text(cx, cy - 78, text="Slide your FINGER over every square, edges and corners too",
                                fill=TEXT, font=(FONT, 17, "bold"))
        self.count = self.canvas.create_text(cx, cy - 42, text="", fill=TEXT, font=(FONT, 14))
        self.done_box = (cx - 170, cy - 14, cx + 170, cy + 46)
        self.canvas.create_rectangle(*self.done_box, fill=BRAND, outline="")
        self.canvas.create_text(cx, cy + 16, text="Tap here when finished", fill="#08111f", font=(FONT, 15, "bold"))
        self.canvas.create_text(cx, cy + 74, text="(no touch at all? click it with the touchpad, or press Enter)",
                                fill=TEXT, font=(FONT, 11))
        self._count()

    def _count(self) -> None:
        self.canvas.itemconfigure(self.count, text=f"{len(self.cells)} / {self.cols * self.rows} squares")

    def on_down(self, e: tk.Event) -> None:
        self._press, self._moved = (e.x, e.y), False
        self.on_touch(e)

    def on_touch(self, e: tk.Event) -> None:
        if self.panel or not self.w or self._press is None:
            return
        if abs(e.x - self._press[0]) + abs(e.y - self._press[1]) > 25:
            self._moved = True
        cell = (int(e.x * self.cols // self.w), int(e.y * self.rows // self.h))
        if cell in self.squares and cell not in self.cells:
            self.cells.add(cell)
            self.canvas.itemconfigure(self.squares[cell], fill=GREEN)
            self._count()

    def on_up(self, e: tk.Event) -> None:
        press, self._press = self._press, None
        if self.panel or press is None:
            return
        if len(self.cells) >= self.cols * self.rows:
            self.after(300, self.ask_result)
            return
        x0, y0, x1, y1 = self.done_box
        # a tap on the button, not a finger sliding across it
        if not self._moved and x0 <= e.x <= x1 and y0 <= e.y <= y1:
            self.ask_result()

    # -- result --
    def dead_zones(self) -> str:
        """Where the missed squares are, in words: 'top left, bottom right'."""
        names = []
        for r, v in enumerate(("top", "middle", "bottom")):
            for c, h in enumerate(("left", "centre", "right")):
                if any((x, y) not in self.cells and x * 3 // self.cols == c and y * 3 // self.rows == r
                       for x in range(self.cols) for y in range(self.rows)):
                    names.append(f"{v} {h}")
        return ", ".join(names)

    def ask_result(self) -> None:
        if self.panel or not self.w:
            return
        self.panel = True
        total = self.cols * self.rows
        missed = total - len(self.cells)
        cv = self.canvas
        cv.delete("all")
        cx = self.w // 2
        cv.create_text(cx, 46, text="TOUCHSCREEN RESULT", fill=BRAND, font=(FONT, 26, "bold"))
        cv.create_text(cx, 88, text=("Every square answered." if not missed else
                                     f"{missed} of {total} squares did not answer (red). Missed them by mistake? Continue the test."),
                       fill=TEXT, font=(FONT, 14))
        mh = max(120, self.h - 330)
        mw = min(self.w - 80, mh * self.w / self.h)
        mh = mw * self.h / self.w
        for c in range(self.cols):
            for r in range(self.rows):
                cv.create_rectangle(*self._box(c, r, cx - mw / 2, 116, mw, mh), outline=BG,
                                    fill=GREEN if (c, r) in self.cells else RED)
        y = self.h - 130
        bw = min(300, (self.w - 80) // 3)
        self._button(cx - bw - 16, y, bw, "ALL WORKING  ✓", GREEN, lambda: self.done("all"))
        self._button(cx, y, bw, "SOME PARTS DEAD  !", YELLOW, lambda: self.done("parts"))
        self._button(cx + bw + 16, y, bw, "NO TOUCH AT ALL  ✕", RED, lambda: self.done("none"))
        y += 72
        self._button(cx - bw - 16, y, bw, "Continue the test", BG3, self.draw_grid, TEXT)
        self._button(cx, y, bw, "Skip", BG3, lambda: self.finish("Skipped"), TEXT)
        if self.parent.can_redo():
            self._button(cx + bw + 16, y, bw, "↻ Redo an earlier test", BG3, lambda: self.finish("Redo"), TEXT)

    def _button(self, x: float, y: float, w: float, text: str, color: str, cmd: Any, fg: str = "#08111f") -> None:
        box = self.canvas.create_rectangle(x - w / 2, y - 28, x + w / 2, y + 28, fill=color, outline="")
        label = self.canvas.create_text(x, y, text=text, fill=fg, font=(FONT, 13, "bold"))
        for item in (box, label):
            self.canvas.tag_bind(item, "<Button-1>", lambda e, c=cmd: self.after(10, c))

    def done(self, what: str) -> None:
        total = self.cols * self.rows
        bb("touchscreen_result", result=what, touched=len(self.cells), total=total, dead=self.dead_zones())
        if what == "parts":
            self.parent.test_notes["Touchscreen"] = "Some parts of the touchscreen do not work" + (
                f": {self.dead_zones()}" if self.dead_zones() else "")
        elif what == "none":
            self.parent.test_notes["Touchscreen"] = "No touch at all"
        self.finish("Passed" if what == "all" else "Failed")


class ExteriorWindow(TestWindow):
    """Outside condition, A / B / C.  Mandatory: there is no skip and the window
    can't be closed without an answer (field request 23/12)."""

    GRADES = [
        ("A", GREEN, "Very clean", "No dents or cracks.\nLight marks at most."),
        ("B", YELLOW, "Normal use", "Visible scratches or worn edges.\nNothing broken."),
        ("C", RED, "Clear damage", "Dent, crack, broken part\nor deep scratches."),
    ]

    def __init__(self, parent: "AetherApp"):
        super().__init__(parent, "Outside condition", "900x600")
        self.header("OUTSIDE CONDITION", "Close the lid and look: lid, base, edges, hinges, screen frame, "
                                         "keyboard area, screws and rubber feet. Then choose.")
        self.protocol("WM_DELETE_WINDOW", lambda: None)
        self.unbind("<Escape>")
        self.picked = parent.exterior
        row = ttk.Frame(self, padding=(18, 10))
        row.pack(fill="both", expand=True)
        self.cards: Dict[str, tk.Frame] = {}
        for i, (g, color, title, text) in enumerate(self.GRADES):
            row.columnconfigure(i, weight=1, uniform="g")
            card = tk.Frame(row, bg=BG2, highlightthickness=4, highlightbackground=BG3, cursor="hand2")
            card.grid(row=0, column=i, sticky="nsew", padx=8, pady=4)
            parts = [tk.Label(card, text=g, bg=BG2, fg=color, font=(FONT, 56, "bold")),
                     tk.Label(card, text=title, bg=BG2, fg=TEXT, font=(FONT, 15, "bold")),
                     tk.Label(card, text=text, bg=BG2, fg=MUTED, font=(FONT, 11), justify="center")]
            for w in [card] + parts:
                w.bind("<Button-1>", lambda e, g=g: self.pick(g))
            for i, w in enumerate(parts):
                w.pack(pady=(24 if i == 0 else 6, 6), padx=6)
            self.cards[g] = card
        row.rowconfigure(0, weight=1)
        ttk.Label(self, text="What is wrong outside? (optional — for example: dent on the lid, missing screw)",
                  style="Muted.TLabel").pack(anchor="w", padx=26)
        self.note = tk.Entry(self, bg=BG2, fg=TEXT, insertbackground=TEXT, relief="flat", font=(FONT, 13))
        self.note.pack(fill="x", padx=26, pady=(4, 8), ipady=6)
        self.note.insert(0, parent.exterior_note)
        foot = ttk.Frame(self, padding=12)
        foot.pack(side="bottom", fill="x")
        self.save = ttk.Button(foot, text="Choose A, B or C first", style="Action.TButton",
                               command=self.store, state="disabled")
        self.save.pack(side="right", padx=4)
        if parent.can_redo():
            ttk.Button(foot, text="↻ Redo an earlier test", style="Skip.TButton",
                       command=lambda: self.finish("Redo")).pack(side="left", padx=8)
        if self.picked:
            self.pick(self.picked)

    def pick(self, g: str) -> None:
        self.picked = g
        for k, card in self.cards.items():
            card.configure(highlightbackground=BRAND if k == g else BG3)
        self.save.configure(state="normal", text=f"Save condition {g}")

    def store(self) -> None:
        if not self.picked:
            return
        self.parent.exterior = self.picked
        self.parent.exterior_note = self.note.get().strip()
        self.finish("Done")


class SensorInfoWindow(TestWindow):
    """Fingerprint reader / IR face camera: shows what was found and lets the
    technician try it.  Linux can't enroll most of these sensors, so the check
    is: detected + (where possible) it answers."""

    def __init__(self, parent: "AetherApp", kind: str):
        self.kind = kind
        title = "Fingerprint Reader" if kind == "fp" else "Face / IR Camera"
        super().__init__(parent, title, "820x560")
        specs = parent.specs or {}
        dev = (specs.get("inputs", {}) or {}).get("fingerprint", "") if kind == "fp" else \
              (specs.get("radios", {}) or {}).get("ir_camera", "")
        self.header(title.upper(), "Detected device:")
        tk.Label(self, text=f"✓  {dev}", bg=BG, fg=GREEN, font=(FONT, 18, "bold"),
                 anchor="w").pack(fill="x", padx=18, pady=(4, 8))
        self.status = ttk.Label(self, text="", style="Muted.TLabel", wraplength=760, justify="left")
        self.status.pack(anchor="w", padx=18)
        self.img_label = tk.Label(self, bg=BG)
        self.img_label.pack(pady=8)
        row = ttk.Frame(self, padding=(18, 4))
        row.pack(fill="x")
        if kind == "fp":
            self.status.configure(text="Touch the sensor and press «Check sensor». If the sensor answers, press PASS. "
                                       "Many Dell/HP sensors only work in Windows — then press PASS if it is detected "
                                       "and not physically damaged.")
            ttk.Button(row, text="Check sensor", style="Action.TButton", command=self.check_fp).pack(side="left", padx=4)
        else:
            self.status.configure(text="Press «Capture IR frame» and hold your face in front of the camera. "
                                       "An IR camera shows a grey picture; the small red IR light may blink.")
            ttk.Button(row, text="Capture IR frame", style="Action.TButton", command=self.capture_ir).pack(side="left", padx=4)
        self.footer()

    def check_fp(self) -> None:
        def worker() -> None:
            out = run_cmd(["fprintd-list", "root"], timeout=10) if which("fprintd-list") else ""
            ok = bool(re.search(r"Fingerprints for user|found \d+ devices|Using device", out, re.I))
            msg = ("✓ The sensor answers (libfprint driver found)." if ok else
                   "No Linux driver for this sensor — check it is present and undamaged, then PASS or FAIL.")
            bb("fingerprint_check", ok=ok, out=out[-300:])
            try:
                self.after(0, lambda: self.status.configure(text=msg))
            except Exception:
                pass
        threading.Thread(target=worker, daemon=True).start()

    def capture_ir(self) -> None:
        dev = ""
        for v in sorted(Path("/sys/class/video4linux").glob("video*")):
            if re.search(r"\bIR\b|infrared|Integrated I$|Hello", Path(v / "name").read_text(errors="ignore") if (v / "name").exists() else "", re.I):
                dev = f"/dev/{v.name}"
                break
        if not dev or not which("fswebcam"):
            self.status.configure(text="Could not open the IR camera from Linux — PASS if it is detected and the lens is undamaged.")
            return
        out = self.parent.report_dir / "ir_frame.jpg"

        def worker() -> None:
            run_cmd(["fswebcam", "-d", dev, "-r", "640x360", "--no-banner", "-p", "GREY", str(out)], timeout=15)
            if not out.exists():
                run_cmd(["fswebcam", "-d", dev, "--no-banner", str(out)], timeout=15)
            bb("ir_capture", ok=out.exists())
            try:
                self.after(0, self._show_ir, out)
            except Exception:
                pass
        threading.Thread(target=worker, daemon=True).start()

    def _show_ir(self, out: Path) -> None:
        if not out.exists():
            self.status.configure(text="No picture from the IR camera. FAIL if Windows Hello also doesn't work.")
            return
        try:
            from PIL import Image, ImageTk
            im = Image.open(out)
            im.thumbnail((480, 270))
            self._ir_img = ImageTk.PhotoImage(im)
            self.img_label.configure(image=self._ir_img)
            self.status.configure(text="IR picture captured. If you can see your face, press PASS.")
        except Exception as e:
            self.status.configure(text=f"Captured, but can't show it: {e}")


class USBTestWindow(RadioTestWindow):
    """Lists what is plugged into the USB ports by name (like Windows) and
    read/write-tests any plugged stick.  Field test 9/12: the raw lsusb
    output needed explaining."""

    TITLE = "USB"
    WHAT = "USB devices"
    HINT = "Plug a USB mouse or stick into EACH port, one at a time, and press Scan again after each."
    EMPTY = "Nothing plugged in except this test stick. Plug a mouse or stick and press Scan again."

    SKIP = re.compile(r"root hub|Linux Foundation|Bluetooth|Fingerprint|Webcam|Camera|IR Camera|"
                      r"Integrated|Card Reader|Smart ?Card|ControlVault|WWAN|Touchscreen", re.I)

    def probe(self) -> Tuple[Optional[str], List[str], str]:
        raw = run_cmd(["lsusb"], timeout=8) if which("lsusb") else ""
        if not raw.strip():
            return None, [], "lsusb returned nothing (no USB controller)"
        items = []
        for line in raw.splitlines():
            m = re.match(r"Bus (\d+) Device \d+: ID ([0-9a-f:]+)\s*(.*)", line.strip())
            if not m:
                continue
            name = m.group(3).strip() or f"device {m.group(2)}"
            if self.SKIP.search(name):
                continue  # built-in parts, not something plugged into a port
            items.append(f"{name}   (bus {int(m.group(1))})")
        rw = self._rw()
        items += rw
        hubs = len(re.findall(r"root hub", raw))
        return f"{hubs} USB controller hubs", items, raw

    def _rw(self) -> List[str]:
        data = hw.run_json(["lsblk", "-J", "-o", "NAME,RM,RO,TYPE,MOUNTPOINT,LABEL"], timeout=10)
        out: List[str] = []
        if not isinstance(data, dict):
            return out

        def walk(node: dict) -> None:
            mp = node.get("mountpoint")
            if node.get("type") == "part" and node.get("rm") in (True, 1, "1") \
                    and node.get("ro") not in (True, 1, "1") and mp and not mp.startswith(("/mnt/aether-data", "/run/live")):
                try:
                    f = Path(mp) / ".aether_usb_rw_test.tmp"
                    blob = b"AETHER_TEST_" + os.urandom(4096 - 12)
                    f.write_bytes(blob)
                    ok = f.read_bytes() == blob
                    f.unlink()
                    out.append(f"{'✓' if ok else '✕'} read/write test on {node.get('label') or node.get('name')}: "
                               f"{'OK' if ok else 'FAILED'}")
                except Exception as e:
                    out.append(f"✕ read/write test on {node.get('name')}: {e}")
            for c in node.get("children", []) or []:
                walk(c)
        for n in data.get("blockdevices", []) or []:
            walk(n)
        return out


def disk_verdict(disk: Dict[str, Any]) -> Tuple[str, str, str]:
    """(label, colour, suggested) for one disk: Good / Weak / Bad."""
    sm = disk.get("smart") or {}
    health = str(disk.get("health") or "N/A").upper()
    life = sm.get("life_percent")
    if health == "FAILED" or (isinstance(life, int) and life < 10):
        return "BAD - replace the disk", RED, "Failed"
    if health == "WARNING" or (isinstance(life, int) and life < 50):
        return "WEAK - works now, plan a replacement", YELLOW, "Passed"
    if health in ("PASSED", "OK"):
        return "GOOD", GREEN, "Passed"
    return "UNKNOWN - disk does not report SMART", MUTED, "Passed"


class StorageTestWindow(TestWindow):
    """Disk health, like CrystalDiskInfo: one line per disk with a coloured verdict."""

    def __init__(self, parent: "AetherApp"):
        super().__init__(parent, "Hard disk health", "820x560")
        self.header("HARD DISK HEALTH", "Read from the disk itself (SMART). Nothing is written to the disk.")
        st = parent.specs.get("storage", {}) or {}
        disks = st.get("disks") or []
        self._suggest = "Passed"
        if not disks:
            ttk.Label(self, text=f"No internal disk: {st.get('summary') or 'not found'}",
                      style="SpecValue.TLabel").pack(anchor="w", padx=18, pady=6)
            self._suggest = "Failed"
        for disk in disks:
            sm = disk.get("smart") or {}
            label, colour, sug = disk_verdict(disk)
            if sug == "Failed":
                self._suggest = "Failed"
            box = tk.Frame(self, bg=BG2, highlightbackground=colour,
                           highlightthickness=2)
            box.pack(fill="x", padx=18, pady=6)
            life = sm.get("life_percent")
            big = f"{life}%" if isinstance(life, int) else label.split(" ")[0]
            tk.Label(box, text=big, fg=colour, bg=box["bg"], font=("DejaVu Sans", 30, "bold"),
                     width=6).pack(side="left", padx=10, pady=8)
            info = tk.Frame(box, bg=box["bg"])
            info.pack(side="left", fill="x", expand=True, pady=6)
            tk.Label(info, text=label, fg=colour, bg=box["bg"], font=("DejaVu Sans", 14, "bold"),
                     anchor="w").pack(fill="x")
            kind = disk.get("kind") or ""
            if (disk.get("transport") or "") == "nvme":
                kind = "NVMe SSD"
            lines = [
                f"{disk.get('size')} {kind} · {disk.get('model') or ''}".strip(" ·"),
                (f"Life left: {life}%" if isinstance(life, int)
                 else "Life left: not reported (normal for HDDs)") + f" · SMART: {disk.get('health')}",
                f"Power-on hours: {sm.get('power_on_hours') if sm.get('power_on_hours') is not None else 'N/A'}"
                f" · Power cycles: {sm.get('power_cycles') if sm.get('power_cycles') is not None else 'N/A'}"
                f" · Temp: {str(sm.get('temperature_c')) + ' C' if sm.get('temperature_c') is not None else 'N/A'}",
            ]
            if sm.get("warnings"):
                lines.append("Problems: " + "; ".join(sm.get("warnings")))
            for ln in lines:
                tk.Label(info, text=ln, fg=TEXT, bg=box["bg"], font=("DejaVu Sans", 11),
                         anchor="w", justify="left").pack(fill="x")
        ttk.Label(self, text="Green = good · Yellow = weak (sell, but tell the buyer / plan a replacement) · "
                             "Red = replace the disk", style="Muted.TLabel").pack(anchor="w", padx=18, pady=(10, 0))
        ttk.Label(self, text=f"Suggested result: {self._suggest}", style="Muted.TLabel").pack(
            anchor="w", padx=18, pady=(4, 0))
        self.footer()


class BatteryTestWindow(TestWindow):
    def __init__(self, parent: "AetherApp"):
        super().__init__(parent, "Battery & Charger", "760x520")
        self.header("BATTERY & CHARGER", "Check health, cycles and charger detection.")
        bat = parent.specs.get("battery", {}) or {}
        health = bat.get("health_percent")
        min_h = int(parent.cfg.get("min_battery_health", 70))
        one = (bat.get("batteries") or [{}])[0]
        full, design, cyc = one.get("full_wh"), one.get("design_wh"), one.get("cycle_count")
        calc = (f"Full charge now {full} Wh ÷ design {design} Wh × 100 = {health}%"
                if full and design and health is not None else "Capacity not reported by the battery")
        lines = [
            f"Health: {health if health is not None else 'N/A'}%",
            calc,
            f"Charge cycles: {cyc}" if cyc else "Charge cycles: not reported by this battery (common on Dell/HP)",
            f"Charge now: {one.get('charge_percent')}%  ·  {one.get('status') or ''}".rstrip(" ·"),
            f"Battery: {' '.join(x for x in (one.get('manufacturer'), one.get('model')) if x) or 'N/A'}",
            f"AC adapter: {'Connected' if bat.get('ac_online') else 'Not detected' if bat.get('ac_online') is False else 'Unknown'}",
            "",
            "A healthy used laptop should normally be >= 70%.",
            f"Your pass threshold is {min_h}%.",
        ]
        for line in lines:
            ttk.Label(self, text=line, style="SpecValue.TLabel" if line else "Muted.TLabel").pack(
                anchor="w", padx=18, pady=2)
        if health is None:
            self._suggest = "Passed" if not parent.cfg.get("require_battery", False) else "Failed"
        else:
            self._suggest = "Passed" if health >= min_h else "Failed"
        ttk.Label(self, text=f"Suggested result: {self._suggest}", style="Muted.TLabel").pack(
            anchor="w", padx=18, pady=(14, 0))
        self.footer()

    def finish(self, result: str) -> None:
        super().finish(result)


# ---------------------------------------------------------------------------
# main app
# ---------------------------------------------------------------------------

class AetherApp(tk.Tk):
    def __init__(self, cfg: Dict[str, Any], demo: bool = False):
        super().__init__()
        self.cfg = cfg
        self.demo = demo
        self.title(f"{APP_NAME} {APP_VERSION}")
        self.configure(bg=BG)
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        self.low_res = fit_scale(sw, sh)
        if self.low_res < 1:  # every font is in points, so this shrinks all windows
            self.tk.call("tk", "scaling", float(self.tk.call("tk", "scaling")) * self.low_res)
        self.geometry(f"{min(1280, sw)}x{min(800, sh)}+0+0")
        if cfg.get("fullscreen", True):
            try:
                self.attributes("-fullscreen", True)
            except Exception:
                pass
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.bind("<F11>", self.toggle_fullscreen)
        self.bind("<Escape>", lambda e: None)

        self.report_dir = find_data_dir(cfg)
        self.log_path = self.report_dir / "aether.log"
        BLACKBOX["path"] = self.report_dir / "blackbox.jsonl"
        try:
            uptime = Path("/proc/uptime").read_text().split()[0]
        except Exception:
            uptime = "?"
        bb("app_start", version=APP_VERSION, config=cfg.get("_config_path", "defaults"), report_dir=str(self.report_dir),
           screen=f"{sw}x{sh}", root=is_root(), uptime_s=uptime, technician=cfg.get("technician", ""),
           upload=bool(cfg.get("upload_enabled")), token_set=bool(str(cfg.get("api_token") or "").strip()),
           cmdline=Path("/proc/cmdline").read_text().strip() if Path("/proc/cmdline").exists() else "")
        free_all_keys()
        wifi_autoconnect(cfg)
        self.start_clock_and_resend()
        self.start_update_check()
        self.start_driver_pack()
        self.report_callback_exception = lambda et, ev, tb: bb(
            "tk_exception", error="".join(traceback.format_exception(et, ev, tb))[-1500:])
        self.msg_q: "queue.Queue[Tuple[str, Any]]" = queue.Queue()
        self.specs: Dict[str, Any] = {}
        self.results: Dict[str, str] = {}
        self.test_notes: Dict[str, str] = {}
        self.exterior = ""
        self.exterior_note = ""
        self.resumed: Dict[str, str] = {}  # test -> when it was done (before the restart)
        self.revision = 0
        self.report: Optional[Dict[str, Any]] = None
        self.report_files: Dict[str, Path] = {}
        self.current_step = -1
        self.running = False
        self.closed = False
        self.qr_image = None

        self._styles()
        self._build_ui()
        self._log(f"Report directory: {self.report_dir}")
        self._log(f"Config: {cfg.get('_config_path', 'built-in defaults')}")
        self._log(f"Root: {is_root()} · Linux: {is_linux()} · Demo: {demo}")
        if self.low_res < 1:
            self._log(f"Low screen resolution ({sw}x{sh}): this USB has no graphics driver for this laptop. "
                      "Other tests may fail for the same reason: check a failed one in Windows.", "warn")
        self.after(300, self._tick)
        if demo:
            self.after(500, self.start_demo)
        elif cfg.get("auto_start", True):
            self.after(1200, self.choose_mode)

    # ---------------- styling / layout ----------------

    def _styles(self) -> None:
        self.option_add("*Font", (FONT, 10))
        s = ttk.Style(self)
        try:
            s.theme_use("clam")
        except Exception:
            pass
        s.configure(".", background=BG, foreground=TEXT, font=(FONT, 10))
        s.configure("TFrame", background=BG)
        s.configure("Card.TFrame", background=BG2)
        s.configure("TLabel", background=BG, foreground=TEXT)
        s.configure("Title.TLabel", background=BG, foreground=BRAND, font=(FONT, 30, "bold"))
        s.configure("Sub.TLabel", background=BG, foreground=MUTED, font=(FONT, 12))
        s.configure("Step.TLabel", background=BG2, foreground=TEXT, font=(FONT, 12, "bold"))
        s.configure("StepMuted.TLabel", background=BG2, foreground=MUTED, font=(FONT, 10))
        s.configure("TestTitle.TLabel", background=BG, foreground=BRAND, font=(FONT, 22, "bold"))
        s.configure("Muted.TLabel", background=BG, foreground=MUTED, font=(FONT, 10))
        s.configure("SpecValue.TLabel", background=BG, foreground=TEXT, font=(FONT, 12, "bold"))
        s.configure("CardTitle.TLabel", background=BG2, foreground=BRAND, font=(FONT, 13, "bold"))
        s.configure("Action.TButton", background=BRAND, foreground="#08111f",
                    font=(FONT, 11, "bold"), padding=(14, 9), borderwidth=0)
        s.map("Action.TButton", background=[("active", "#fb923c")])
        s.configure("Pass.TButton", background=GREEN, foreground="#08111f",
                    font=(FONT, 11, "bold"), padding=(14, 9), borderwidth=0)
        s.map("Pass.TButton", background=[("active", "#4ade80")])
        s.configure("Fail.TButton", background=RED, foreground="white",
                    font=(FONT, 11, "bold"), padding=(14, 9), borderwidth=0)
        s.map("Fail.TButton", background=[("active", "#f87171")])
        s.configure("Skip.TButton", background=BG3, foreground=TEXT,
                    font=(FONT, 10, "bold"), padding=(12, 8), borderwidth=0)
        s.map("Skip.TButton", background=[("active", "#2b3f60")])
        s.configure("TProgressbar", background=BRAND, troughcolor=BG3, borderwidth=0)

    def _build_ui(self) -> None:
        root = ttk.Frame(self, padding=18)
        root.pack(fill="both", expand=True)

        head = ttk.Frame(root)
        head.pack(fill="x", pady=(0, 12))
        left = ttk.Frame(head)
        left.pack(side="left", fill="x", expand=True)
        ttk.Label(left, text="AETHER // PRIZERO INTAKE", style="Title.TLabel").pack(anchor="w")
        ttk.Label(left, text="Bootable hardware diagnostics · QR intake · Windows-ready",
                  style="Sub.TLabel").pack(anchor="w", pady=(2, 0))
        self.device_label = ttk.Label(left, text="Scanning hardware...", style="Sub.TLabel")
        self.device_label.pack(anchor="w", pady=(8, 0))
        self.clock = ttk.Label(head, text="", style="Sub.TLabel")
        self.clock.pack(side="right", anchor="ne")

        # Packed before the body so small screens (1366x768) never push it out.
        self.bottom = ttk.Frame(root)
        self.bottom.pack(side="bottom", fill="x", pady=(12, 0))
        tight = self.winfo_screenheight() < 880

        body = ttk.Frame(root)
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=0, minsize=310)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)

        # steps card
        steps_card = ttk.Frame(body, style="Card.TFrame", padding=12)
        steps_card.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        ttk.Label(steps_card, text="INTAKE STEPS", style="CardTitle.TLabel").pack(anchor="w", pady=(0, 2 if tight else 8))
        self.step_widgets: Dict[str, Tuple[ttk.Label, ttk.Label]] = {}
        for key, label, required in STEP_ORDER:
            row = ttk.Frame(steps_card, style="Card.TFrame")
            row.pack(fill="x", pady=0 if tight else 3)
            icon = ttk.Label(row, text="○", style="Step.TLabel", width=2)
            icon.pack(side="left")
            name = ttk.Label(row, text=label, style="Step.TLabel")
            name.pack(side="left", padx=(4, 0))
            status = ttk.Label(row, text="waiting", style="StepMuted.TLabel")
            status.pack(side="right")
            self.step_widgets[key] = (icon, status)
        ttk.Separator(steps_card).pack(fill="x", pady=4 if tight else 10)
        self.progress = ttk.Progressbar(steps_card, maximum=100)
        self.progress.pack(fill="x")
        self.progress_label = ttk.Label(steps_card, text="0%", style="StepMuted.TLabel")
        self.progress_label.pack(anchor="e", pady=(4, 0))
        ttk.Separator(steps_card).pack(fill="x", pady=4 if tight else 10)
        self.start_btn = ttk.Button(steps_card, text="START INTAKE", style="Action.TButton",
                                    command=self.start_workflow)
        self.start_btn.pack(fill="x", pady=3)
        tools = ttk.Frame(steps_card, style="Card.TFrame")
        tools.pack(fill="x", pady=3)
        ttk.Button(tools, text="Scan only", style="Skip.TButton",
                   command=self.scan_only).pack(side="left", fill="x", expand=True, padx=(0, 2))
        ttk.Button(tools, text="Stock count", style="Skip.TButton",
                   command=self.start_count).pack(side="left", fill="x", expand=True, padx=2)
        ttk.Button(tools, text="Report folder", style="Skip.TButton",
                   command=self.show_folder).pack(side="left", fill="x", expand=True, padx=(2, 0))
        # Only shown when this laptop lets us restart into the USB menu; a button
        # that lands in the laptop's own system is worse than none (field test 23/12).
        self.usb_boot: Optional[Tuple[int, str]] = None
        try:
            self.usb_boot = aboot.usb_entry() if is_root() else None
        except Exception:
            bb("usb_boot_error", error=traceback.format_exc(limit=2))
        bb("usb_boot", entry=self.usb_boot)
        self.reboot_btn = ttk.Button(steps_card, text="Restart → USB menu (install Windows)",
                                     style="Skip.TButton", command=self.reboot)
        if self.usb_boot or self.demo:
            self.reboot_btn.pack(fill="x", pady=3)
        # Field test 9/12: a way out without holding the power button.
        exit_row = ttk.Frame(steps_card, style="Card.TFrame")
        exit_row.pack(fill="x", pady=3)
        ttk.Button(exit_row, text="■ Shut down", style="Fail.TButton",
                   command=lambda: self.power("poweroff")).pack(side="left", fill="x", expand=True, padx=(0, 2))
        ttk.Button(exit_row, text="↻ Restart", style="Skip.TButton",
                   command=lambda: self.power("reboot")).pack(side="left", fill="x", expand=True, padx=(2, 0))

        # right card
        right = ttk.Frame(body, style="Card.TFrame", padding=12)
        right.grid(row=0, column=1, sticky="nsew")
        ttk.Label(right, text="LIVE LOG", style="CardTitle.TLabel").pack(anchor="w")
        self.log = tk.Text(right, bg="#0A101C", fg=TEXT, relief="flat", insertbackground=TEXT,
                           font=("DejaVu Sans Mono", 9), wrap="word", state="disabled")
        self.log.pack(fill="both", expand=True, pady=(8, 0))
        self.log.tag_configure("ok", foreground=GREEN)
        self.log.tag_configure("bad", foreground=RED)
        self.log.tag_configure("warn", foreground=YELLOW)
        self.log.tag_configure("accent", foreground=BRAND)

        # bottom summary strip
        self.summary_label = ttk.Label(
            self.bottom, text="Ready. The test runs automatically in a few seconds.",
            style="Sub.TLabel")
        self.summary_label.pack(side="left")
        # Field request 23/12: Close on the summary must not lose the QR, and one
        # test can be repeated without running all of them again.
        self.show_btn = ttk.Button(self.bottom, text="▣ Show report & QR", style="Action.TButton",
                                   command=self._show_summary)
        self.redo_btn = ttk.Button(self.bottom, text="↻ Redo a test", style="Skip.TButton", command=self.redo)

    def _report_buttons(self, show: bool) -> None:
        for b in (self.show_btn, self.redo_btn):
            b.pack(side="right", padx=4) if show else b.pack_forget()

    def toggle_fullscreen(self, _event: Any = None) -> None:
        try:
            self.attributes("-fullscreen", not self.attributes("-fullscreen"))
        except Exception:
            pass

    # ---------------- logging / queue ----------------

    def _log(self, msg: str, tag: str = "") -> None:
        line = f"[{datetime.now().strftime('%H:%M:%S')}] {msg}\n"
        try:
            self.log.configure(state="normal")
            self.log.insert("end", line, tag)
            self.log.see("end")
            self.log.configure(state="disabled")
        except Exception:
            print(line, end="")
        try:
            with open(self.log_path, "a", encoding="utf-8") as fh:
                fh.write(line)
        except Exception:
            pass

    def start_clock_and_resend(self) -> None:
        """Once online: correct the clock, then send reports an earlier laptop could not send."""
        if not is_linux():
            return

        def worker() -> None:
            for _ in range(160):  # ~40 minutes, every 15 s
                time.sleep(15)
                try:
                    if fix_clock():
                        self.msg_q.put(("log", ("The laptop clock was wrong and was corrected. "
                                                "ساعة اللاب كانت غلط واتظبطت.", "warn")))
                    if not CLOCK.get("checked"):
                        continue
                    if CLOCK.get("ahead_days"):
                        self.msg_q.put(("log", ("The laptop date is in the future — set it in the BIOS. "
                                                "تاريخ اللاب سابق — اظبطه من الـ BIOS.", "bad")))
                    n = resend_pending(self.report_dir, self.cfg, skip=str((self.report or {}).get("id") or ""))
                    if n:
                        self.msg_q.put(("log", (f"Sent {n} saved report(s) from before. اتبعت {n} تقرير قديم.", "ok")))
                    return
                except Exception as exc:
                    bb("resend", ok=False, error=str(exc)[-200:])
                    return
        threading.Thread(target=worker, daemon=True).start()

    def start_update_check(self) -> None:
        """Download a newer app in the background; it starts at the next boot."""
        if not self.cfg.get("auto_update", True) or not is_linux():
            return
        try:
            import aether_update as up  # type: ignore
        except Exception as exc:
            bb("update_check", ok=False, error=f"no updater: {exc}")
            return
        iso_v = os.environ.get("AETHER_ISO_VERSION") or up.read_version(Path("/opt/aether"))

        def worker() -> None:
            last = ""
            try:
                if up.refresh_windows_tool(Path(__file__).resolve().parent, self.report_dir):
                    bb("windows_tool", refreshed=True)
            except Exception as exc:
                bb("windows_tool", error=str(exc)[-200:])
            for i in range(80):  # ~40 minutes: Wi-Fi can take a while after boot
                time.sleep(15 if i == 0 else 30)
                fix_clock()
                try:
                    res = up.check_and_download(self.report_dir, APP_VERSION, iso_v,
                                                log=lambda ev, **kw: bb(ev, **kw))
                except (OSError, ValueError) as exc:  # offline, timeout, bad download
                    last = str(exc)[-200:]
                    if isinstance(exc, ValueError):
                        bb("update_check", ok=False, error=last)
                        return
                    continue
                except Exception as exc:
                    bb("update_check", ok=False, error=str(exc)[-200:])
                    return
                bb("update_check", ok=True, running=APP_VERSION, **res)
                if res.get("status") == "ready":
                    self.msg_q.put(("log", (f"Update {res['latest']} downloaded — it starts next time Aether boots. "
                                            f"تحديث {res['latest']} نزل — هيشتغل المرة الجاية.", "ok")))
                return
            bb("update_check", ok=False, error=f"offline: {last}")
        threading.Thread(target=worker, daemon=True).start()

    def start_driver_pack(self) -> None:
        """Keep the Windows network drivers on the USB complete (background, resumes)."""
        if not self.cfg.get("driver_pack", True) or not is_linux():
            return

        def worker() -> None:
            last = ""
            try:
                import aether_drivers as drv  # type: ignore
                root = drv.usb_root(self.report_dir)
                if root is None:
                    return
                if drv.install_files(Path(__file__).resolve().parent, root):
                    bb("driver_pack", files="updated")
                if not drv.missing(root):
                    return
            except Exception as exc:
                bb("driver_pack", ok=False, error=str(exc)[-200:])
                return
            for i in range(80):  # ~40 minutes: Wi-Fi can take a while after boot
                time.sleep(20 if i == 0 else 30)
                fix_clock()
                try:
                    n = drv.download_missing(root, log=lambda ev, **kw: bb(ev, **kw))
                except OSError as exc:  # offline or cut: carry on where it stopped
                    last = str(exc)[-200:]
                    continue
                except Exception as exc:
                    bb("driver_pack", ok=False, error=str(exc)[-200:])
                    return
                bb("driver_pack", ok=True, downloaded=n)
                self.msg_q.put(("log", ("Windows network drivers are ready on the USB. "
                                        "تعريفات الواي فاي للويندوز جاهزة على الفلاشة.", "ok")))
                return
            bb("driver_pack", ok=False, error=f"offline: {last}")
        threading.Thread(target=worker, daemon=True).start()

    def _tick(self) -> None:
        if self.closed:
            return
        try:
            self.clock.configure(text=datetime.now().strftime("%Y-%m-%d  %H:%M:%S"))
            while True:
                kind, payload = self.msg_q.get_nowait()
                if kind == "log":
                    self._log(*payload)
                elif kind == "step":
                    key, status, text = payload
                    self._set_step(key, status, text)
                elif kind == "scan_done":
                    self._after_scan(payload)
                elif kind == "count_done":
                    self.running = False
                    self.start_btn.configure(state="normal")
                    self._show_count(payload)
                elif kind == "scan_only_done":
                    self.running = False
                    self.summary_label.configure(text=f"Scan saved: {payload}")
                    self.start_btn.configure(state="normal")
                elif kind == "scan_error":
                    self.running = False
                    self._log(f"Scan failed: {payload}", "bad")
                    self.summary_label.configure(text="Scan failed. See log.")
                    self.start_btn.configure(state="normal")
        except queue.Empty:
            pass
        except Exception:
            pass
        self.after(200, self._tick)

    def _set_step(self, key: str, status: str, text: str = "") -> None:
        if key not in self.step_widgets:
            return
        icon, st = self.step_widgets[key]
        colors = {"running": (YELLOW, "▶"), "Passed": (GREEN, "✓"),
                  "Failed": (RED, "✕"), "Skipped": (MUTED, "—"),
                  "waiting": (MUTED, "○"), "Error": (RED, "!"), "Done": (GREEN, "✓"),
                  "Not present": (MUTED, "–")}
        color, glyph = colors.get(status, (MUTED, "○"))
        try:
            icon.configure(text=glyph, foreground=color)
            st.configure(text=text or status)
        except Exception:
            pass

    def _set_progress(self) -> None:
        total = len(STEP_ORDER)
        done = sum(1 for k, _, _ in STEP_ORDER if self.results.get(k) in ("Passed", "Failed", "Skipped", "Error", "Not present") or (k == "Exterior" and self.exterior))
        pct = int(done / total * 100) if total else 0
        try:
            self.progress["value"] = pct
            self.progress_label.configure(text=f"{pct}%  ({done}/{total})")
        except Exception:
            pass

    # ---------------- workflow ----------------

    def start_workflow(self) -> None:
        if self.running:
            return
        self.running = True
        self.results = {}
        self.test_notes = {}
        self.exterior = self.exterior_note = ""
        self.resumed: Dict[str, str] = {}
        self.revision = 0
        self._report_buttons(False)
        self.report = None
        self.report_files = {}
        self.start_btn.configure(state="disabled")
        self.summary_label.configure(text="Scanning hardware...")
        self.device_label.configure(text="Scanning hardware...")
        for key, _, _ in STEP_ORDER:
            self._set_step(key, "waiting", "waiting")
        self._set_progress()
        self._log("=" * 62, "accent")
        self._log("Starting intake workflow", "accent")
        threading.Thread(target=self._scan_worker, daemon=True).start()

    def _scan_worker(self) -> None:
        bb("scan_start")
        try:
            specs = hw.collect_all(include_smart=True)
            st = specs.get("storage", {}) or {}
            bb("scan_done", seconds=specs.get("collect_seconds"), brand=specs.get("device", {}).get("brand"),
               model=specs.get("device", {}).get("model"), serial=specs.get("device", {}).get("serial"),
               cpu=specs.get("cpu", {}).get("model"), ram=specs.get("ram", {}).get("summary"),
               disks=len(st.get("disks") or []), storage=st.get("summary"), smart=st.get("health"),
               gpu=specs.get("gpu", {}).get("summary"), screen=specs.get("screen", {}).get("summary"),
               battery=specs.get("battery", {}).get("summary"), secure_boot=specs.get("security", {}).get("secure_boot"),
               oem_key=bool(specs.get("security", {}).get("windows_oem_key")))
            self.msg_q.put(("scan_done", specs))
        except Exception:
            err = traceback.format_exc(limit=4)
            bb("scan_error", error=err)
            self.msg_q.put(("scan_error", err))

    def _after_scan(self, specs: Dict[str, Any]) -> None:
        self.specs = specs
        d = specs.get("device", {})
        c = specs.get("cpu", {})
        r = specs.get("ram", {})
        s = specs.get("storage", {})
        b = specs.get("battery", {})
        title = f"{d.get('brand')} {d.get('model')}  ·  SN {d.get('serial')}"
        self.device_label.configure(text=title)
        self._log(f"Device: {d.get('brand')} {d.get('model')} / SN {d.get('serial')}", "ok")
        self._log(f"CPU: {c.get('model')} ({c.get('generation')}) · {c.get('cores')}C/{c.get('threads')}T")
        self._log(f"RAM: {r.get('summary')} · Storage: {s.get('summary')}")
        self._log(f"Screen: {specs.get('screen', {}).get('summary')}")
        self._log(f"Battery: {b.get('summary')} · AC: {b.get('ac_online')}")
        sec = specs.get("security", {})
        self._log(f"Secure Boot: {sec.get('secure_boot')} · TPM: {sec.get('tpm', {}).get('summary')}")
        if sec.get("windows_oem_key"):
            self._log("Windows OEM key found in firmware (MSDM).", "ok")
        self.summary_label.configure(text="Hardware scanned. Starting interactive tests...")
        self._log("Hardware scan complete. Starting tests.", "ok")
        self.current_step = -1
        self.after(50, self._before_tests)  # outside _tick: these windows wait for an answer

    def _before_tests(self) -> None:
        """BIOS check first, then the offer to continue an unfinished run (field ask 23/12)."""
        try:
            self._bios_check()
            self._offer_resume()
        except Exception:
            bb("before_tests_error", error=traceback.format_exc(limit=3))
        self._next_test()

    def _usb_stop(self) -> bool:
        """The USB stopped answering: stop here.  The whole system runs from it, so
        every later test would fail on a good laptop and no report could be saved
        (field 24/12: 830 G7, 7 false failures and no QR)."""
        if not aprog.usb_lost(self.report_dir):
            return False
        menu = self._bios_keys()[1]
        bb("usb_lost", step=self.current_step)
        self._log("The USB stopped answering. The test is stopped: its results would be wrong.", "bad")
        self.running = False
        self.start_btn.configure(state="normal")
        self.summary_label.configure(text="USB disconnected. Restart the laptop.")
        ans = self._ask("USB DISCONNECTED", (
            "The laptop lost the USB, so the next tests would fail even if the laptop is good.\n\n"
            "1. Put the USB firmly in another port, without a hub.\n"
            f"2. Restart, press {menu} and choose the USB.\n"
            "3. Choose Continue: the tests saved before this stay done.\n\n"
            "If Restart does nothing, hold the power button for 10 seconds."), [
                ("go", "Restart", "Action.TButton"), ("", "Close", "Skip.TButton")])
        if ans == "go" and not self._restart(False):
            self.summary_label.configure(text="Hold the power button for 10 seconds, then start from the USB again.")
        return True

    def _ask(self, title: str, text: str, buttons: List[Tuple[str, str, str]], owner: Any = None) -> str:
        """A question window; returns the key of the pressed button ('' = closed)."""
        win = tk.Toplevel(owner or self)
        win.title(title)
        popup_frame(win)
        win.transient(owner or self)
        win.attributes("-topmost", True)
        answer = {"key": ""}

        def choose(key: str) -> None:
            answer["key"] = key
            win.destroy()

        ttk.Label(win, text=title, style="TestTitle.TLabel").pack(padx=34, pady=(20, 8))
        ttk.Label(win, text=text, style="Sub.TLabel", justify="left",
                  wraplength=min(820, self.winfo_screenwidth() - 160)).pack(padx=34)
        row = ttk.Frame(win)
        row.pack(padx=24, pady=20)
        for key, label, style in buttons:
            ttk.Button(row, text=label, style=style, command=lambda k=key: choose(k)).pack(side="left", padx=6)
        win.bind("<Escape>", lambda e: choose(""))
        win.update_idletasks()
        x = (self.winfo_screenwidth() - win.winfo_reqwidth()) // 2
        y = (self.winfo_screenheight() - win.winfo_reqheight()) // 2
        win.geometry(f"+{max(0, x)}+{max(0, y)}")
        try:
            win.wait_visibility()
            win.lift()
            win.focus_force()
            win.grab_set()
        except Exception:
            pass
        self.wait_window(win)
        return answer["key"]

    def _bios_keys(self) -> Tuple[str, str]:
        """(BIOS key, boot menu key) for this brand."""
        brand = str((self.specs.get("device") or {}).get("brand") or "").lower()
        if "dell" in brand:
            return "F2", "F12"
        if "hp" in brand or "hewlett" in brand:
            return "F10", "F9"
        if "lenovo" in brand:
            return "F1", "F12"
        return "F2 or Del", "F12"

    def _restart(self, bios: bool) -> bool:
        """Restart now, into the BIOS setup when the laptop allows it."""
        try:
            os.sync()
        except Exception:
            pass
        cmd = str(self.cfg.get("reboot_command") or "systemctl reboot").split()
        if bios:
            cmd = ["systemctl", "reboot", "--firmware-setup"]
        try:
            done = subprocess.run(cmd, capture_output=True, text=True, timeout=25)
            err = "" if done.returncode == 0 else (done.stderr or done.stdout or "refused").strip()
        except Exception as e:
            err = str(e)
        bb("restart", bios=bios, error=err)
        if err:
            self._log(f"Restart failed: {err}", "bad")
        return not err

    def _go_bios(self) -> bool:
        if self._can_bios() and self._restart(True):
            return True
        return self._restart(False)

    def _can_bios(self) -> bool:
        try:
            return is_root() and aboot.can_open_bios()
        except Exception:
            return False

    def _bios_check(self) -> None:
        """A disk hidden by the BIOS is said before the first test, not in the report after the last."""
        st = self.specs.get("storage") or {}
        if "disks" not in st or st.get("disks"):
            return
        why = st.get("hidden_reason")
        key, menu = self._bios_keys()
        brand = str((self.specs.get("device") or {}).get("brand") or "").lower()
        if why == "RAID_RST":
            where = ("Storage → SATA/NVMe Operation (or SATA Operation)" if "dell" in brand else
                     "Config → Storage → Controller Mode" if "lenovo" in brand else "the storage / SATA mode")
            text = (f"The BIOS hides the disk: storage mode is RAID On.\n\n"
                    f"In the BIOS change {where} to AHCI, then save.\n"
                    "If Windows is already installed, set it back after the test or it will not start.")
        elif why == "VMD":
            text = ("The BIOS hides the disk: Intel VMD is on.\n\n"
                    "In the BIOS turn the VMD controller off, then save.\n"
                    "If Windows is already installed, set it back after the test or it will not start.")
        elif why == "NVME_NO_DISK":
            text = "The laptop has an NVMe slot in use, but the disk does not answer.\nIt may be loose or dead."
        else:
            text = "No disk was found. If this laptop came without a disk, continue.\nIf it has one, it may be loose, dead or turned off in the BIOS."
        opens = self._can_bios()
        text += (f"\n\nSecure Boot: {(self.specs.get('security') or {}).get('secure_boot') or 'unknown'} (does not affect the test)."
                 + (f"\n\nAfter saving, press {menu} and choose the USB to come back." if opens else
                    f"\n\nPress {key} while it restarts to open the BIOS. After saving, press {menu} and choose the USB."))
        bb("bios_check", reason=why, can_open=opens)
        while True:
            ans = self._ask("NO DISK FOUND", text, [
                ("go", "Restart → open BIOS" if opens else "Restart now", "Action.TButton"),
                ("on", "Continue without the disk", "Skip.TButton")])
            bb("bios_answer", answer=ans)
            if ans != "go":
                return
            if self._go_bios():
                self.summary_label.configure(text="Restarting...")
                self.wait_variable(tk.StringVar(self))  # the laptop is going down: start no test

    def _offer_resume(self) -> None:
        old = aprog.load(self.report_dir, self.specs)
        if not old:
            return
        results = old["results"]
        need = [label for k, label, _ in STEP_ORDER if k not in results and not (k == "Exterior" and old.get("exterior"))]
        names = [label for k, label, _ in STEP_ORDER if k in results]
        if old.get("exterior"):
            names.append(f"Outside condition {old['exterior']}")
        bad = [label for k, label, _ in STEP_ORDER if results.get(k) == "Failed"]
        text = (f"This laptop was tested before ({old.get('saved_at')}).\n\n"
                f"Already done ({len(names)}): {', '.join(names)}\n"
                + (f"Failed: {', '.join(bad)}\n" if bad else "") +
                f"\nLeft: {', '.join(need) if need else 'nothing, the report is made straight away'}")
        ans = ""
        while not ans:
            ans = self._ask("CONTINUE WHERE YOU STOPPED?", text, [
                ("continue", "Continue", "Action.TButton"), ("new", "Start from the beginning", "Skip.TButton")])
        bb("resume", answer=ans, done=",".join(results), saved_at=old.get("saved_at"))
        if ans == "new":
            aprog.clear(self.report_dir, self.specs)
            return
        self.results.update(results)
        self.test_notes.update({k: str(v) for k, v in old["notes"].items()})
        self.exterior = str(old.get("exterior") or "")
        self.exterior_note = str(old.get("exterior_note") or "")
        when = str(old.get("saved_at") or "")
        self.resumed = {k: when for k in results}
        if self.exterior:
            self.resumed["Exterior"] = when
        for k in self.resumed:
            res = results.get(k, "Done")
            self._set_step(k, res, f"{'condition ' + self.exterior if k == 'Exterior' else res.lower()} (before)")
        self._set_progress()
        self._log(f"Continuing: {len(self.resumed)} results kept from {when}", "ok")

    def _save_progress(self) -> None:
        try:
            aprog.save(self.report_dir, self.specs, self.results, self.test_notes, self.exterior, self.exterior_note)
        except Exception:
            bb("progress_error", error=traceback.format_exc(limit=2))

    def stop_here(self, owner: Any) -> None:
        """Leave in the middle of the tests; the finished ones wait on the USB."""
        self._save_progress()
        kept = aprog.load(self.report_dir, self.specs) is not None
        key, menu = self._bios_keys()
        text = ("The finished tests are saved on the USB. Start this laptop from the USB again and choose Continue."
                if kept else "Nothing is saved yet for this laptop, so it will start from the beginning.")
        opens = self._can_bios()
        text += (f"\nTo come back: press {menu} while it starts and choose the USB."
                 + ("" if opens else f"\nTo open the BIOS: press {key} while it starts."))
        ans = self._ask("STOP HERE?", text, [("", "Cancel", "Skip.TButton"),
                                            ("bios", "Restart → open BIOS" if opens else "Restart", "Action.TButton"),
                                            ("off", "■ Shut down", "Fail.TButton")], owner=owner)
        bb("stop_here", answer=ans, kept=kept)
        if ans == "bios":
            self._go_bios()
        elif ans == "off":
            try:
                os.sync()
                subprocess.Popen(["systemctl", "poweroff"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except Exception as e:
                self._log(f"Shut down failed: {e}", "bad")
        else:
            try:
                owner._grab()
            except Exception:
                pass

    def _next_test(self) -> None:
        self.current_step += 1
        while self.current_step < len(STEP_ORDER) and STEP_ORDER[self.current_step][0] in self.resumed:
            self.current_step += 1
        if self.current_step >= len(STEP_ORDER):
            self._finish()
            return
        if self._usb_stop():
            return
        key, label, _required = STEP_ORDER[self.current_step]
        self.summary_label.configure(text=f"Test {self.current_step + 1}/{len(STEP_ORDER)}: {label}")
        while not self._run_test(key):
            if not self.running:
                return
            again = self._pick_test()
            if again:
                self._run_test(again)
                if not self.running:
                    return
        self.after(150, self._next_test)

    def can_redo(self) -> bool:
        """Is there an earlier test to go back to?  Not while already redoing one."""
        return self.running and not getattr(self, "_redoing", False) and bool(self._redo_list())

    def _redo_list(self) -> List[Tuple[str, str, str]]:
        out = []
        for i, (key, label, _r) in enumerate(STEP_ORDER):
            if self.running and i >= self.current_step:
                break
            res = f"Condition {self.exterior}" if key == "Exterior" and self.exterior else self.results.get(key)
            if res and res != "Not present":
                out.append((key, label, res))
        return out

    def _pick_test(self) -> str:
        """Small list of the finished tests; returns the chosen one or ''."""
        win = tk.Toplevel(self)
        win.title("Redo a test")
        popup_frame(win)
        win.transient(self)
        win.attributes("-topmost", True)
        chosen = {"key": ""}

        def choose(key: str) -> None:
            chosen["key"] = key
            win.destroy()

        ttk.Label(win, text="REDO WHICH TEST?", style="TestTitle.TLabel").pack(padx=30, pady=(16, 2))
        ttk.Label(win, text="Only this test runs again. The other results stay as they are.",
                  style="Muted.TLabel").pack(padx=30, pady=(0, 10))
        grid = ttk.Frame(win, padding=(18, 0))
        grid.pack()
        for i, (key, label, res) in enumerate(self._redo_list()):
            tk.Button(grid, text=f"{label}\n{res}", bg=BG3, activebackground="#2b3f60", activeforeground=TEXT,
                      fg=RED if res in ("Failed", "Error") else YELLOW if res == "Skipped" else TEXT,
                      relief="flat", width=22, height=2, font=(FONT, 11, "bold"),
                      command=lambda k=key: choose(k)).grid(row=i // 3, column=i % 3, padx=4, pady=4)
        ttk.Button(win, text="Cancel", style="Skip.TButton", command=win.destroy).pack(pady=14)
        win.update_idletasks()
        x = (self.winfo_screenwidth() - win.winfo_reqwidth()) // 2
        y = (self.winfo_screenheight() - win.winfo_reqheight()) // 2
        win.geometry(f"+{max(0, x)}+{max(0, y)}")
        try:
            win.wait_visibility()
            win.grab_set()
        except Exception:
            pass
        self.wait_window(win)
        return chosen["key"]

    def redo(self) -> None:
        """Repeat one test after the report was made, then build the report again."""
        if self.running or not self.report:
            return
        key = self._pick_test()
        if not key:
            self._show_summary()
            return
        bb("redo", test=key)
        self.running = True
        self.start_btn.configure(state="disabled")
        self._report_buttons(False)
        self._run_test(key)
        if not self.running:  # the USB dropped: the report made before stays as it was
            self._report_buttons(True)
            return
        self.revision += 1
        self._finish()

    def _run_test(self, key: str) -> bool:
        """Run one test and store its result.  False = the technician asked to
        go back to an earlier test instead."""
        label = next(l for k, l, _ in STEP_ORDER if k == key)
        bb("test_start", test=key)
        t0 = time.time()
        self._redoing = bool(self.results.get(key)) or (key == "Exterior" and bool(self.exterior))
        old_note = self.test_notes.pop(key, None)
        self._set_step(key, "running", "running")
        self._log(f"--- {label} ---", "accent")
        self.update_idletasks()

        window = None
        try:
            if key == "LCD":
                window = ScreenTestWindow(self)
            elif key == "Keyboard":
                window = KeyboardTestWindow(self)
            elif key == "Touchpad":
                window = TouchpadTestWindow(self)
            elif key == "Speakers":
                window = AudioTestWindow(self, "speakers")
            elif key == "Microphone":
                window = AudioTestWindow(self, "mic")
            elif key == "Webcam":
                window = WebcamTestWindow(self)
            elif key in ("FaceIR", "Fingerprint", "Touchscreen"):
                inp = (self.specs or {}).get("inputs", {}) or {}
                present = {"FaceIR": bool(((self.specs or {}).get("radios", {}) or {}).get("ir_camera")),
                           "Fingerprint": bool(inp.get("fingerprint")),
                           "Touchscreen": inp.get("touchscreen") == "Yes"}[key]
                if not present:
                    # Optional hardware this laptop doesn't have: no window, no penalty.
                    self.results[key] = "Not present"
                    bb("test_result", test=key, result="Not present", seconds=0)
                    self._set_step(key, "Not present", "not present")
                    self._set_progress()
                    self._log(f"{label}: not present on this laptop", "warn")
                    return True
                window = TouchscreenTestWindow(self) if key == "Touchscreen" else \
                         SensorInfoWindow(self, "fp" if key == "Fingerprint" else "ir")
            elif key == "Wi-Fi":
                window = WifiTestWindow(self)
            elif key == "Bluetooth":
                window = BluetoothTestWindow(self)
            elif key == "USB":
                window = USBTestWindow(self)
            elif key == "Storage":
                window = StorageTestWindow(self)
            elif key == "Battery":
                window = BatteryTestWindow(self)
            elif key == "Exterior":
                window = ExteriorWindow(self)
        except Exception:
            bb("test_open_error", test=key, error=traceback.format_exc(limit=3))
            self._log(f"Could not open {label}: {traceback.format_exc(limit=3)}", "bad")
            if key != "Exterior":
                self.results[key] = "Error"
            self._set_step(key, "Error", "error")
            self._set_progress()
            return True

        self.wait_window(window)
        result = window.result or "Skipped"
        if result != "Redo":
            self.resumed.pop(key, None)
        if result == "Redo":
            if old_note:
                self.test_notes[key] = old_note
            self._set_step(key, "waiting", "waiting")
            return False
        seconds = round(time.time() - t0, 1)
        if key == "Exterior":
            if self.exterior_note:
                self.test_notes[key] = self.exterior_note
            bb("test_result", test=key, result=self.exterior, seconds=seconds)
            self._set_step(key, "Done", f"condition {self.exterior}")
            self._set_progress()
            self._log(f"{label}: {self.exterior} {self.exterior_note}".rstrip(), "ok")
            self._save_progress()
            return True
        if result in ("Failed", "Error") and self._usb_stop():
            self._set_step(key, "waiting", "waiting")
            return False
        self.results[key] = result
        bb("test_result", test=key, result=result, seconds=seconds)
        partial = str(self.test_notes.get(key, "")).startswith("Some parts")
        self._set_step(key, result, "some parts dead" if partial else result.lower())
        self._set_progress()
        tag = "ok" if result == "Passed" else ("bad" if result == "Failed" else "warn")
        note = self.test_notes.get(key)
        self._log(f"{label}: {result}" + (f" — {note}" if note else ""), tag)
        self._save_progress()
        return True

    def _finish(self) -> None:
        self._log("=" * 62, "accent")
        self._log("All tests complete. Building report...", "accent")
        try:
            # A redone test makes a new report (…-R2, -R3): the newest one wins in the
            # system even when the first was already uploaded.
            old = str((self.report or {}).get("id") or "")
            rid = re.sub(r"-R\d+$", "", old) + f"-R{self.revision + 1}" if old and self.revision else None
            self.report = make_report(self.specs, self.results, self.cfg, report_id=rid,
                                      notes=self.cfg.get("notes", ""), exterior=self.exterior)
            if old and rid:
                mark_sent(self.report_dir, old)  # replaced: don't send the old one later
            if self.test_notes:
                self.report["test_notes"] = dict(self.test_notes)
            if self.resumed:
                self.report["resumed"] = dict(self.resumed)
            if any(v in ("Skipped", "Error") for v in self.results.values()):
                self._save_progress()  # something is still missing: offer to continue next time
            else:
                aprog.clear(self.report_dir, self.specs)
            bb("report_built", score=self.report.get("score"), grade=self.report.get("grade"), verdict=self.report.get("verdict"))
            self.report["blackbox"] = list(BLACKBOX["tail"])[-80:]
            snapshot = None
            if aprog.usb_lost(self.report_dir):
                # Last chance: the QR on the screen is enough for the system.
                self.report_dir = Path(tempfile.mkdtemp(prefix="aether_"))
                bb("report_in_memory", folder=str(self.report_dir))
                self._log("The USB stopped answering: the report is only on this screen. Scan the QR now.", "bad")
            # Pick the newest webcam snapshot, if any.
            snaps = sorted(
                list(self.report_dir.glob("webcam_*.jpg")) + list(self.report_dir.glob("webcam_*.png")),
                key=lambda p: p.stat().st_mtime)
            if snaps:
                snapshot = snaps[-1]
            self.report_files = write_reports(self.report, self.report_dir, self.cfg, snapshot)
            self._log(f"JSON: {self.report_files['json']}", "ok")
            self._log(f"HTML: {self.report_files['html']}", "ok")
            self._log(f"QR:   {self.report_files['qr']}", "ok")
            self._log(f"Score: {self.report['score']}/100 · Grade {self.report['grade']} · {self.report['verdict']}", "ok")
            bb("report_written", qr_version=(self.report.get("qr") or {}).get("version"),
               qr_len=len((self.report.get("qr") or {}).get("payload") or ""), report_id=self.report.get("id"))
            self.start_btn.configure(state="normal")
            self.running = False
            self._report_buttons(True)
            self._show_summary()
            self._upload_async()
        except Exception:
            bb("report_failed", error=traceback.format_exc(limit=5))
            self._log(f"Report failed: {traceback.format_exc(limit=5)}", "bad")
            self.summary_label.configure(text="Report generation failed. See log.")
            self.start_btn.configure(state="normal")
            self.running = False

    def _show_summary(self) -> None:
        if not self.report:
            return
        win = tk.Toplevel(self)
        win.title("Intake summary")
        win.configure(bg=BG)
        # Fit the screen (1366x768 / 1280x800 laptops were clipping the QR and the buttons).
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        ww, wh = min(1100, sw - 20), min(760, sh - 40)
        win.geometry(f"{ww}x{wh}+{max(0, (sw - ww) // 2)}+{max(0, (sh - wh) // 2)}")
        bb("summary_shown", window=f"{ww}x{wh}", screen=f"{sw}x{sh}")
        win.transient(self)
        win.attributes("-topmost", True)
        win.grab_set()
        head = ttk.Frame(win, padding=18)
        head.pack(fill="x")
        ttk.Label(head, text="INTAKE COMPLETE", style="Title.TLabel").pack(anchor="w")
        rep = self.report
        color = GREEN if rep["verdict"] == "READY FOR SALE" else (YELLOW if "REPAIR" in rep["verdict"] else RED)
        ttk.Label(head, text=f"{rep['score']}/100  ·  Tests {rep['grade']}  ·  Outside {rep.get('exterior_grade') or '—'}  ·  {rep['verdict']}",
                  style="Sub.TLabel").pack(anchor="w", pady=(4, 0))
        ttk.Label(head, text=f"Report: {self.report_files.get('html', '')}",
                  style="Muted.TLabel").pack(anchor="w", pady=(4, 0))

        body = ttk.Frame(win, padding=18)
        body.pack(fill="both", expand=True)
        right = ttk.Frame(body)
        right.pack(side="right", fill="y", padx=(18, 0))
        left = ttk.Frame(body)
        left.pack(side="left", fill="both", expand=True)
        info = [
            ("Device", f"{rep['device'].get('brand')} {rep['device'].get('model')}"),
            ("Serial", rep['device'].get('serial')),
            ("CPU", rep['specs']['cpu'].get('model')),
            ("RAM", rep['specs']['ram'].get('summary')),
            ("Storage", rep['specs']['storage'].get('summary')),
            *[(e, t) for _a, e, t in gpu_rows(rep['specs'].get('gpu', {}))],
            ("Screen", rep['specs']['screen'].get('summary')),
            ("Battery", rep['specs']['battery'].get('summary')),
            ("Windows key", rep['specs']['security'].get('windows_oem_key') or "—"),
        ]
        for k, v in info:
            row = ttk.Frame(left)
            row.pack(fill="x", pady=2)
            ttk.Label(row, text=k, style="Muted.TLabel", width=17).pack(side="left")
            ttk.Label(row, text=("—" if v in (None, "") else str(v)),
                      style="SpecValue.TLabel").pack(side="left")
        ttk.Label(left, text="Tests", style="CardTitle.TLabel").pack(anchor="w", pady=(12, 4))
        grid = ttk.Frame(left)
        grid.pack(fill="x")
        half = (len(rep["tests"]) + 1) // 2
        for i, (k, v) in enumerate(rep["tests"].items()):  # two columns: notes must stay visible at 768 px
            row = ttk.Frame(grid)
            row.grid(row=i % half, column=i // half, sticky="w", padx=(0, 24), pady=1)
            ttk.Label(row, text=k, width=14).pack(side="left")
            ttk.Label(row, text=v, foreground=GREEN if v == "Passed" else (YELLOW if v == "Skipped" else MUTED if v == "Not present" else RED)).pack(side="left")
        for k, note in (rep.get("test_notes") or {}).items():
            ttk.Label(left, text=f"{k}: {note}", foreground=YELLOW, wraplength=max(300, ww - 560)).pack(anchor="w")
        ttk.Label(left, text="Technician notes", style="Muted.TLabel").pack(anchor="w", pady=(12, 4))
        self.notes_text = tk.Text(left, height=2 if sh < 880 else 4, bg=BG2, fg=TEXT, relief="flat", insertbackground=TEXT)
        self.notes_text.pack(fill="x")
        self.notes_text.insert("1.0", rep.get("notes", ""))
        ttk.Button(left, text="Save notes & regenerate", style="Skip.TButton",
                   command=self._save_notes).pack(anchor="w", pady=6)

        try:
            # Redraw the QR so it fits the window height with whole-pixel modules
            # (a clipped or blurred QR cannot be scanned by the phone).
            qr_payload = (rep.get("qr") or {}).get("payload") or ""
            qr_file = Path(str(self.report_files["qr"]))
            if qr_payload:
                matrix, _v = aqr.make_qr(qr_payload, ecc=str(self.cfg.get("qr_ecc", "M")).upper())
                room = max(200, min(440, wh - 370))
                scale = max(2, room // (len(matrix) + 8))
                qr_file = Path(tempfile.gettempdir()) / "aether_summary_qr.png"
                aqr.save_png(str(qr_file), matrix, scale=scale, border=4)
            img = tk.PhotoImage(file=str(qr_file))
            self.qr_image = img
            tk.Label(right, image=img, bg="white").pack()
        except Exception:
            ttk.Label(right, text="QR saved to file").pack()
        ttk.Label(right, text="Scan with the intake system", style="Muted.TLabel").pack(pady=6)
        ttk.Button(right, text="Upload now", style="Skip.TButton",
                   command=self._upload_now).pack(fill="x", pady=4)
        ttk.Button(right, text="↻ Redo a test", style="Skip.TButton",
                   command=lambda: (win.destroy(), self.redo())).pack(fill="x", pady=4)
        ttk.Button(right, text="New intake", style="Skip.TButton",
                   command=lambda: (win.destroy(), self._reset())).pack(fill="x", pady=4)
        ttk.Button(right, text="Close", style="Skip.TButton",
                   command=win.destroy).pack(fill="x", pady=4)
        ttk.Label(right, text="Closed by mistake? Press «Show report & QR».",
                  style="Muted.TLabel", wraplength=300, justify="center").pack()
        self.summary_label.configure(text=f"Done: {rep['verdict']} · {rep['score']}/100 · {rep['grade']}")
        self.start_btn.configure(state="normal")
        self.running = False

    def _save_notes(self) -> None:
        if not self.report:
            return
        try:
            notes = self.notes_text.get("1.0", "end").strip()
            self.report["notes"] = notes
            self.cfg["notes"] = notes
            snapshot = None
            snaps = sorted(
                list(self.report_dir.glob("webcam_*.jpg")) + list(self.report_dir.glob("webcam_*.png")),
                key=lambda p: p.stat().st_mtime)
            if snaps:
                snapshot = snaps[-1]
            self.report_files = write_reports(self.report, self.report_dir, self.cfg, snapshot)
            self._log("Notes saved and report regenerated.", "ok")
        except Exception:
            self._log(f"Could not save notes: {traceback.format_exc(limit=3)}", "bad")

    def _upload_async(self) -> None:
        if not self.report or not self.cfg.get("upload_enabled"):
            return
        report = self.report

        def worker() -> None:
            res = upload_report(report, self.cfg)
            if res and res.get("ok"):
                mark_sent(self.report_dir, report.get("id"))
                url = res.get("url") or res.get("report_url")
                self.msg_q.put(("log", (f"Uploaded to store system{(' · ' + str(url)) if url else ''}", "ok")))
                # Keep the compact ?d= QR.  The full report URL is logged and
                # stored in Supabase, but the QR must not expose the OEM key
                # and must stay small enough to scan on a phone.
            else:
                err = (res or {}).get("error", "unknown error")
                self.msg_q.put(("log", (f"Upload failed — saved on the USB, it will be sent next time: {err}", "warn")))

        threading.Thread(target=worker, daemon=True).start()

    def _upload_now(self) -> None:
        if not self.report:
            return
        res = upload_report(self.report, self.cfg)
        if res and res.get("ok"):
            mark_sent(self.report_dir, self.report.get("id"))
            self._log("Upload OK.", "ok")
        else:
            self._log(f"Upload failed: {(res or {}).get('error', 'check config')}", "bad")

    # ---------------- stock count ----------------

    def _mode_file(self) -> Path:
        return self.report_dir / "last_mode.txt"

    def choose_mode(self) -> None:
        """Full test or stock count? Nobody presses anything: the one used last starts."""
        if self.running or self.closed:
            return
        try:
            last = self._mode_file().read_text(encoding="utf-8").strip()
        except Exception:
            last = ""
        last = "count" if last == "count" else "test"
        win = tk.Toplevel(self)
        popup_frame(win)
        w, h = min(760, self.winfo_screenwidth() - 20), 250
        win.geometry(f"{w}x{h}+{(self.winfo_screenwidth() - w) // 2}+{max(0, (self.winfo_screenheight() - h) // 2)}")
        win.transient(self)
        win.attributes("-topmost", True)
        try:
            win.grab_set()
        except Exception:
            pass
        ttk.Label(win, text="WHAT DO YOU WANT TO DO?", style="TestTitle.TLabel").pack(pady=(20, 14))
        row = ttk.Frame(win)
        row.pack(fill="x", padx=24)
        note = ttk.Label(win, style="Sub.TLabel")
        left = [10]

        def go(mode: str) -> None:
            if not win.winfo_exists():
                return
            win.destroy()
            bb("mode", mode=mode, left=left[0])
            try:
                self._mode_file().write_text(mode, encoding="utf-8")
            except Exception:
                pass
            (self.start_count if mode == "count" else self.start_workflow)()

        def tick() -> None:
            if not win.winfo_exists():
                return
            if left[0] <= 0:
                go(last)
                return
            note.configure(text=f"{'Stock count' if last == 'count' else 'Full test'} starts in {left[0]} s")
            left[0] -= 1
            win.after(1000, tick)
        for mode, text in (("test", "1   FULL TEST\n(new or returned laptop)"), ("count", "2   STOCK COUNT\n(quick QR, no tests)")):
            tk.Button(row, text=text, command=lambda m=mode: go(m), font=(FONT, 15, "bold"), height=4, relief="flat",
                      bg=BRAND if mode == last else BG2, fg=BG if mode == last else TEXT,
                      activebackground=BRAND, activeforeground=BG).pack(side="left", fill="x", expand=True, padx=6)
        note.pack(pady=(18, 0))
        for key, mode in (("1", "test"), ("2", "count"), ("<KP_1>", "test"), ("<KP_2>", "count"), ("<Return>", last)):
            win.bind(key, lambda e, m=mode: go(m))
        win.focus_force()
        tick()

    def start_count(self) -> None:
        if self.running:
            return
        self.running = True
        self.start_btn.configure(state="disabled")
        self.summary_label.configure(text="Reading the laptop for the stock count...")
        self._log("Stock count: reading the laptop...", "accent")

        def worker() -> None:
            try:
                self.msg_q.put(("count_done", hw.collect_all(include_smart=True)))
            except Exception:
                self.msg_q.put(("scan_error", traceback.format_exc(limit=4)))
        threading.Thread(target=worker, daemon=True).start()

    def _show_count(self, specs: Dict[str, Any]) -> None:
        d, st = specs.get("device", {}) or {}, specs.get("storage", {}) or {}
        serial = str(d.get("serial") or "").strip()
        payload = count_qr_payload(specs, self.cfg)
        self.device_label.configure(text=f"{d.get('brand')} {d.get('model')} · SN {serial}")
        bb("count", serial=serial, model=d.get("model"), ram=(specs.get("ram", {}) or {}).get("summary"),
           storage=st.get("summary"), hidden=st.get("hidden_reason"))
        try:  # own folder: these are not reports and must not be uploaded as reports
            out = self.report_dir / "counts"
            out.mkdir(parents=True, exist_ok=True)
            name = f"count_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{safe_name(serial[-8:] or 'NOSN')}.json"
            (out / name).write_text(json.dumps({"specs": specs, "qr": payload}, indent=2, ensure_ascii=False), encoding="utf-8")
        except Exception:
            self._log("The count could not be saved on the USB. The QR still works.", "warn")
        win = tk.Toplevel(self)
        popup_frame(win)
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        ww, wh = min(1120, sw), min(740, sh)
        win.geometry(f"{ww}x{wh}+{(sw - ww) // 2}+{(sh - wh) // 2}")
        win.transient(self)
        win.attributes("-topmost", True)
        try:
            win.grab_set()
        except Exception:
            pass
        ttk.Label(win, text="STOCK COUNT", style="Title.TLabel").pack(anchor="w", padx=24, pady=(14, 0))
        ttk.Label(win, text="On the phone: scan the sticker first, press the QR button, then scan this code.",
                  style="Sub.TLabel").pack(anchor="w", padx=24)
        foot = ttk.Frame(win, padding=(24, 10))
        foot.pack(side="bottom", fill="x")
        ttk.Button(foot, text="■ Shut down", style="Fail.TButton",
                   command=lambda: self.power("poweroff")).pack(side="left", padx=(0, 8))
        ttk.Button(foot, text="Full test instead", style="Skip.TButton",
                   command=lambda: (win.destroy(), self.start_workflow())).pack(side="left", padx=8)
        ttk.Button(foot, text="Close", style="Skip.TButton", command=win.destroy).pack(side="right")
        body = ttk.Frame(win, padding=(24, 8))
        body.pack(fill="both", expand=True)
        try:
            matrix, _v = aqr.make_qr(payload, ecc="M")
            room = max(220, min(ww // 2 - 40, wh - 210))
            qr_file = Path(tempfile.gettempdir()) / "aether_count_qr.png"
            aqr.save_png(str(qr_file), matrix, scale=max(2, room // (len(matrix) + 8)), border=4)
            self.count_qr_image = tk.PhotoImage(file=str(qr_file))
            tk.Label(body, image=self.count_qr_image, bg="white").pack(side="right", padx=(18, 0))
        except Exception:
            bb("count_qr_error", error=traceback.format_exc(limit=2))
            ttk.Label(body, text="The QR could not be drawn. Run the full test.", foreground=RED).pack(side="right")
        left = ttk.Frame(body)
        left.pack(side="left", fill="both", expand=True)
        wrap = max(240, ww // 2 - 90)
        for k, v in (("Device", f"{d.get('brand')} {d.get('model')}"), ("Serial", serial),
                     ("CPU", (specs.get("cpu", {}) or {}).get("model")), ("RAM", (specs.get("ram", {}) or {}).get("summary")),
                     ("Storage", st.get("summary") or "No disk found")):
            ttk.Label(left, text=k, style="Muted.TLabel").pack(anchor="w", pady=(8, 0))
            ttk.Label(left, text=str(v or "—"), style="SpecValue.TLabel", wraplength=wrap).pack(anchor="w")
        if st.get("hidden_reason"):
            ttk.Label(left, text=str(st.get("hidden_reason")), foreground=YELLOW, wraplength=wrap).pack(anchor="w", pady=(8, 0))
        self.summary_label.configure(text="Stock count: scan the QR with the phone.")

    def scan_only(self) -> None:
        if self.running:
            return
        self.running = True
        self._log("Scan-only requested...", "accent")
        self.summary_label.configure(text="Scanning...")
        self.start_btn.configure(state="disabled")

        def worker() -> None:
            try:
                specs = hw.collect_all(include_smart=True)
                out = self.report_dir / f"scan_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
                out.write_text(json.dumps(specs, indent=2, ensure_ascii=False), encoding="utf-8")
                self.msg_q.put(("log", (f"Scan saved: {out}", "ok")))
                self.msg_q.put(("scan_only_done", out))
            except Exception:
                self.msg_q.put(("scan_error", traceback.format_exc(limit=4)))

        threading.Thread(target=worker, daemon=True).start()

    def _reset(self) -> None:
        """Ready for a new run.  The last report stays reachable until START is pressed."""
        self.running = False
        self.current_step = -1
        self.summary_label.configure(text="Ready. Press START INTAKE.")
        self.start_btn.configure(state="normal")

    def start_demo(self) -> None:
        self.specs = demo_specs()
        self.results = {
            "LCD": "Passed", "Keyboard": "Passed", "Touchpad": "Passed",
            "Speakers": "Passed", "Microphone": "Passed", "Webcam": "Passed", "Wi-Fi": "Passed",
            "Bluetooth": "Passed", "USB": "Passed", "Storage": "Passed", "Battery": "Passed",
        }
        self.device_label.configure(text="DEMO · HP EliteBook 840 G8 · SN DEMO1234")
        self.exterior = "B"
        self.report = make_report(self.specs, self.results, self.cfg, exterior=self.exterior,
                                  notes="Demo report generated without hardware.")
        self.report_files = write_reports(self.report, self.report_dir, self.cfg)
        self._log(f"Demo report: {self.report_files['html']}", "ok")
        self._report_buttons(True)
        self._show_summary()

    def show_folder(self) -> None:
        p = str(self.report_dir)
        self._log(f"Report folder: {p}")
        try:
            self.clipboard_clear()
            self.clipboard_append(p)
        except Exception:
            pass
        if is_linux() and which("xdg-open"):
            try:
                subprocess.Popen(["xdg-open", p], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except Exception:
                pass

    def reboot(self) -> None:
        win = tk.Toplevel(self)
        win.title("Reboot")
        popup_frame(win)
        win.geometry("640x240")
        win.transient(self)
        win.grab_set()
        win.attributes("-topmost", True)
        ttk.Label(win, text="RESTART INTO THE USB MENU?", style="TestTitle.TLabel").pack(pady=(18, 6))
        ttk.Label(win, text="Leave the USB in. No F12 needed: the USB menu opens by itself.\n"
                            "There, press ↓ within 5 seconds and choose «Install Windows».",
                  style="Sub.TLabel", justify="center").pack()
        row = ttk.Frame(win)
        row.pack(pady=18)
        ttk.Button(row, text="Cancel", style="Skip.TButton", command=win.destroy).pack(side="left", padx=6)
        def do() -> None:
            win.destroy()
            ok, err = False, ""
            try:
                ok = bool(self.usb_boot) and aboot.set_boot_next(self.usb_boot[0])
            except Exception as e:
                err = str(e)
            bb("usb_reboot", ok=ok, entry=self.usb_boot, error=err)
            if not ok:
                self.reboot_btn.pack_forget()
                self._log("This laptop did not accept a restart into the USB. Use Restart and press "
                          "F12 (Dell / Lenovo) or F9 (HP).", "bad")
                self.summary_label.configure(text="Use Restart, then F12 (Dell / Lenovo) or F9 (HP).")
                return
            self._log("Restarting into the USB menu...", "warn")
            try:
                os.sync()
            except Exception:
                pass
            cmd = str(self.cfg.get("reboot_command") or "systemctl reboot")
            try:
                subprocess.Popen(cmd.split(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except Exception as e:
                self._log(f"Reboot failed: {e}", "bad")
        ttk.Button(row, text="Reboot now", style="Fail.TButton", command=do).pack(side="left", padx=6)

    def power(self, action: str) -> None:
        """Shut down or restart cleanly: saves the report files to the USB
        (sync) first, so nothing is lost the way it can be with the power key."""
        win = tk.Toplevel(self)
        win.title("Shut down" if action == "poweroff" else "Restart")
        popup_frame(win)
        win.geometry("680x230")
        win.transient(self)
        win.attributes("-topmost", True)
        try:
            win.grab_set()
        except Exception:
            pass
        title = "SHUT DOWN THE LAPTOP?" if action == "poweroff" else "RESTART THE LAPTOP?"
        ttk.Label(win, text=title, style="TestTitle.TLabel").pack(pady=(18, 6))
        unfinished = self.running and not self.report
        ttk.Label(win, text=("The intake is NOT finished. Finished tests are saved: choose Continue next time.\n" if unfinished else
                             "The report is saved on the USB.\n") +
                  ("You can unplug the USB after the screen turns off." if action == "poweroff"
                   else "The laptop starts its own system. For the USB menu press F12 (Dell / Lenovo) or F9 (HP)."),
                  style="Sub.TLabel", justify="center").pack()
        row = ttk.Frame(win)
        row.pack(pady=18)
        ttk.Button(row, text="Cancel", style="Skip.TButton", command=win.destroy).pack(side="left", padx=6)

        def do() -> None:
            win.destroy()
            bb("power", action=action, unfinished=unfinished)
            self._log("Shutting down..." if action == "poweroff" else "Restarting...", "warn")
            try:
                os.sync()
            except Exception:
                pass
            try:
                subprocess.Popen(["systemctl", action], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except Exception as e:
                self._log(f"{action} failed: {e}", "bad")
        ttk.Button(row, text="Shut down now" if action == "poweroff" else "Restart now",
                   style="Fail.TButton", command=do).pack(side="left", padx=6)

    def on_close(self) -> None:
        self.closed = True
        try:
            self.destroy()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# demo data / CLI
# ---------------------------------------------------------------------------

def demo_specs() -> Dict[str, Any]:
    return {
        "collected_at": now_iso(),
        "device": {
            "brand": "HP", "model": "EliteBook 840 G8", "version": "",
            "serial": "DEMO1234", "uuid": "00000000-0000-0000-0000-000000000000",
            "board": "HP 840 G8", "bios": "T70 Ver. 01.12.00 03/10/2024",
            "chassis": "Notebook", "hostname": "aether", "os": "Aether Live",
            "kernel": "6.1.0-aether",
        },
        "cpu": {"model": "Intel(R) Core(TM) i7-1165G7 @ 2.80GHz", "vendor": "GenuineIntel",
                "generation": "11th Gen", "sockets": 1, "cores": 4, "threads": 8,
                "max_mhz": 4700.0},
        "ram": {"total_gb": 16.0, "summary": "16 GB DDR4-3200 (2 modules)",
                "modules": [{"slot": "SODIMM0", "size_gb": 8.0, "type": "DDR4",
                             "speed_mts": 3200, "manufacturer": "Samsung", "part": "M471A1K43DB1-CWE"},
                            {"slot": "SODIMM1", "size_gb": 8.0, "type": "DDR4",
                             "speed_mts": 3200, "manufacturer": "Samsung", "part": "M471A1K43DB1-CWE"}],
                "slots_used": 2, "slots_total": 2},
        "storage": {"total_bytes": 512110190592, "total": "512.1 GB",
                    "summary": "512.1 GB SSD (Samsung MZVLB512HBJQ-000H1)",
                    "health": "Passed", "life_percent": 96,
                    "disks": [{"device": "/dev/nvme0n1", "name": "nvme0n1",
                               "size_bytes": 512110190592, "size": "512.1 GB",
                               "model": "Samsung MZVLB512HBJQ-000H1", "serial": "S4DEMO",
                               "transport": "nvme", "kind": "SSD", "removable": False,
                               "health": "PASSED",
                               "smart": {"available": True, "health": "PASSED",
                                         "power_on_hours": 1420, "power_cycles": 210,
                                         "temperature_c": 36, "percentage_used": 4, "life_percent": 96,
                                         "available_spare": 100, "bytes_written": 8123456789,
                                         "media_errors": 0, "raw": ""}}]},
        "gpu": {"adapters": ["Intel Corporation TigerLake-LP GT2 [Iris Xe Graphics]"],
                "summary": "Intel Corporation TigerLake-LP GT2 [Iris Xe Graphics]"},
        "screen": {"panels": [], "summary": '14.0" 1920x1080 60Hz (BOE 0x095F)'},
        "battery": {"present": True, "ac_online": True,
                    "batteries": [{"name": "BAT0", "health_percent": 91, "design_wh": 53.0,
                                   "full_wh": 48.2, "cycle_count": 120, "charge_percent": 87,
                                   "status": "Charging", "technology": "Li-ion",
                                   "manufacturer": "HP", "model": "Primary", "serial": "DEMO"}],
                    "summary": "91% health, 120 cycles, 48.2/53.0 Wh, Charging",
                    "health_percent": 91, "grade": "A"},
        "security": {"secure_boot": "Enabled",
                     "tpm": {"present": True, "version": "TPM 2.0", "summary": "TPM 2.0"},
                     "windows_oem_key": "XXXXX-XXXXX-XXXXX-XXXXX-XXXXX"},
        "inputs": {"names": ["AT Translated Set 2 keyboard", "SynPS/2 Synaptics TouchPad"],
                   "touchpad": "Detected", "keyboard_backlight": "Yes"},
        "radios": {"wifi": ["wlan0"], "ethernet": ["enp0s31f6"], "bluetooth": ["hci0"],
                   "cameras": ["Integrated Camera: Integrated Camera"]},
        "usb": [{"vendor_id": "8087", "product_id": "0a2b", "product": "Bluetooth", "manufacturer": "Intel"}],
        "audio": {"cards": ["PCH: HDA-Intel - HDA Intel PCH"], "summary": "PCH: HDA-Intel"},
        "title": "HP EliteBook 840 G8 Intel Core i7-1165G7 16 GB DDR4 512 GB SSD",
    }


def run_cli(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    if args.demo:
        specs = demo_specs()
        results = {k: "Passed" for k, _, _ in STEP_ORDER}
        report = make_report(specs, results, cfg, notes="Demo report generated by CLI.")
        out = Path(args.out or (Path.cwd() / "demo_reports"))
        files = write_reports(report, out, cfg)
        print(json.dumps({k: str(v) for k, v in files.items()}, indent=2))
        print(f"score={report['score']} grade={report['grade']} verdict={report['verdict']}")
        return 0
    if args.scan:
        specs = hw.collect_all(include_smart=True)
        print(json.dumps(specs, indent=2, ensure_ascii=False))
        return 0
    return 2


def main() -> int:
    parser = argparse.ArgumentParser(description="Aether Diagnostics / PRIZERO intake")
    parser.add_argument("--scan", action="store_true", help="print hardware JSON and exit")
    parser.add_argument("--demo", action="store_true", help="generate a demo report and exit")
    parser.add_argument("--no-gui", action="store_true", help="do not open the GUI")
    parser.add_argument("--config", help="path to aether_config.json")
    parser.add_argument("--out", help="output directory for --demo")
    parser.add_argument("--version", action="version", version=f"{APP_NAME} {APP_VERSION}")
    args = parser.parse_args()

    if args.scan or args.demo:
        return run_cli(args)

    if not is_linux():
        print("This app is designed for Linux. Use --demo to test the report on Windows.")
        return 2
    if not is_root():
        print("Aether must run as root on the live USB:  sudo python3 aether_diag.py")
        return 2
    sys.excepthook = lambda et, ev, tb: bb("uncaught", error="".join(traceback.format_exception(et, ev, tb))[-1500:])
    threading.excepthook = lambda a: bb("thread_uncaught", error="".join(traceback.format_exception(a.exc_type, a.exc_value, a.exc_traceback))[-1500:])
    try:
        cfg = load_config(args.config)
        app = AetherApp(cfg)
        app.mainloop()
        return 0
    except Exception:
        err = traceback.format_exc()
        bb("fatal", error=err[-1500:])
        try:
            (Path.home() / "aether_fatal_error.txt").write_text(err, encoding="utf-8")
        except Exception:
            pass
        print(err, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
