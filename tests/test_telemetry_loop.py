import functools
import socket
import threading
import unittest
from unittest import mock

try:
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")

    import main

    GTK_AVAILABLE = True
except (ImportError, ValueError):
    GTK_AVAILABLE = False


class FakeSocket:
    def __init__(self) -> None:
        self.closed = False

    def settimeout(self, _timeout: float) -> None:
        pass

    def close(self) -> None:
        self.closed = True


class ScriptedGame:
    """Plays back its packets, then stays silent until the loop is stopped."""

    def __init__(self, packets: list[int], stop_event: threading.Event, silent_reads: int = 3) -> None:
        self.packets = list(packets)
        self.stop_event = stop_event
        self.silent_reads = silent_reads
        self.sockets: list[FakeSocket] = []

    def connect(self) -> FakeSocket:
        self.sockets.append(FakeSocket())
        return self.sockets[-1]

    def read_data(self, udp_socket: FakeSocket) -> int:
        if self.packets:
            return self.packets.pop(0)
        self.silent_reads -= 1
        if self.silent_reads <= 0:
            self.stop_event.set()
        raise socket.timeout()

    def get_rpm_percent(self, data: int, _prev_value: int) -> int:
        return data


class ResubscribingGame(ScriptedGame):
    RESUBSCRIBE_WHEN_IDLE = True


class FakeWheel:
    def __init__(self, write_error: Exception | None = None) -> None:
        self.percents: list[int] = []
        self._write_error = write_error

    def leds_rpm(self, percent: int) -> None:
        if self._write_error is not None:
            raise self._write_error
        self.percents.append(percent)


@unittest.skipUnless(GTK_AVAILABLE, "GTK 4 / libadwaita bindings are not available")
class TestTelemetryLoopWhenTheStreamStops(unittest.TestCase):
    """Games stop sending while paused or closed, without a goodbye.

    Whatever the wheel showed at that moment must not stay lit, and the port
    has to stay open for the moment the game carries on.
    """

    def _run(self, game: ScriptedGame, wheel: FakeWheel, stop_event: threading.Event, inactivity: float):
        window = mock.Mock()
        # The loop keeps the wheel these helpers hand back, so they have to be
        # the real ones: a Mock would replace the wheel with another Mock.
        window._write_wheel_leds = functools.partial(main.WheelRPMWindow._write_wheel_leds, window)
        window._show_no_telemetry = functools.partial(main.WheelRPMWindow._show_no_telemetry, window)
        with mock.patch.object(main, "RECONNECT_INACTIVITY_SECONDS", inactivity), \
                mock.patch.object(main, "RECONNECT_DELAY_SECONDS", 0.0):
            main.WheelRPMWindow.game_handling_loop(window, game, wheel, False, stop_event)
        return window

    def test_last_packet_reaches_the_wheel_despite_the_write_budget(self) -> None:
        # Both packets arrive within one 50 ms write slot, so the second is
        # skipped when it comes in and nothing follows to push it out.
        stop_event = threading.Event()
        wheel = FakeWheel()

        self._run(ScriptedGame([80, 30], stop_event), wheel, stop_event, inactivity=60.0)

        self.assertEqual(wheel.percents[:2], [80, 30])

    def test_silence_darkens_wheel_and_preview_together(self) -> None:
        stop_event = threading.Event()
        wheel = FakeWheel()
        game = ScriptedGame([80], stop_event, silent_reads=1)
        # (preview, wheel) at the moment the silence is acted on. Looking after
        # the loop would prove nothing: ending a session darkens both anyway.
        shown_when_silent = []

        window = mock.Mock()
        window._write_wheel_leds = functools.partial(main.WheelRPMWindow._write_wheel_leds, window)

        def show_no_telemetry(current_wheel):
            result = main.WheelRPMWindow._show_no_telemetry(window, current_wheel)
            shown_when_silent.append((window.shared_rpm_percent, wheel.percents[-1]))
            return result

        window._show_no_telemetry = show_no_telemetry
        with mock.patch.object(main, "RECONNECT_INACTIVITY_SECONDS", 0.0):
            main.WheelRPMWindow.game_handling_loop(window, game, wheel, False, stop_event)

        self.assertEqual(wheel.percents[0], 80)
        self.assertEqual(shown_when_silent, [(0, 0)])

    def test_a_bound_port_stays_open_through_silence(self) -> None:
        stop_event = threading.Event()
        game = ScriptedGame([80], stop_event, silent_reads=5)

        self._run(game, FakeWheel(), stop_event, inactivity=0.0)

        self.assertEqual(len(game.sockets), 1)

    def test_a_subscription_is_renewed_after_silence(self) -> None:
        stop_event = threading.Event()
        game = ResubscribingGame([80], stop_event, silent_reads=5)

        self._run(game, FakeWheel(), stop_event, inactivity=0.0)

        self.assertGreater(len(game.sockets), 1)
        self.assertTrue(all(udp_socket.closed for udp_socket in game.sockets))

    def test_a_wheel_lost_during_silence_does_not_end_the_session(self) -> None:
        stop_event = threading.Event()
        game = ScriptedGame([], stop_event, silent_reads=3)

        window = self._run(game, FakeWheel(write_error=OSError("unplugged")), stop_event, inactivity=0.0)

        # Reported once, then the wheel is dropped and the loop keeps reading.
        window._handle_wheel_write_failure.assert_called_once()
        self.assertEqual(game.silent_reads, 0)


if __name__ == "__main__":
    unittest.main()
