import os
import signal
import threading
import unittest
from unittest import mock

try:
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import GLib

    import main

    GTK_AVAILABLE = True
except (ImportError, ValueError):
    GTK_AVAILABLE = False


@unittest.skipUnless(GTK_AVAILABLE, "GTK 4 / libadwaita bindings are not available")
class TestReleaseWheel(unittest.TestCase):
    """Runs on application shutdown, after the window may already be gone."""

    def _window(self, wheel):
        window = mock.Mock(wheel=wheel, thread=None)
        window.stop_event = threading.Event()
        return window

    def test_session_is_stopped_and_leds_are_switched_off(self) -> None:
        wheel = mock.Mock()
        window = self._window(wheel)

        main.WheelRPMWindow.release_wheel(window)

        self.assertTrue(window.stop_event.is_set())
        wheel.leds_rpm.assert_called_once_with(0)

    def test_running_thread_is_given_time_to_finish(self) -> None:
        window = self._window(mock.Mock())
        window.thread = mock.Mock()
        window.thread.is_alive.return_value = True

        main.WheelRPMWindow.release_wheel(window)

        window.thread.join.assert_called_once_with(timeout=main.THREAD_JOIN_TIMEOUT_SECONDS)

    def test_an_unplugged_wheel_does_not_break_shutdown(self) -> None:
        wheel = mock.Mock()
        wheel.leds_rpm.side_effect = OSError("unplugged")

        with mock.patch("builtins.print"):
            main.WheelRPMWindow.release_wheel(self._window(wheel))

    def test_no_wheel_is_fine(self) -> None:
        main.WheelRPMWindow.release_wheel(self._window(None))


@unittest.skipUnless(GTK_AVAILABLE, "GTK 4 / libadwaita bindings are not available")
class TestUnixSignal(unittest.TestCase):
    def test_handler_runs_on_the_main_loop(self) -> None:
        loop = GLib.MainLoop()
        received = []

        def handler():
            received.append(True)
            loop.quit()
            return GLib.SOURCE_REMOVE

        main.add_unix_signal(signal.SIGUSR1, handler)
        GLib.timeout_add(50, lambda: os.kill(os.getpid(), signal.SIGUSR1))
        # Never reached when the handler works; keeps a failure from hanging.
        GLib.timeout_add(2000, loop.quit)
        loop.run()

        self.assertEqual(received, [True])


if __name__ == "__main__":
    unittest.main()
