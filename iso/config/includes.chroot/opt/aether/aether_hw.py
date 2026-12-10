#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Aether hardware collector - Linux only, stdlib only.

Everything here reads /sys, /proc, or a small set of command line tools
(smartctl, dmidecode, lspci, lsblk, xrandr).  Missing tools never raise;
the field simply becomes "N/A".

The output of collect_all() is a plain dict that is safe to json.dumps().
"""

from __future__ import annotations

import json
import os
import re
import shutil
import struct
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

DMI = Path("/sys/class/dmi/id")
POWER = Path("/sys/class/power_supply")
DRM = Path("/sys/class/drm")


# ---------------------------------------------------------------------------
# tiny helpers
# ---------------------------------------------------------------------------

def has_tool(name: str) -> bool:
    return shutil.which(name) is not None


def read_text(path: Any, default: str = "") -> str:
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace").strip()
    except Exception:
        return default


def read_bytes(path: Any) -> bytes:
    try:
        return Path(path).read_bytes()
    except Exception:
        return b""


def read_int(path: Any) -> Optional[int]:
    try:
        return int(Path(path).read_text().strip())
    except Exception:
        return None


def run(args: Any, timeout: float = 12.0) -> str:
    """Run a command, return stdout (or stderr if stdout empty). Never raises."""
    try:
        p = subprocess.run(
            args,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
            timeout=timeout,
        )
        out = (p.stdout or "").strip()
        if out:
            return out
        return (p.stderr or "").strip()
    except Exception:
        return ""


def run_json(args: Any, timeout: float = 12.0) -> Any:
    out = run(args, timeout=timeout)
    try:
        return json.loads(out)
    except Exception:
        return None


def human_bytes(n: Optional[int]) -> str:
    if not n:
        return "N/A"
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024.0
    return f"{n:.1f} TB"


def human_wh(wh: Optional[float]) -> str:
    return "N/A" if wh is None else f"{wh:.1f} Wh"


def clean(s: Any) -> str:
    if s is None:
        return ""
    s = str(s).strip()
    if s.lower() in ("none", "not specified", "to be filled by o.e.m.", "default string",
                     "unknown", "n/a", "not available", "system serial number"):
        return ""
    return s


def dmi(key: str) -> str:
    value = clean(read_text(DMI / key))
    if value:
        return value
    # fallback to dmidecode for old kernels / odd firmware
    if has_tool("dmidecode"):
        smap = {
            "sys_vendor": "system-manufacturer",
            "product_name": "system-product-name",
            "product_version": "system-version",
            "product_serial": "system-serial-number",
            "product_uuid": "system-uuid",
            "board_name": "baseboard-product-name",
            "board_serial": "baseboard-serial-number",
            "bios_version": "bios-version",
            "bios_date": "bios-release-date",
            "chassis_serial": "chassis-serial-number",
        }
        if key in smap:
            return clean(run(["dmidecode", "-s", smap[key]], timeout=8))
    return ""


# ---------------------------------------------------------------------------
# CPU / RAM
# ---------------------------------------------------------------------------

def intel_generation(model: str) -> str:
    m = re.search(r"\b(?:Core\s+)?(i[3579])[-\s](\d{3,5})([A-Z]{0,3})\b", model or "", re.I)
    if m:
        digits = m.group(2)
        if digits.startswith(("10", "11", "12", "13", "14")):
            gen = digits[:2]
        else:
            gen = digits[0]
        return f"{gen}th Gen"
    if re.search(r"Core\s*Ultra", model or "", re.I):
        return "Core Ultra"
    if re.search(r"\bRyzen\b", model or "", re.I):
        return "AMD Ryzen"
    if re.search(r"\bCeleron\b|\bPentium\b", model or "", re.I):
        return "Entry"
    return "N/A"


def cpu_info() -> Dict[str, Any]:
    model = ""
    vendor = ""
    try:
        txt = Path("/proc/cpuinfo").read_text(errors="replace")
        m = re.search(r"^model name\s*:\s*(.+)$", txt, re.M)
        if m:
            model = m.group(1).strip()
        v = re.search(r"^vendor_id\s*:\s*(.+)$", txt, re.M)
        if v:
            vendor = v.group(1).strip()
    except Exception:
        pass
    if not model and has_tool("lscpu"):
        model = run(["lscpu"]).split("Model name:")[-1].splitlines()[0].strip()

    sockets = cores = threads = 0
    max_mhz = 0.0
    lscpu = run_json(["lscpu", "-J"], timeout=8)
    if isinstance(lscpu, dict):
        for item in lscpu.get("lscpu", []):
            field = (item.get("field") or "").rstrip(":")
            data = (item.get("data") or "").strip()
            if field == "Socket(s)":
                sockets = int(re.sub(r"\D", "", data) or 0)
            elif field == "Core(s) per socket":
                cores = int(re.sub(r"\D", "", data) or 0)
            elif field == "Thread(s) per core":
                threads = int(re.sub(r"\D", "", data) or 0)
            elif field in ("CPU max MHz", "CPU MHz"):
                try:
                    max_mhz = max(max_mhz, float(data))
                except Exception:
                    pass
    if not cores:
        cores = os.cpu_count() or 1
    if not threads:
        threads = 1
    total_threads = max(1, cores * threads)

    return {
        "model": model or "N/A",
        "vendor": vendor or "N/A",
        "generation": intel_generation(model),
        "sockets": sockets or 1,
        "cores": cores,
        "threads": total_threads,
        "max_mhz": round(max_mhz, 0) if max_mhz else None,
    }


def ram_info() -> Dict[str, Any]:
    total_kb = 0
    for line in read_text("/proc/meminfo").splitlines():
        if line.startswith("MemTotal:"):
            try:
                total_kb = int(line.split()[1])
            except Exception:
                pass
            break
    total_gb = round(total_kb / 1024 / 1024, 1) if total_kb else 0.0

    modules: List[Dict[str, Any]] = []
    slots_total = 0
    if has_tool("dmidecode"):
        out = run(["dmidecode", "-t", "17"], timeout=15)
        blocks = re.split(r"\n\s*Memory Device\s*\n", out)
        for b in blocks[1:]:
            size_m = re.search(r"^\s*Size:\s*(.+)$", b, re.M)
            if not size_m:
                continue
            size_txt = size_m.group(1).strip()
            slots_total += 1
            if re.search(r"No Module|Not Installed|0 MB|0 GB", size_txt, re.I):
                continue
            typ = ""
            speed = ""
            maker = ""
            part = ""
            locator = ""
            m = re.search(r"^\s*Type:\s*(.+)$", b, re.M)
            if m:
                typ = m.group(1).strip()
            m = re.search(r"^\s*Speed:\s*([0-9]+)", b, re.M)
            if m:
                speed = m.group(1)
            m = re.search(r"^\s*Manufacturer:\s*(.+)$", b, re.M)
            if m:
                maker = clean(m.group(1))
            m = re.search(r"^\s*Part Number:\s*(.+)$", b, re.M)
            if m:
                part = clean(m.group(1))
            m = re.search(r"^\s*Locator:\s*(.+)$", b, re.M)
            if m:
                locator = m.group(1).strip()
            mb = 0
            mm = re.match(r"([0-9.]+)\s*(MB|GB|TB)", size_txt, re.I)
            if mm:
                val = float(mm.group(1))
                unit = mm.group(2).upper()
                mb = val * (1024 if unit == "GB" else 1024 * 1024 if unit == "TB" else 1)
            modules.append({
                "slot": locator,
                "size_gb": round(mb / 1024, 1),
                "type": typ,
                "speed_mts": int(speed) if speed else None,
                "manufacturer": maker,
                "part": part,
            })

    # Prefer dmidecode total when it matches closely; otherwise /proc.
    dmi_total = sum(m["size_gb"] for m in modules)
    total = dmi_total if dmi_total and abs(dmi_total - total_gb) <= max(1.0, total_gb * 0.1) else total_gb

    types = sorted({m["type"] for m in modules if m["type"] and m["type"] != "Unknown"})
    speeds = sorted({m["speed_mts"] for m in modules if m["speed_mts"]})
    if modules:
        desc = f"{total:g} GB"
        if types:
            desc += " " + "/".join(types)
        if speeds:
            desc += f"-{speeds[-1]}"
        desc += f" ({len(modules)} module{'s' if len(modules) != 1 else ''})"
    else:
        desc = f"{total:g} GB"

    return {
        "total_gb": total,
        "summary": desc,
        "modules": modules,
        "slots_used": len(modules),
        "slots_total": slots_total or len(modules),
    }


# ---------------------------------------------------------------------------
# Storage + SMART
# ---------------------------------------------------------------------------

def _smartctl(dev: str) -> Dict[str, Any]:
    if not has_tool("smartctl"):
        return {"available": False, "health": "N/A", "raw": ""}
    out = ""
    for extra in ([], ["-d", "sat"], ["-d", "nvme"]):
        out = run(["smartctl", "-H", "-i", "-A", *extra, dev], timeout=20)
        if "SMART overall-health" in out or "Percentage Used" in out or "Power On Hours" in out:
            break
    if not out:
        return {"available": False, "health": "N/A", "raw": ""}

    health = "N/A"
    m = re.search(r"SMART overall-health self-assessment test result:\s*(\w+)", out)
    if m:
        health = m.group(1)
    elif re.search(r"SMART Health Status:\s*(\w+)", out):
        health = re.search(r"SMART Health Status:\s*(\w+)", out).group(1)  # type: ignore[union-attr]
    if health == "N/A" and "Percentage Used" in out:
        health = "OK"

    hours = cycles = temp = used_pct = spare = written = media_errors = None
    m = re.search(r"Power On Hours:\s*([\d,]+)", out)
    if m:
        hours = int(m.group(1).replace(",", ""))
    m = re.search(r"Power Cycles:\s*([\d,]+)", out)
    if m:
        cycles = int(m.group(1).replace(",", ""))
    m = re.search(r"Temperature:\s*(\d+)\s*Celsius", out)
    if m:
        temp = int(m.group(1))
    m = re.search(r"Percentage Used:\s*(\d+)%", out)
    if m:
        used_pct = int(m.group(1))
    m = re.search(r"Available Spare:\s*(\d+)%", out)
    if m:
        spare = int(m.group(1))
    m = re.search(r"Data Units Written:\s*([\d,]+)", out)
    if m:
        written = int(m.group(1).replace(",", "")) * 512000
    m = re.search(r"Media and Data Integrity Errors:\s*([\d,]+)", out)
    if m:
        media_errors = int(m.group(1).replace(",", ""))

    # SATA attributes
    m = re.search(r"^\s*9\s+Power_On_Hours\s+0x[0-9A-F]+\s+\d+\s+\d+\s+\d+\s+\w+\s+\w+\s+\w+\s+\w+\s+(\d+)", out, re.M)
    if m and hours is None:
        hours = int(m.group(1))
    m = re.search(r"^\s*12\s+Power_Cycle_Count\s+0x[0-9A-F]+\s+\d+\s+\d+\s+\d+\s+\w+\s+\w+\s+\w+\s+\w+\s+(\d+)", out, re.M)
    if m and cycles is None:
        cycles = int(m.group(1))
    m = re.search(r"^\s*194\s+Temperature_Celsius\s+0x[0-9A-F]+\s+\d+\s+\d+\s+\d+\s+\w+\s+\w+\s+\w+\s+\w+\s+(\d+)", out, re.M)
    if m and temp is None:
        temp = int(m.group(1))
    m = re.search(r"^\s*241\s+Total_LBAs_Written\s+0x[0-9A-F]+\s+\d+\s+\d+\s+\d+\s+\w+\s+\w+\s+\w+\s+\w+\s+(\d+)", out, re.M)
    if m and written is None:
        written = int(m.group(1)) * 512

    return {
        "available": True,
        "health": health,
        "power_on_hours": hours,
        "power_cycles": cycles,
        "temperature_c": temp,
        "percentage_used": used_pct,
        "available_spare": spare,
        "bytes_written": written,
        "media_errors": media_errors,
        "raw": out,
    }


def storage_info() -> Dict[str, Any]:
    data = run_json(["lsblk", "-J", "-b", "-o",
                     "NAME,PATH,TYPE,SIZE,MODEL,SERIAL,ROTA,TRAN,RM,MOUNTPOINT"], timeout=10)
    disks: List[Dict[str, Any]] = []
    if isinstance(data, dict):
        for node in data.get("blockdevices", []) or []:
            if (node.get("type") or "") != "disk":
                continue
            rm = node.get("rm")
            tran = (node.get("tran") or "").lower()
            if rm in (True, 1, "1") or tran == "usb":
                continue
            size = int(node.get("size") or 0)
            if size < 8 * 1024 ** 3:  # ignore tiny eMMC boot devices
                continue
            rota = node.get("rota")
            is_ssd = rota in (False, 0, "0")
            smart = _smartctl(node.get("path") or f"/dev/{node.get('name')}")
            disks.append({
                "device": node.get("path") or f"/dev/{node.get('name')}",
                "name": node.get("name"),
                "size_bytes": size,
                "size": human_bytes(size),
                "model": clean(node.get("model")),
                "serial": clean(node.get("serial")),
                "transport": tran or ("nvme" if "nvme" in (node.get("name") or "") else "sata"),
                "kind": "SSD" if is_ssd else "HDD",
                "removable": False,
                "smart": smart,
                "health": smart.get("health", "N/A"),
            })

    # If lsblk is missing, fall back to /sys/block.  Apply the same filters as
    # above: on 9/12 a Latitude 7410 with no visible NVMe listed the Ventoy USB
    # and its 570 MB partition map as "disks" here.
    if not disks and not isinstance(data, dict):
        for d in sorted(Path("/sys/block").glob("*")):
            name = d.name
            if name.startswith(("loop", "ram", "zram", "sr", "fd", "dm-", "md", "nbd", "mmcblk0boot")):
                continue
            if read_int(d / "removable") == 1:
                continue
            try:
                if "/usb" in str(d.resolve()):
                    continue
            except Exception:
                pass
            size = read_int(d / "size") or 0
            if size * 512 < 8 * 1024 ** 3:
                continue
            model = read_text(d / "device/model")
            serial = read_text(d / "device/serial")
            rota = read_int(d / "queue/rotational")
            disks.append({
                "device": f"/dev/{name}",
                "name": name,
                "size_bytes": size * 512,
                "size": human_bytes(size * 512),
                "model": clean(model),
                "serial": clean(serial),
                "transport": "nvme" if name.startswith("nvme") else "sata",
                "kind": "HDD" if rota == 1 else "SSD",
                "removable": False,
                "smart": {"available": False, "health": "N/A", "raw": ""},
                "health": "N/A",
            })

    total = sum(d["size_bytes"] for d in disks)
    summary_parts = []
    for d in disks:
        label = d["size"]
        if d["kind"]:
            label += f" {d['kind']}"
        if d["model"]:
            label += f" ({d['model']})"
        summary_parts.append(label)

    hidden = "" if disks else _hidden_disk_reason()
    diag = {} if disks else storage_diagnostics()
    return {
        "disks": disks,
        "hidden_reason": hidden,
        "diagnostics": diag,
        # which path produced the list (lsblk failed on the 9/12 7410 and the
        # sysfs fallback ran); the raw lsblk answer helps find out why
        "source": "lsblk" if isinstance(data, dict) else "sysfs",
        "lsblk_error": "" if isinstance(data, dict) else run(["lsblk", "-J", "-b", "-o",
                       "NAME,PATH,TYPE,SIZE,MODEL,SERIAL,ROTA,TRAN,RM,MOUNTPOINT"], timeout=10)[:300] or "no output",
        "total_bytes": total,
        "total": human_bytes(total),
        "summary": " + ".join(summary_parts) if summary_parts else {
            "RAID_RST": "HIDDEN by BIOS RAID On - set SATA/NVMe Operation to AHCI",
            "VMD": "HIDDEN by Intel VMD in BIOS - turn VMD off",
            "NVME_NO_DISK": "NVMe slot found but no disk answers",
        }.get(hidden, "No internal disk found"),
        "health": "Passed" if disks and all(d["health"] in ("PASSED", "OK") for d in disks) else
                  ("Failed" if any(d["health"] == "FAILED" for d in disks) else "Warning"),
    }


def _pci_storage() -> List[Dict[str, str]]:
    """Storage controllers straight from sysfs (no lspci needed)."""
    out = []
    for d in sorted(Path("/sys/bus/pci/devices").glob("*")):
        cls = read_text(d / "class").lower()
        if not cls.startswith("0x01"):
            continue
        drv = ""
        try:
            drv = Path(os.readlink(d / "driver")).name
        except Exception:
            pass
        out.append({"slot": d.name, "class": cls, "vendor": read_text(d / "vendor"),
                    "device": read_text(d / "device"), "driver": drv})
    return out


def _hidden_disk_reason() -> str:
    """Explain an empty disk list.
    RAID_RST: Intel RST "RAID On" (Dell/HP 7th-10th gen) hides the NVMe behind
              the SATA controller (PCI class 0x0104xx, or the kernel says
              "remapped NVMe").
    VMD:      Intel VMD (11th gen+) owns the NVMe and the vmd driver is not bound.
    NVME_NO_DISK: an NVMe controller is on the bus but shows no disk (driver /
              dead drive).
    Field test 9/12: on the 7410 the old lspci/dmesg text match said NONE."""
    ctrls = _pci_storage()
    log = run(["dmesg"], timeout=6)
    if re.search(r"remapped NVMe|RAID to AHCI|Intel RST", log, re.I):
        return "RAID_RST"
    for c in ctrls:
        if c["class"].startswith("0x0104"):
            # 8086:9a0b / 467f / 467d … are VMD controllers, the rest is RST RAID
            if c["vendor"] == "0x8086" and c["device"] in ("0x9a0b", "0x467f", "0x467d", "0xa77f", "0xad0b", "0x7d0b"):
                return "VMD" if c["driver"] != "vmd" else "RAID_RST"
            return "RAID_RST"
    if any(c["class"].startswith("0x0108") for c in ctrls):
        return "NVME_NO_DISK"
    return "NONE"


def storage_diagnostics() -> Dict[str, Any]:
    """Kept in the report so a missing disk can be explained from the USB."""
    log = run(["dmesg"], timeout=6)
    lines = [l for l in log.splitlines() if re.search(r"nvme|ahci|vmd|raid|rst|ata\d", l, re.I)]
    return {
        "pci_storage": _pci_storage(),
        "dmesg": lines[-40:],
        "block": [p.name for p in sorted(Path("/sys/block").glob("*"))],
        "lsblk": run(["lsblk", "-o", "NAME,TYPE,SIZE,TRAN,RM,MODEL"], timeout=8)[:1500],
    }


# ---------------------------------------------------------------------------
# GPU / EDID / screen
# ---------------------------------------------------------------------------

def gpu_info() -> Dict[str, Any]:
    lines: List[str] = []
    if has_tool("lspci"):
        out = run(["lspci", "-nn"], timeout=8)
        for line in out.splitlines():
            if re.search(r"VGA compatible controller|3D controller|Display controller", line, re.I):
                # 00:02.0 VGA compatible controller [0300]: Intel ... [8086:9a49] (rev 01)
                name = line.split(": ", 1)[1] if ": " in line else line
                name = re.sub(r"\s*\[[0-9a-f]{4}:[0-9a-f]{4}\]\s*", " ", name, flags=re.I)
                name = re.sub(r"\s*\(rev [^)]+\)\s*$", "", name).strip()
                if name and name not in lines:
                    lines.append(name)
    if not lines:
        for card in sorted(DRM.glob("card[0-9]")):
            vendor = read_text(card / "device/vendor")
            device = read_text(card / "device/device")
            if vendor or device:
                lines.append(f"{vendor}:{device}")
    return {"adapters": lines, "summary": " + ".join(lines) if lines else "N/A"}


def _edid_parse(raw: bytes) -> Optional[Dict[str, Any]]:
    if len(raw) < 128 or raw[:8] != b"\x00\xff\xff\xff\xff\xff\xff\x00":
        return None
    # manufacturer id: 3 five-bit letters
    mfg = ""
    val = (raw[8] << 8) | raw[9]
    for shift in (10, 5, 0):
        code = (val >> shift) & 0x1F
        if code:
            mfg += chr(ord("A") + code - 1)
    product = raw[10] | (raw[11] << 8)
    serial = struct.unpack("<I", raw[12:16])[0]
    week = raw[16]
    year = 1990 + raw[17]
    w_cm, h_cm = raw[21], raw[22]
    diag_in = None
    if w_cm and h_cm:
        diag_in = round((w_cm ** 2 + h_cm ** 2) ** 0.5 / 2.54, 1)

    # detailed timing descriptor #1 (offset 54)
    d = raw[54:72]
    if len(d) == 18 and d[0] or d[1]:
        pixclk = (d[0] | (d[1] << 8)) * 10000  # Hz
        hact = ((d[4] & 0xF0) << 4) | d[2]
        hblank = ((d[4] & 0x0F) << 8) | d[3]
        vact = ((d[7] & 0xF0) << 4) | d[5]
        vblank = ((d[7] & 0x0F) << 8) | d[6]
        htotal, vtotal = hact + hblank, vact + vblank
        refresh = round(pixclk / (htotal * vtotal), 1) if htotal and vtotal else None
    else:
        hact = vact = 0
        refresh = None

    # monitor name / serial descriptors
    name = ""
    serial_txt = ""
    for off in (54, 72, 90, 108):
        desc = raw[off:off + 18]
        if len(desc) < 18 or desc[0:3] != b"\x00\x00\x00":
            continue
        tag = desc[3]
        body = desc[5:18].split(b"\x0a")[0].decode("ascii", "ignore").strip()
        if tag == 0xFC and body:
            name = body
        elif tag == 0xFF and body:
            serial_txt = body

    return {
        "manufacturer": mfg,
        "product_code": f"0x{product:04X}",
        "serial": str(serial),
        "serial_text": serial_txt,
        "year": year,
        "week": week,
        "size_inch": diag_in,
        "width_cm": w_cm,
        "height_cm": h_cm,
        "width_px": hact or None,
        "height_px": vact or None,
        "refresh_hz": refresh,
        "panel": name,
    }


def screen_info() -> Dict[str, Any]:
    panels: List[Dict[str, Any]] = []
    for edid in sorted(DRM.glob("card*-*/edid")):
        raw = read_bytes(edid)
        p = _edid_parse(raw)
        if p:
            p["connector"] = edid.parent.name
            panels.append(p)
    # Prefer an internal panel (eDP/LVDS), otherwise first.
    panels.sort(key=lambda p: (0 if re.search(r"eDP|LVDS", p.get("connector", ""), re.I) else 1))
    if panels:
        p = panels[0]
        bits = []
        if p.get("size_inch"):
            bits.append(f'{p["size_inch"]}"')
        if p.get("width_px") and p.get("height_px"):
            bits.append(f'{p["width_px"]}x{p["height_px"]}')
        if p.get("refresh_hz"):
            bits.append(f'{p["refresh_hz"]:g}Hz')
        if p.get("panel"):
            bits.append(p["panel"])
        return {"panels": panels, "summary": " ".join(bits) if bits else "N/A"}

    # fallback: xrandr
    out = run(["xrandr", "--query"], timeout=8)
    for line in out.splitlines():
        m = re.search(r"^\S+\s+connected(?:\s+primary)?\s+(\d+)x(\d+)\+", line)
        if m:
            res = f"{m.group(1)}x{m.group(2)}"
            hz = ""
            for l2 in out.splitlines():
                if res in l2 and "*" in l2:
                    hm = re.search(r"([\d.]+)\*", l2)
                    if hm:
                        hz = f" @ {hm.group(1)}Hz"
                    break
            return {"panels": [], "summary": res + hz}
    return {"panels": [], "summary": "N/A"}


# ---------------------------------------------------------------------------
# Battery / power
# ---------------------------------------------------------------------------

def battery_info() -> Dict[str, Any]:
    batteries: List[Dict[str, Any]] = []
    for b in sorted(POWER.glob("BAT*")):
        def val(*names: str) -> Optional[int]:
            for n in names:
                v = read_int(b / n)
                if v is not None:
                    return v
            return None

        energy_full = val("energy_full")
        energy_design = val("energy_full_design")
        charge_full = val("charge_full")
        charge_design = val("charge_full_design")
        voltage = val("voltage_min_design", "voltage_now")
        if energy_full is not None and energy_design:
            full_wh = energy_full / 1e6
            design_wh = energy_design / 1e6
        elif charge_full is not None and charge_design and voltage:
            full_wh = charge_full / 1e6 * voltage / 1e6
            design_wh = charge_design / 1e6 * voltage / 1e6
        else:
            full_wh = design_wh = None
        health = round(full_wh / design_wh * 100) if full_wh and design_wh else None
        cycles = val("cycle_count")
        capacity = val("capacity")
        status = read_text(b / "status")
        technology = read_text(b / "technology")
        manufacturer = clean(read_text(b / "manufacturer"))
        model = clean(read_text(b / "model_name"))
        serial = clean(read_text(b / "serial_number"))

        batteries.append({
            "name": b.name,
            "health_percent": health,
            "design_wh": round(design_wh, 1) if design_wh else None,
            "full_wh": round(full_wh, 1) if full_wh else None,
            "cycle_count": cycles,
            "charge_percent": capacity,
            "status": status,
            "technology": technology,
            "manufacturer": manufacturer,
            "model": model,
            "serial": serial,
        })

    ac_online = None
    for ac in list(POWER.glob("AC*")) + list(POWER.glob("ADP*")):
        online = read_int(ac / "online")
        if online is not None:
            ac_online = bool(online)
            break

    if not batteries:
        return {"present": False, "batteries": [], "ac_online": ac_online,
                "summary": "No battery detected", "health_percent": None,
                "grade": "N/A"}

    b = batteries[0]
    health = b["health_percent"]
    grade = "N/A"
    if health is not None:
        grade = "A" if health >= 90 else "B" if health >= 80 else "C" if health >= 70 else "D" if health >= 60 else "F"
    bits = []
    if health is not None:
        bits.append(f"{health}% health")
    # Many Dell/HP batteries report cycle_count 0 to Linux; 0 cycles on a worn
    # battery is "not reported", not "new" (field test 9/12, 7410 at 44%).
    if b.get("cycle_count"):
        bits.append(f'{b["cycle_count"]} cycles')
    if b.get("design_wh"):
        bits.append(f'{b.get("full_wh") or 0:.1f}/{b["design_wh"]:.1f} Wh')
    if b.get("status"):
        bits.append(b["status"])
    return {
        "present": True,
        "batteries": batteries,
        "ac_online": ac_online,
        "summary": ", ".join(bits) if bits else "Battery detected",
        "health_percent": health,
        "grade": grade,
    }


# ---------------------------------------------------------------------------
# Security / firmware
# ---------------------------------------------------------------------------

def secure_boot_state() -> str:
    if not Path("/sys/firmware/efi").exists():
        return "Legacy BIOS"
    p = Path("/sys/firmware/efi/efivars/SecureBoot-8be4df61-93ca-11d2-aa0d-00e098032b8c")
    raw = read_bytes(p)
    if len(raw) >= 5:
        return "Enabled" if raw[4] == 1 else "Disabled"
    if has_tool("mokutil"):
        out = run(["mokutil", "--sb-state"], timeout=5)
        if "enabled" in out.lower():
            return "Enabled"
        if "disabled" in out.lower():
            return "Disabled"
    return "Unknown"


def tpm_info() -> Dict[str, Any]:
    base = Path("/sys/class/tpm")
    if not base.exists():
        return {"present": False, "version": "N/A", "summary": "No TPM"}
    tpm = base / "tpm0"
    major = read_text(tpm / "tpm_version_major")
    version = f"TPM {major}.0" if major else "TPM"
    if not major and has_tool("tpm2_getcap"):
        out = run(["tpm2_getcap", "properties-fixed"], timeout=5)
        if "TPM2" in out:
            version = "TPM 2.0"
    return {"present": True, "version": version, "summary": version}


def windows_oem_key() -> str:
    raw = read_bytes("/sys/firmware/acpi/tables/MSDM")
    if not raw:
        return ""
    # ACPI MSDM: 56-byte header, then the product key as 29 ASCII characters.
    text = raw[56:].decode("ascii", "ignore") if len(raw) > 56 else ""
    m = re.search(r"[A-Z0-9]{5}(?:-[A-Z0-9]{5}){4}", text) or \
        re.search(r"[A-Z0-9]{5}(?:-[A-Z0-9]{5}){4}", raw.decode("latin-1", "ignore"))
    return m.group(0) if m else ""


def chassis_type() -> str:
    t = read_int(DMI / "chassis_type")
    return {
        3: "Desktop", 4: "Low Profile Desktop", 5: "Pizza Box", 6: "Mini Tower",
        7: "Tower", 8: "Portable", 9: "Laptop", 10: "Notebook", 11: "Hand Held",
        12: "Docking Station", 13: "All-in-One", 14: "Sub Notebook", 15: "Space-saving",
        16: "Lunch Box", 17: "Main Server Chassis", 23: "Rack Mount Chassis",
        30: "Tablet", 31: "Convertible", 32: "Detachable", 35: "Mini PC",
    }.get(t or 0, "N/A")


# ---------------------------------------------------------------------------
# Ports / radios / input
# ---------------------------------------------------------------------------

def input_devices() -> Dict[str, Any]:
    txt = read_text("/proc/bus/input/devices", "")
    names = re.findall(r'^N:\s*Name="([^"]+)"', txt, re.M)
    lower = " | ".join(names).lower()
    touchpad = any(k in lower for k in ("touchpad", "synaptics", "elan", "alps", "precision"))
    keyboard_bl = bool(list(Path("/sys/class/leds").glob("*kbd_backlight*")))
    touch = [n for n in names if re.search(r"touch ?screen|wacom|goodix|atmel|maxtouch|elan(?:2|9)|raydium|g2touch|melfas|eGalax|ELAN Touchscreen", n, re.I)
             and not re.search(r"touchpad|mouse|pen$", n, re.I)]
    return {
        "names": names,
        "touchpad": "Detected" if touchpad else "Not detected",
        "keyboard_backlight": "Yes" if keyboard_bl else "No",
        "touchscreen": "Yes" if touch else "No",
        "touchscreen_name": touch[0] if touch else "",
        "fingerprint": fingerprint_reader(),
    }


FPR_IDS = {"138a", "27c6", "06cb", "08ff", "147e", "1c7a", "10a5", "2808", "298d", "04f3"}


def fingerprint_reader() -> str:
    """Name of a fingerprint reader on USB, or "" when none is found."""
    for d in sorted(Path("/sys/bus/usb/devices").glob("*")):
        vid = read_text(d / "idVendor").lower()
        name = clean(read_text(d / "product"))
        if not vid:
            continue
        if re.search(r"finger|fpr|controlvault|biometric|fp sensor", name, re.I):
            return name or f"USB {vid}"
        # Validity / Goodix / Synaptics FP / AuthenTec / Upek … (06cb and 04f3 are
        # also touchpads, but those sit on I2C, not USB)
        if vid in FPR_IDS and not re.search(r"touch|mouse|keyboard|hub", name, re.I):
            return name or f"fingerprint reader {vid}:{read_text(d / 'idProduct')}"
        # Dell ControlVault (Broadcom 0a5c:58xx) = fingerprint + smartcard; its sysfs
        # product name is just "5880"/"58200", so the 7410 reader was "Not present" (10/12)
        if vid == "0a5c" and read_text(d / "idProduct").lower().startswith("58"):
            return "Dell ControlVault fingerprint reader"
    # last resort: lsusb's own device names
    for line in run(["lsusb"], timeout=6).splitlines():
        if re.search(r"fingerprint|controlvault|fpr|biometric", line, re.I):
            return re.sub(r"^.*ID [0-9a-f:]+\s*", "", line).strip()[:80]
    return ""


def ir_camera() -> str:
    """Windows Hello / face-unlock infrared camera, or ""."""
    for v in sorted(Path("/sys/class/video4linux").glob("video*")):
        name = read_text(v / "name")
        if re.search(r"\bIR\b|infrared|Integrated I$|Hello", name, re.I):
            return name
    return ""


def usb_devices() -> List[Dict[str, str]]:
    devices = []
    for d in sorted(Path("/sys/bus/usb/devices").glob("*")):
        vid = read_text(d / "idVendor")
        pid = read_text(d / "idProduct")
        if not vid or not pid:
            continue
        product = clean(read_text(d / "product"))
        manufacturer = clean(read_text(d / "manufacturer"))
        devices.append({
            "vendor_id": vid,
            "product_id": pid,
            "product": product or "USB device",
            "manufacturer": manufacturer,
        })
    return devices


def radios_info() -> Dict[str, Any]:
    wifi_ifaces = []
    eth_ifaces = []
    for net in sorted(Path("/sys/class/net").glob("*")):
        if net.name == "lo":
            continue
        if (net / "wireless").exists() or (net / "phy80211").exists():
            wifi_ifaces.append(net.name)
        elif (net / "device").exists():
            eth_ifaces.append(net.name)
    bt = [p.name for p in sorted(Path("/sys/class/bluetooth").glob("hci*"))]
    cams = []
    for v in sorted(Path("/sys/class/video4linux").glob("video*")):
        name = read_text(v / "name")
        if name and name not in cams:
            cams.append(name)
    return {
        "wifi": wifi_ifaces,
        "ethernet": eth_ifaces,
        "bluetooth": bt,
        "cameras": cams,
        "ir_camera": ir_camera(),
    }


def audio_info() -> Dict[str, Any]:
    cards = []
    txt = read_text("/proc/asound/cards", "")
    for line in txt.splitlines():
        m = re.match(r"\s*\d+\s*\[([^\]]+)\]:\s*(.+)", line)
        if m:
            cards.append(f"{m.group(1).strip()}: {m.group(2).strip()}")
    return {"cards": cards, "summary": " | ".join(cards) if cards else "N/A"}


# ---------------------------------------------------------------------------
# Full collection
# ---------------------------------------------------------------------------

def collect_all(include_smart: bool = True) -> Dict[str, Any]:
    started = time.time()
    cpu = cpu_info()
    ram = ram_info()
    storage = storage_info() if include_smart else {"disks": [], "summary": "Skipped"}
    gpu = gpu_info()
    screen = screen_info()
    battery = battery_info()
    security = {
        "secure_boot": secure_boot_state(),
        "tpm": tpm_info(),
        "windows_oem_key": windows_oem_key(),
    }
    inputs = input_devices()
    radios = radios_info()
    usb = usb_devices()
    audio = audio_info()

    brand = dmi("sys_vendor") or "N/A"
    model = dmi("product_name") or "N/A"
    version = dmi("product_version")
    if brand.upper().startswith("LENOVO") and version and re.search(r"[A-Za-z]{3,}", version):
        model = version  # "ThinkPad T14 Gen 1" instead of "20S0000GUS"
    serial = dmi("product_serial") or dmi("chassis_serial") or "N/A"
    uuid = dmi("product_uuid") or "N/A"
    board = dmi("board_name") or "N/A"
    bios = " ".join(x for x in (dmi("bios_version"), dmi("bios_date")) if x) or "N/A"

    result = {
        "collected_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "collect_seconds": round(time.time() - started, 2),
        "device": {
            "brand": brand,
            "model": model,
            "version": dmi("product_version") or "",
            "serial": serial,
            "uuid": uuid,
            "board": board,
            "bios": bios,
            "chassis": chassis_type(),
            "hostname": os.uname().nodename if hasattr(os, "uname") else "N/A",
            "os": read_text("/etc/os-release").splitlines()[0].replace("PRETTY_NAME=", "").strip('"') if read_text("/etc/os-release") else "Aether Live",
            "kernel": os.uname().release if hasattr(os, "uname") else "N/A",
        },
        "cpu": cpu,
        "ram": ram,
        "storage": storage,
        "gpu": gpu,
        "screen": screen,
        "battery": battery,
        "security": security,
        "inputs": inputs,
        "radios": radios,
        "usb": usb,
        "audio": audio,
    }
    # A friendly one-line title for the store product draft.
    gen = f" {cpu['generation']}" if cpu["generation"] not in ("N/A", "AMD Ryzen") else ""
    result["title"] = f"{brand} {model} {cpu['model']} {ram['summary']} {storage.get('summary', '')}".strip()
    return result


if __name__ == "__main__":
    import sys
    data = collect_all(include_smart="--fast" not in sys.argv)
    print(json.dumps(data, indent=2, ensure_ascii=False))
