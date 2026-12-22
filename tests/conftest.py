import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def no_kernel_leds_from_this_machine(tmp_path, monkeypatch):
    """Keep a wheel plugged into the machine running the tests out of them.

    Wheel detection looks at the kernel's LED devices before anything a test
    mocks, so a real wheel would be found first and change every result.
    """
    from wheels import kernel_leds

    monkeypatch.setattr(kernel_leds, "LEDS_DIR", tmp_path / "no-leds")
