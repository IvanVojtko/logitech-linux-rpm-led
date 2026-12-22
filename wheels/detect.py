from wheels.wheels import G27
from wheels.wheels import G29
from wheels.wheels import G923xbox
from wheels.wheels import G923ps
from wheels.wheels import GPROxbox
from wheels.wheels import GPROps4
from wheels.wheels import RS50
from wheels.base import BaseWheel
from wheels.hid_backend import HidBackendUnavailable, enumerate_devices
from wheels.kernel_leds import KernelLedWheel, find_kernel_led_devices

# Register every VID/PID with its class
DEVICE_MAP: dict[tuple[int, int], type[BaseWheel]] = {}
for cls in (G27, G29, G923xbox, G923ps, GPROxbox, GPROps4, RS50):
    for pid in cls.PRODUCT_IDS:
        DEVICE_MAP[(cls.VENDOR_ID, pid)] = cls


WheelFailure = tuple[str, int, Exception | None]

PERMISSION_HINT = ("Check that no other application is using the wheel and that a udev rule gives "
                   "you access to it, either to its hidraw device or to the kernel driver's LED "
                   "files (see the udev rules in the README).")


def _find_kernel_led_wheel() -> tuple[KernelLedWheel | None, list[WheelFailure]]:
    failures: list[WheelFailure] = []
    for device in find_kernel_led_devices():
        wheel = KernelLedWheel(device)
        cls = DEVICE_MAP.get((device.vendor_id, device.product_id))
        name = cls.__name__ if cls else "Logitech wheel"
        if wheel.connect():
            print(f"✔  {name} detected through the kernel LED driver "
                  f"({hex(device.product_id)})")
            return wheel, []
        failures.append((f"{name} (kernel LED driver)", device.product_id, wheel.last_error))
    return None, failures


def find_wheel_with_failures() -> tuple[BaseWheel | KernelLedWheel | None, list[WheelFailure]]:
    """Return a connected wheel plus the wheels that were seen but unusable.

    The failures matter to the UI: "nothing plugged in" and "plugged in but no
    permission" need different advice, and only the caller can display it.

    Raises HidBackendUnavailable when no HID backend can be loaded, since that
    is a third case needing its own advice.
    """
    # The kernel driver comes first: where its LED files are writable, going
    # through it needs neither hidraw access nor a HID backend, and does not
    # change the lights behind the driver's back.
    wheel, kernel_led_failures = _find_kernel_led_wheel()
    if wheel:
        return wheel, []

    failures: list[WheelFailure] = []
    try:
        devices = enumerate_devices()
    except HidBackendUnavailable as error:
        print(f"✖  Cannot look for a wheel, the HID backend failed to load: {error}")
        raise
    for dev in devices:
        cls = DEVICE_MAP.get((dev['vendor_id'], dev['product_id']))
        if not cls:
            continue
        wheel = cls()
        if wheel.connect(dev['product_id']):
            print(f"✔  {cls.__name__} detected "
                  f"({hex(dev['product_id'])})")
            return wheel, []
        failures.append((cls.__name__, dev['product_id'], wheel.last_error))

    # After the hidraw ones: that route exists for every supported wheel, the
    # kernel's LED files only with some drivers.
    failures.extend(kernel_led_failures)
    for name, product_id, error in failures:
        print(f"✖  {name} ({hex(product_id)}) was found but could not be opened: {error}")
    if failures:
        print("   " + PERMISSION_HINT)
    return None, failures


def find_wheel() -> BaseWheel | KernelLedWheel | None:
    """Return a connected wheel instance or None."""
    wheel, _failures = find_wheel_with_failures()
    return wheel
