import unittest
from unittest import mock

from games.registry import GAME_INDEX_BY_KEY, GAMES

try:
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")

    import main

    GTK_AVAILABLE = True
except (ImportError, ValueError):
    GTK_AVAILABLE = False

F1_2023 = GAMES[GAME_INDEX_BY_KEY["f1_2023"]] if GTK_AVAILABLE else None


@unittest.skipUnless(GTK_AVAILABLE, "GTK 4 / libadwaita bindings are not available")
class TestAutoDetectYieldsToTheButton(unittest.TestCase):
    """Auto-detect looks again every second.

    Without a memory of what was done by hand it restarts a session the
    moment it is stopped, and stops one the moment it is started.
    """

    def setUp(self) -> None:
        self.detected_key = None
        patcher = mock.patch.object(main, "detect_running_game", side_effect=lambda: self.detected_key)
        patcher.start()
        self.addCleanup(patcher.stop)

        window = mock.Mock()
        window.auto_detect_enabled = True
        window.auto_detect_overridden = False
        window.last_detected_game_key = None
        window.running = False
        window.active_game = None
        window._selected_game.return_value = F1_2023
        window.combo.get_selected.return_value = GAME_INDEX_BY_KEY["f1_2023"]

        def start(game):
            window.running = True
            window.active_game = game
            return True

        def stop():
            window.running = False
            window.active_game = None

        window._start_telemetry.side_effect = start
        window._stop_telemetry.side_effect = stop
        self.window = window

    def _tick(self) -> None:
        self.window.last_auto_detect_check = 0.0
        main.WheelRPMWindow._run_auto_detect_cycle(self.window)

    def _press_button(self) -> None:
        main.WheelRPMWindow.on_button_clicked(self.window, None)

    def test_a_detected_game_is_started(self) -> None:
        self.detected_key = "f1_2023"

        self._tick()

        self.window._start_telemetry.assert_called_once_with(F1_2023)

    def test_a_session_stopped_by_hand_stays_stopped(self) -> None:
        self.detected_key = "f1_2023"
        self._tick()

        self._press_button()
        self._tick()
        self._tick()

        self.assertFalse(self.window.running)
        self.window._start_telemetry.assert_called_once()

    def test_a_session_started_by_hand_keeps_running_without_a_game(self) -> None:
        self._tick()

        self._press_button()
        self._tick()
        self._tick()

        self.assertTrue(self.window.running)
        self.window._stop_telemetry.assert_not_called()

    def test_auto_detect_takes_over_again_when_the_game_closes(self) -> None:
        self.detected_key = "f1_2023"
        self._tick()
        self._press_button()
        self._press_button()
        self.assertTrue(self.window.running)

        self.detected_key = None
        self._tick()

        self.assertFalse(self.window.running)

    def test_auto_detect_takes_over_again_when_a_game_is_launched(self) -> None:
        self.detected_key = "f1_2023"
        self._tick()
        self._press_button()
        self.detected_key = None
        self._tick()

        self.detected_key = "f1_2023"
        self._tick()

        self.assertTrue(self.window.running)
        self.assertEqual(self.window._start_telemetry.call_count, 2)

    def test_toggling_auto_detect_forgets_the_override(self) -> None:
        self.detected_key = "f1_2023"
        self._tick()
        self._press_button()

        main.WheelRPMWindow._on_auto_detect_toggled(self.window, None)
        self._tick()

        self.assertTrue(self.window.running)

    def test_the_button_is_not_an_override_while_auto_detect_is_off(self) -> None:
        self.window.auto_detect_enabled = False

        self._press_button()

        self.assertFalse(self.window.auto_detect_overridden)


if __name__ == "__main__":
    unittest.main()
