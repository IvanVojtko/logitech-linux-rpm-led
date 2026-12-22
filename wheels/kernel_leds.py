"""Rev lights driven through the kernel driver instead of raw HID reports.

hid-lg4ff -- the in-kernel driver as well as new-lg4ff -- registers the five
rev lights as LED class devices, "<hid device>::RPM1" to "::RPM5". Writing to
their brightness files needs no hidraw access, only the permissions that the
SUBSYSTEM=="hid" udev rules shipped with Oversteer already grant. It also
leaves the driver in charge of the wheel, where a raw report would change the
lights behind its back.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

from wheels.base import BaseWheel

LEDS_DIR = Path("/sys/class/leds")
LED_COUNT = 5
# "0003:046D:C29B.0004::RPM1" is bus:vendor:product.instance, then the light.
LED_NAME = re.compile(
    r"^(?P<device>[0-9A-F]{4}:(?P<vendor>[0-9A-F]{4}):(?P<product>[0-9A-F]{4})\.[0-9A-F]+)"
    r"::RPM(?P<number>[1-5])$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class KernelLedDevice:
    name: str
    vendor_id: int
    product_id: int
    # One per light, RPM1 first.
    brightness_files: tuple[Path, ...]


def find_kernel_led_devices() -> list[KernelLedDevice]:
    """List the Logitech wheels whose rev lights the kernel driver exposes."""
    try:
        entries = sorted(os.listdir(LEDS_DIR))
    except OSError:
        return []

    lights: dict[str, dict[int, Path]] = {}
    ids: dict[str, tuple[int, int]] = {}
    for entry in entries:
        match = LED_NAME.match(entry)
        if not match:
            continue
        vendor_id = int(match["vendor"], 16)
        if vendor_id != BaseWheel.VENDOR_ID:
            continue
        device = match["device"]
        ids[device] = (vendor_id, int(match["product"], 16))
        lights.setdefault(device, {})[int(match["number"])] = LEDS_DIR / entry / "brightness"

    devices = []
    for device, by_number in lights.items():
        # A wheel caught halfway through being plugged in or removed.
        if len(by_number) != LED_COUNT:
            continue
        vendor_id, product_id = ids[device]
        devices.append(KernelLedDevice(
            name=device,
            vendor_id=vendor_id,
            product_id=product_id,
            brightness_files=tuple(by_number[number] for number in range(1, LED_COUNT + 1)),
        ))
    return devices


class KernelLedWheel:
    """A wheel reached through the kernel's LED files.

    Offers what the application uses of a BaseWheel: connect(), leds_rpm(),
    close() and last_error.
    """
    # Shown next to "Detected", so a bug report says which path was in use.
    CONNECTION_LABEL = "kernel driver"

    def __init__(self, device: KernelLedDevice) -> None:
        self.device = device
        self.last_error: Exception | None = None
        self._connected = False
        self._last_bits = -1

    def connect(self) -> bool:
        """Check that every light can be written. Nothing is switched yet."""
        self.last_error = None
        for brightness_file in self.device.brightness_files:
            try:
                os.close(os.open(brightness_file, os.O_WRONLY))
            except OSError as error:
                self.last_error = error
                return False
        self._connected = True
        return True

    def close(self) -> None:
        self._connected = False

    def leds_rpm(self, percent: float) -> None:
        bits = BaseWheel._percent_to_bits(percent)
        if bits == self._last_bits or not self._connected:
            return
        # The driver sends a report for every light that changes, so only the
        # ones that differ are written. Nothing is known before the first write.
        changed = bits ^ self._last_bits if self._last_bits >= 0 else (1 << LED_COUNT) - 1
        for index, brightness_file in enumerate(self.device.brightness_files):
            if changed & (1 << index):
                self._write(brightness_file, bool(bits & (1 << index)))
        # Only once every write went through: a failed update is tried again.
        self._last_bits = bits

    @staticmethod
    def _write(brightness_file: Path, lit: bool) -> None:
        # Opened for each write: the files are replaced when the wheel is
        # plugged in again, and the kernel ignores the position in them anyway.
        descriptor = os.open(brightness_file, os.O_WRONLY)
        try:
            os.write(descriptor, b"1" if lit else b"0")
        finally:
            os.close(descriptor)
