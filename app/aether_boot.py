"""Restart straight into the USB's own boot menu (Ventoy), without F12.

UEFI keeps a one-time variable, BootNext: the firmware boots that entry once
and then forgets it.  We point it at the USB entry this session was started
from.  Nothing permanent changes on the laptop: BootOrder is never touched and
no boot entry is created.
"""
from __future__ import annotations

import os
import struct
from pathlib import Path
from typing import List, Optional, Tuple

EFIVARS = Path("/sys/firmware/efi/efivars")
GUID = "8be4df61-93ca-11d2-aa0d-00e098032b8c"


def _read(name: str) -> bytes:
    """Variable data without the 4 attribute bytes; empty when missing."""
    try:
        return (EFIVARS / f"{name}-{GUID}").read_bytes()[4:]
    except OSError:
        return b""


def _u16(name: str) -> Optional[int]:
    raw = _read(name)
    return struct.unpack("<H", raw[:2])[0] if len(raw) >= 2 else None


def parse_entry(raw: bytes) -> Tuple[bool, str, List[Tuple[int, int, bytes]]]:
    """EFI_LOAD_OPTION -> (active, description, device path nodes)."""
    if len(raw) < 8:
        return False, "", []
    attrs, path_len = struct.unpack("<IH", raw[:6])
    end = 6
    while end + 1 < len(raw) and raw[end:end + 2] != b"\0\0":
        end += 2
    text = raw[6:end].decode("utf-16-le", "replace")
    path = raw[end + 2:end + 2 + path_len]
    nodes, i = [], 0
    while i + 4 <= len(path):
        kind, sub, size = path[i], path[i + 1], struct.unpack("<H", path[i + 2:i + 4])[0]
        if size < 4 or kind == 0x7F:
            break
        nodes.append((kind, sub, path[i + 4:i + size]))
        i += size
    return bool(attrs & 1), text, nodes


def is_usb(nodes: List[Tuple[int, int, bytes]], text: str = "") -> bool:
    # Messaging device path (3): USB (5), USB class (15), USB WWID (16)
    if any(kind == 3 and sub in (5, 15, 16) for kind, sub, _ in nodes):
        return True
    # NVMe (23) / SATA (18) / network (11, 12, 13) in the path = certainly not the USB
    if any(kind == 3 and sub in (11, 12, 13, 18, 23) for kind, sub, _ in nodes):
        return False
    return "usb" in text.lower()


def usb_entry() -> Optional[Tuple[int, str]]:
    """The entry we booted from when it is a USB one, else the only USB entry."""
    current = _u16("BootCurrent")
    if current is not None:
        _active, text, nodes = parse_entry(_read(f"Boot{current:04X}"))
        if (nodes or text) and is_usb(nodes, text):
            return current, text
    found = []
    order = _read("BootOrder")
    for (num,) in struct.iter_unpack("<H", order[:len(order) // 2 * 2]):
        active, text, nodes = parse_entry(_read(f"Boot{num:04X}"))
        if active and is_usb(nodes, text):
            found.append((num, text))
    return found[0] if len(found) == 1 else None


def set_boot_next(num: int) -> bool:
    """Write BootNext and read it back."""
    path = EFIVARS / f"BootNext-{GUID}"
    data = struct.pack("<IH", 7, num)  # non-volatile + boot + runtime access
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT, 0o644)
    try:
        os.write(fd, data)  # efivarfs needs the whole variable in one write
    finally:
        os.close(fd)
    return _u16("BootNext") == num


def can_open_bios() -> bool:
    """Does this laptop let us restart straight into its BIOS setup?"""
    raw = _read("OsIndicationsSupported")
    return bool(raw) and bool(raw[0] & 1)
