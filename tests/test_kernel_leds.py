import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from wheels import kernel_leds
from wheels.base import BaseWheel
from wheels.detect import find_wheel_with_failures
from wheels.hid_backend import HidBackendUnavailable
from wheels.kernel_leds import KernelLedWheel, find_kernel_led_devices
from wheels.wheels import G27

try:
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")

    import main

    GTK_AVAILABLE = True
except (ImportError, ValueError):
    GTK_AVAILABLE = False

LOGITECH = 0x046D
G27_DEVICE = "0003:046D:C29B.0004"


class KernelLedsTestCase(unittest.TestCase):
    """Stands in for /sys/class/leds with a directory of ordinary files."""

    def setUp(self) -> None:
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        self.leds_dir = Path(temp_dir.name)
        patcher = mock.patch.object(kernel_leds, "LEDS_DIR", self.leds_dir)
        patcher.start()
        self.addCleanup(patcher.stop)

        thresholds = BaseWheel.SHIFT_LIGHT_THRESHOLDS
        self.addCleanup(BaseWheel.set_shift_light_thresholds, thresholds)
        BaseWheel.set_shift_light_thresholds(BaseWheel.DEFAULT_SHIFT_LIGHT_THRESHOLDS)

    def _add_led(self, name: str) -> None:
        (self.leds_dir / name).mkdir()
        (self.leds_dir / name / "brightness").write_text("0\n", encoding="ascii")

    def _add_wheel(self, device: str = G27_DEVICE, lights: int = 5) -> None:
        for number in range(1, lights + 1):
            self._add_led(f"{device}::RPM{number}")

    def _lit(self, device: str = G27_DEVICE) -> list[bool]:
        return [
            (self.leds_dir / f"{device}::RPM{number}" / "brightness").read_text(encoding="ascii")[0] == "1"
            for number in range(1, 6)
        ]

    def _connected_wheel(self) -> KernelLedWheel:
        self._add_wheel()
        wheel = KernelLedWheel(find_kernel_led_devices()[0])
        self.assertTrue(wheel.connect())
        return wheel


class TestFindKernelLedDevices(KernelLedsTestCase):
    def test_wheel_is_found_with_its_lights_in_order(self) -> None:
        self._add_wheel()

        (device,) = find_kernel_led_devices()

        self.assertEqual(device.name, G27_DEVICE)
        self.assertEqual((device.vendor_id, device.product_id), (LOGITECH, 0xC29B))
        self.assertEqual(
            [brightness_file.parent.name for brightness_file in device.brightness_files],
            [f"{G27_DEVICE}::RPM{number}" for number in range(1, 6)],
        )

    def test_other_leds_are_ignored(self) -> None:
        for name in ("input3::capslock", "phy0-led", "0003:054C:0CE6.0002::RPM1", f"{G27_DEVICE}::RPM9"):
            self._add_led(name)

        self.assertEqual(find_kernel_led_devices(), [])

    def test_wheel_with_lights_missing_is_left_alone(self) -> None:
        # Seen while the driver is still registering, or already removing them.
        self._add_wheel(lights=3)

        self.assertEqual(find_kernel_led_devices(), [])

    def test_two_wheels_are_kept_apart(self) -> None:
        self._add_wheel("0003:046D:C24F.0007")
        self._add_wheel(G27_DEVICE)

        self.assertEqual(
            [device.product_id for device in find_kernel_led_devices()], [0xC24F, 0xC29B]
        )

    def test_a_system_without_led_devices_has_none(self) -> None:
        with mock.patch.object(kernel_leds, "LEDS_DIR", self.leds_dir / "missing"):
            self.assertEqual(find_kernel_led_devices(), [])


