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


def ram_mounts() -> None:
    import aether_hw as hw
    so = {"form_factor": "SODIMM", "type": "DDR4", "size_gb": 8.0}
    chip = {"form_factor": "Row Of Chips", "type": "LPDDR4", "size_gb": 8.0}
    for mods, model, want in [
        ([so, so], "20UJS0VY00 ThinkPad T14s Gen 1", "soldered"),
        ([so], "20S0 ThinkPad T14 Gen 1", "mixed"),
        ([so], "Latitude 5411", "removable"),
        ([so, so], "Precision 7560", "removable"),
        ([so, so], "HP ZBook 15 G5", "removable"),
        ([so], "Latitude 9510", "soldered"),
        ([chip, chip], "Some Unknown Laptop", "soldered"),
        ([chip, so], "Some Unknown Laptop", "mixed"),
        ([so], "Some Unknown Laptop", "check"),
        ([], "Latitude 5411", "check"),
    ]:
        got = hw.ram_mount(mods, model)
        assert got == want, f"{model}: {got} != {want}"
    assert hw.ram_pieces([so, so]) == "2x8 GB"
    assert hw.ram_pieces([so, dict(so, size_gb=16.0)]) == "8+16 GB"


def touch_detection() -> None:
    import aether_hw as hw
    dev = 'I: Bus=0018\nN: Name="%s"\nB: PROP=%s\nB: EV=1b\nB: ABS=%s\n'
    screen = dev % ("MELF0410:00 1FD2:8002", "2", "260800000000003")
    pad = dev % ("DELL09A0:00 0488:121F Touchpad", "5", "2e0800000000003")
    pen = dev % ("ELAN2513:00 04F3:2D9E Stylus", "2", "1000d000003")
    assert hw.touch_panels("\n".join([pad, screen, pen])) == ["MELF0410:00 1FD2:8002"]
    assert hw.touch_panels("\n".join([pad, pen])) == []


def vega_names() -> None:
    import aether_hw as hw
    assert hw.vega_name("AMD Ryzen 7 PRO 4750U with Radeon Graphics") == "AMD Radeon Vega 7"
    assert hw.vega_name("AMD Ryzen 3 5400U with Radeon Graphics") == "AMD Radeon Vega 6"
    assert hw.vega_name("AMD Ryzen 5 7520U with Radeon Graphics") == ""
    assert hw.vega_name("Intel(R) Core(TM) i7-10850H CPU @ 2.70GHz") == ""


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
    ok &= check("RAM mount", ram_mounts)
    ok &= check("touch detection", touch_detection)
    ok &= check("Vega names", vega_names)
    ok &= check("QR round-trip", qr_roundtrip)
    ok &= check("PHP syntax", php_lint)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
