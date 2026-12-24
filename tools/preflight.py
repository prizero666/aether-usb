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


def font_glyphs() -> None:
    """The USB has only DejaVu: emoji and U+23FB show as an empty box."""
    for p in sorted((ROOT / "app").glob("*.py")):
        for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            for c in line:
                if ord(c) > 0xFFFF or 0x2300 <= ord(c) <= 0x23FF:
                    raise RuntimeError(f"{p.name}:{n} uses U+{ord(c):04X}, not in the USB font")


def lost_usb() -> None:
    import builtins
    import errno
    import tempfile
    import aether_progress as prog
    real = builtins.open
    with tempfile.TemporaryDirectory() as d:
        assert not prog.usb_lost(Path(d))
        assert not prog.usb_lost(Path(d) / "missing")
        for code, want in ((errno.EIO, True), (errno.ENOSPC, False)):
            def broken(*a, _c=code, **k):
                raise OSError(_c, "test")
            builtins.open = broken
            try:
                got = prog.usb_lost(Path(d))
            finally:
                builtins.open = real
            assert got is want, code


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


def usb_boot_entry() -> None:
    """The restart button may only pick a USB entry, never the laptop's own disk."""
    import struct
    import tempfile
    import aether_boot as ab

    def node(kind: int, sub: int, data: bytes = b"") -> bytes:
        return struct.pack("<BBH", kind, sub, 4 + len(data)) + data

    def entry(text: str, *nodes: bytes) -> bytes:
        path = b"".join(nodes) + node(0x7F, 0xFF)
        return struct.pack("<IH", 1, len(path)) + text.encode("utf-16-le") + b"\0\0" + path

    usb = entry("UEFI SanDisk", node(2, 1, b"\0" * 8), node(3, 5, b"\0\0"))
    nvme = entry("Windows Boot Manager", node(3, 23, b"\0" * 12), node(4, 1, b"\0" * 38))
    # the text says USB but the path is an internal disk
    trap = entry("USB Recovery", node(3, 18, b"\0" * 6))
    keep = ab.EFIVARS
    try:
        for current, entries, want in [
            (5, {0: nvme, 5: usb}, 5),       # normal: started from the USB
            (9, {0: nvme, 5: usb}, 5),       # firmware dropped the temporary entry: the only USB one
            (0, {0: nvme}, None),            # nothing to restart into -> no button
            (0, {0: trap}, None),
            (9, {4: usb, 5: usb}, None),     # two USB entries: don't guess
        ]:
            d = Path(tempfile.mkdtemp())
            ab.EFIVARS = d
            put = lambda n, raw: (d / f"{n}-{ab.GUID}").write_bytes(b"\7\0\0\0" + raw)
            put("BootCurrent", struct.pack("<H", current))
            put("BootOrder", b"".join(struct.pack("<H", n) for n in entries))
            for n, raw in entries.items():
                put(f"Boot{n:04X}", raw)
            got = ab.usb_entry()
            assert (got[0] if got else None) == want, f"{current}: {got} != {want}"
            if want is not None:
                assert ab.set_boot_next(want)
                assert (d / f"BootNext-{ab.GUID}").read_bytes() == struct.pack("<IH", 7, want)
    finally:
        ab.EFIVARS = keep


def exterior_in_report() -> None:
    cfg = app.load_config()
    rep = app.make_report(app.demo_specs(), {"LCD": "Passed"}, cfg, exterior="C")
    rep["test_notes"] = {"Exterior": "x" * 300}
    assert rep["exterior_grade"] == "C"
    out = ROOT / "demo_reports"
    _f, payload, version = app.make_qr_png(rep, cfg, out / "ext_qr.png")
    assert version <= int(cfg.get("max_qr_version", 24)), version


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
    ok &= check("icons in the USB font", font_glyphs)
    ok &= check("lost USB", lost_usb)
    ok &= check("RAM mount", ram_mounts)
    ok &= check("touch detection", touch_detection)
    ok &= check("Vega names", vega_names)
    ok &= check("restart into the USB", usb_boot_entry)
    ok &= check("outside condition", exterior_in_report)
    ok &= check("QR round-trip", qr_roundtrip)
    ok &= check("PHP syntax", php_lint)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
