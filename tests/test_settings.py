import tempfile
import unittest
from pathlib import Path
from unittest import mock

from games.registry import GAMES

try:
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")

    import main

    GTK_AVAILABLE = True
except (ImportError, ValueError):
    GTK_AVAILABLE = False


@unittest.skipUnless(GTK_AVAILABLE, "GTK 4 / libadwaita bindings are not available")
class TestLastSelectedGameSetting(unittest.TestCase):
    """The remembered game is saved by key, so adding a game cannot shift it."""

    def _parse(self, raw_value):
        return main.WheelRPMWindow._parse_last_selected_game(raw_value)

    def test_game_key_is_kept(self) -> None:
        self.assertEqual(self._parse("f1_2023"), "f1_2023")

    def test_legacy_position_is_read_against_the_current_list(self) -> None:
        self.assertEqual(self._parse("10"), GAMES[10].key)

    def test_unknown_value_falls_back_to_the_default(self) -> None:
        for raw_value in ("", "not_a_game", str(len(GAMES)), "-1"):
            with self.subTest(raw_value=raw_value):
                self.assertEqual(self._parse(raw_value), main.DEFAULT_LAST_SELECTED_GAME)


@unittest.skipUnless(GTK_AVAILABLE, "GTK 4 / libadwaita bindings are not available")
class TestLoadSettings(unittest.TestCase):
    """The file is saved back whole, so whatever a load drops is lost for good."""

    def _load(self, content: str):
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        settings_path = Path(temp_dir.name) / "settings.ini"
        settings_path.write_text(content, encoding="utf-8")

        window = mock.Mock()
        window.settings_path = settings_path
        window.auto_detect_enabled = False
        window.max_rpms = {game.key: game.default_max_rpm for game in GAMES if game.needs_max_rpm}
        for helper in (
            "_read_setting",
            "_parse_last_selected_game",
            "_parse_shift_light_thresholds",
            "_serialize_shift_light_thresholds",
        ):
            setattr(window, helper, getattr(main.WheelRPMWindow, helper))
        with mock.patch("builtins.print"):
            main.WheelRPMWindow._load_settings(window)
        return window

    def test_valid_file_is_loaded(self) -> None:
        window = self._load(
            "[general]\nauto_detect = true\nremember_last_game = true\nlast_selected_game = beamng\n"
            "[beamng]\nmax_rpm = 7400\n"
            "[shift_lights]\nthresholds = 10,20,30,40,50\n"
        )

        self.assertTrue(window.auto_detect_enabled)
        self.assertTrue(window.remember_last_selected_game)
        self.assertEqual(window.last_selected_game_key, "beamng")
        self.assertEqual(window.max_rpms["beamng"], 7400)
        self.assertEqual(window.shift_light_thresholds, (10, 20, 30, 40, 50))

    def test_one_unreadable_max_rpm_costs_only_itself(self) -> None:
        window = self._load(
            "[general]\nauto_detect = true\n"
            "[assetto_corsa]\nmax_rpm = 8.5k\n"
            "[beamng]\nmax_rpm = 7400\n"
            "[shift_lights]\nthresholds = 10,20,30,40,50\n"
        )

        self.assertTrue(window.auto_detect_enabled)
        self.assertEqual(window.max_rpms["assetto_corsa"], 9000)
        self.assertEqual(window.max_rpms["beamng"], 7400)
        self.assertEqual(window.shift_light_thresholds, (10, 20, 30, 40, 50))

    def test_one_unreadable_switch_costs_only_itself(self) -> None:
        window = self._load(
            "[general]\nauto_detect = sometimes\nremember_last_game = true\n"
            "[shift_lights]\nthresholds = 10,20,30,40,50\n"
        )

        self.assertFalse(window.auto_detect_enabled)
        self.assertTrue(window.remember_last_selected_game)
        self.assertEqual(window.shift_light_thresholds, (10, 20, 30, 40, 50))

    def test_a_file_that_is_not_ini_at_all_leaves_the_defaults(self) -> None:
        window = self._load("this is not an ini file\n")

        self.assertFalse(window.auto_detect_enabled)
        self.assertEqual(window.max_rpms["assetto_corsa"], 9000)


if __name__ == "__main__":
    unittest.main()
