#!/usr/bin/env python3
"""Local preflight checks that do not need Linux or a live USB."""
from __future__ import annotations

import json
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

import aether_diag as app  # noqa: E402
import aether_qr as qr  # noqa: E402


def check(name: str, fn) -> bool:
    try:
        fn()
        print(f"[OK]   {name}")
        return True
    except Exception as exc:
        print(f"[FAIL] {name}: {exc}")
        return False


def json_files() -> None:
    for p in [ROOT / "app" / "aether_config.json", ROOT / "usb" / "ventoy.json"]:
        json.loads(p.read_text(encoding="utf-8"))


def xml_files() -> None:
    ET.parse(ROOT / "usb" / "autounattend-win11.xml")


def demo_report() -> None:
    out = ROOT / "demo_reports"
    specs = app.demo_specs()
    results = {k: "Passed" for k, _, _ in app.STEP_ORDER}
    cfg = app.load_config()
    cfg["fullscreen"] = False
    rep = app.make_report(specs, results, cfg, notes="preflight")
    files = app.write_reports(rep, out, cfg)
    for key in ("json", "html", "qr"):
        if not files[key].is_file() or files[key].stat().st_size < 100:
            raise RuntimeError(f"{key} missing")
    payload = json.loads(files["json"].read_text(encoding="utf-8"))
    assert payload["schema"] == "aether.intake.v1"
    assert payload["score"] == 100


def qr_roundtrip() -> None:
    text = json.dumps({"v": 1, "sn": "SN123456", "cpu": "i7-1165G7", "ram": "16GB"})
    matrix, version = qr.make_qr(text, ecc="M")
    png = qr.to_png(matrix, scale=6, border=4)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    try:
        import cv2  # type: ignore
        import numpy as np  # type: ignore
        arr = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_GRAYSCALE)
        decoded, _, _ = cv2.QRCodeDetector().detectAndDecode(arr)
        assert decoded == text, "QR decode mismatch"
        print(f"       QR v{version} decoded by OpenCV ({len(text)} bytes)")
    except ImportError:
        print("       OpenCV not installed; PNG format check only")


def php_lint() -> None:
    php = None
    for name in ("php", "php.exe"):
        from shutil import which
        php = which(name)
        if php:
            break
    if not php:
        print("       PHP CLI not installed; skipped syntax lint")
        return
    for p in (ROOT / "server").glob("*.php"):
        r = subprocess.run([php, "-l", str(p)], capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError(r.stdout + r.stderr)


def main() -> int:
    print(f"Project: {ROOT}")
    ok = True
    ok &= check("JSON files", json_files)
    ok &= check("autounattend XML", xml_files)
    ok &= check("demo report + QR", demo_report)
    ok &= check("QR round-trip", qr_roundtrip)
    ok &= check("PHP syntax", php_lint)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