class TestKernelLedWheel(KernelLedsTestCase):
    def test_lights_follow_the_rpm(self) -> None:
        wheel = self._connected_wheel()

        wheel.leds_rpm(80)
        self.assertEqual(self._lit(), [True, True, False, False, False])

        wheel.leds_rpm(100)
        self.assertEqual(self._lit(), [True, True, True, True, True])

        wheel.leds_rpm(0)
        self.assertEqual(self._lit(), [False, False, False, False, False])

    def test_only_the_lights_that_change_are_written(self) -> None:
        # The driver answers every write with a report to the wheel.
        wheel = self._connected_wheel()
        wheel.leds_rpm(80)

        with mock.patch.object(kernel_leds.os, "write", wraps=os.write) as write:
            wheel.leds_rpm(81)
            self.assertEqual(write.call_count, 0)
            wheel.leds_rpm(85)
            self.assertEqual(write.call_count, 1)

        self.assertEqual(self._lit(), [True, True, True, False, False])

    def test_the_first_update_sets_every_light(self) -> None:
        # Whatever the lights showed before the application started is unknown.
        self._add_wheel()
        (self.leds_dir / f"{G27_DEVICE}::RPM5" / "brightness").write_text("1\n", encoding="ascii")
        wheel = KernelLedWheel(find_kernel_led_devices()[0])
        wheel.connect()

        wheel.leds_rpm(0)

        self.assertEqual(self._lit(), [False, False, False, False, False])

    def test_connecting_does_not_touch_the_lights(self) -> None:
        self._add_wheel()
        (self.leds_dir / f"{G27_DEVICE}::RPM1" / "brightness").write_text("1\n", encoding="ascii")

        KernelLedWheel(find_kernel_led_devices()[0]).connect()

        self.assertEqual(self._lit(), [True, False, False, False, False])

    def test_lights_without_write_access_are_not_connected(self) -> None:
        self._add_wheel()
        wheel = KernelLedWheel(find_kernel_led_devices()[0])

        with mock.patch.object(kernel_leds.os, "open", side_effect=PermissionError(13, "Permission denied")):
            self.assertFalse(wheel.connect())

        self.assertIsInstance(wheel.last_error, PermissionError)
        wheel.leds_rpm(100)
        self.assertEqual(self._lit(), [False, False, False, False, False])

    def test_an_unplugged_wheel_raises_and_is_retried(self) -> None:
        wheel = self._connected_wheel()
        brightness_file = self.leds_dir / f"{G27_DEVICE}::RPM1" / "brightness"
        brightness_file.unlink()

        with self.assertRaises(OSError):
            wheel.leds_rpm(100)

        # Not remembered as sent, so the same value goes out once it is back.
        brightness_file.write_text("0\n", encoding="ascii")
        wheel.leds_rpm(100)
        self.assertEqual(self._lit(), [True, True, True, True, True])

    def test_a_closed_wheel_is_left_alone(self) -> None:
        wheel = self._connected_wheel()
        wheel.close()

        wheel.leds_rpm(100)

        self.assertEqual(self._lit(), [False, False, False, False, False])


class TestDetectionPrefersTheKernelDriver(KernelLedsTestCase):
    """With new-lg4ff and Oversteer's udev rules the LED files are writable
    while the hidraw device is not, and that setup has to work as it is."""

    HIDRAW_G27 = [{"vendor_id": LOGITECH, "product_id": 0xC29B}]

    def test_writable_lights_are_used_without_touching_hidraw(self) -> None:
        self._add_wheel()

        with mock.patch("wheels.detect.enumerate_devices") as enumerate_devices, \
                mock.patch("builtins.print"):
            wheel, failures = find_wheel_with_failures()

        self.assertIsInstance(wheel, KernelLedWheel)
        self.assertEqual(failures, [])
        enumerate_devices.assert_not_called()

    def test_writable_lights_need_no_hid_backend(self) -> None:
        self._add_wheel()

        with mock.patch(
            "wheels.detect.enumerate_devices", side_effect=HidBackendUnavailable("no hidapi")
        ), mock.patch("builtins.print"):
            wheel, _failures = find_wheel_with_failures()

        self.assertIsInstance(wheel, KernelLedWheel)

    def test_lights_without_write_access_fall_back_to_hidraw(self) -> None:
        # The stock kernel driver creates the same files, writable by root only.
        self._add_wheel()

        with mock.patch.object(kernel_leds.os, "open", side_effect=PermissionError(13, "Permission denied")), \
                mock.patch("wheels.detect.enumerate_devices", return_value=self.HIDRAW_G27), \
                mock.patch("wheels.base.open_device", return_value=mock.Mock()), \
                mock.patch("builtins.print"):
            wheel, failures = find_wheel_with_failures()

        self.assertIsInstance(wheel, G27)
        self.assertEqual(failures, [])

    def test_both_routes_failing_reports_both_with_hidraw_first(self) -> None:
        self._add_wheel()

        with mock.patch.object(kernel_leds.os, "open", side_effect=PermissionError(13, "Permission denied")), \
                mock.patch("wheels.detect.enumerate_devices", return_value=self.HIDRAW_G27), \
                mock.patch("wheels.base.open_device", side_effect=OSError("open failed")), \
                mock.patch("builtins.print"):
            wheel, failures = find_wheel_with_failures()

        self.assertIsNone(wheel)
        self.assertEqual(
            [(name, product_id) for name, product_id, _error in failures],
            [("G27", 0xC29B), ("G27 (kernel LED driver)", 0xC29B)],
        )

    def test_a_wheel_this_application_does_not_know_still_works(self) -> None:
        # The driver only creates the lights for wheels that have them.
        self._add_wheel("0003:046D:C2FF.0001")

        with mock.patch("wheels.detect.enumerate_devices", return_value=[]), \
                mock.patch("builtins.print"):
            wheel, _failures = find_wheel_with_failures()

        self.assertIsInstance(wheel, KernelLedWheel)


@unittest.skipUnless(GTK_AVAILABLE, "GTK 4 / libadwaita bindings are not available")
class TestWheelStatusNamesTheRoute(KernelLedsTestCase):
    def _status_text(self, wheel) -> str:
        window = mock.Mock(wheel=wheel)
        main.WheelRPMWindow._update_wheel_status(window)
        return window.wheel_status_text.set_text.call_args.args[0]

    def test_kernel_driver_is_named(self) -> None:
        self.assertEqual(self._status_text(self._connected_wheel()), "Detected (kernel driver)")

    def test_hidraw_wheel_reads_as_before(self) -> None:
        self.assertEqual(self._status_text(G27()), "Detected")


if __name__ == "__main__":
    unittest.main()
