import tempfile
import unittest
from pathlib import Path
from unittest import mock

from games import assetto_corsa_shared_memory as shared_memory
from games.assetto_corsa_shared_memory import (
    CURR_POS,
    PHYSICS_TELEMETRY,
    STALE_AFTER_SECONDS,
    AssettoCorsaSharedMemory,
)

# The wrapper creates every page with this size, whatever the game uses of it.
PAGE_FILE_SIZE = 2048
MAX_RPM = 8000


def _physics_page(rpm: int, packet_id: int) -> bytes:
    values = [0] * len(PHYSICS_TELEMETRY.unpack(bytes(PHYSICS_TELEMETRY.size)))
    values[0] = packet_id
    values[CURR_POS] = rpm
    return PHYSICS_TELEMETRY.pack(*values).ljust(PAGE_FILE_SIZE, b"\0")


class TestAssettoCorsaSharedMemoryFreshness(unittest.TestCase):
    """The pages are plain files that outlive the game that wrote them.

    Reading them proves nothing about a game running: it may be paused, gone,
    or relaunched into new files. Only a page that keeps changing is live.
    """

    def setUp(self) -> None:
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        self.shm_dir = Path(temp_dir.name)
        patcher = mock.patch.object(shared_memory, "SHM_DIR", str(self.shm_dir))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.game = AssettoCorsaSharedMemory(max_rpm=MAX_RPM)
        self.packet_id = 0
        self.now = 100.0

    def _launch_game(self, rpm: int, directory: Path | None = None) -> None:
        """What the wrapper does on launch: brand new files."""
        directory = directory or self.shm_dir
        directory.mkdir(exist_ok=True)
        for name in ("acpmf_physics", "acpmf_graphics", "acpmf_static"):
            (directory / name).unlink(missing_ok=True)
            (directory / name).write_bytes(bytes(PAGE_FILE_SIZE))
        self._game_writes(rpm, directory)

    def _game_writes(self, rpm: int, directory: Path | None = None) -> None:
        """What the running game does: rewrite the page in place."""
        self.packet_id += 1
        with open((directory or self.shm_dir) / "acpmf_physics", "r+b") as page:
            page.write(_physics_page(rpm, self.packet_id))

    def _close_game(self) -> None:
        for name in ("acpmf_physics", "acpmf_graphics", "acpmf_static"):
            (self.shm_dir / name).unlink()

    def _read_percent(self, seconds_later: float = 0.05) -> int:
        self.now += seconds_later
        return self.game.get_rpm_percent(self.game.read_data(now=self.now), 0)

    def test_a_running_game_is_read(self) -> None:
        self._launch_game(rpm=4000)
        self.game.connect()
        self._read_percent()

        self._game_writes(rpm=6000)

        self.assertEqual(self._read_percent(), 75)

    def test_leftover_files_never_light_the_wheel(self) -> None:
        # A wrapper that was killed leaves its files behind, RPM and all.
        self._launch_game(rpm=7000)
        self.game.connect()

        percents = [self._read_percent(seconds_later=0.5) for _ in range(10)]

        self.assertEqual(percents, [0] * 10)

    def test_a_frozen_page_goes_dark(self) -> None:
        self._launch_game(rpm=4000)
        self.game.connect()
        self._read_percent()
        self._game_writes(rpm=7000)
        self.assertEqual(self._read_percent(), 87)

        self.assertEqual(self._read_percent(seconds_later=STALE_AFTER_SECONDS), 0)

    def test_a_paused_game_carries_on_where_it_left_off(self) -> None:
        self._launch_game(rpm=4000)
        self.game.connect()
        self._read_percent()
        self._read_percent(seconds_later=STALE_AFTER_SECONDS)
        self._read_percent(seconds_later=STALE_AFTER_SECONDS)

        self._game_writes(rpm=6000)

        self.assertEqual(self._read_percent(), 75)

    def test_a_closed_game_sends_the_caller_back_to_waiting(self) -> None:
        self._launch_game(rpm=4000)
        self.game.connect()
        self._read_percent()
        self._close_game()

        with self.assertRaisesRegex(Exception, "Unable to open shared memory"):
            self._read_percent(seconds_later=STALE_AFTER_SECONDS)

        self.assertIsNone(self.game.physics_page)
        self.assertIsNone(self.game.static_page)

    def test_a_relaunched_game_is_picked_up(self) -> None:
        # The files of the new launch are not the ones that were open.
        self._launch_game(rpm=4000)
        self.game.connect()
        self._read_percent()
        self._game_writes(rpm=4100)
        self._read_percent()

        self._close_game()
        with self.assertRaisesRegex(Exception, "Unable to open shared memory"):
            self._read_percent(seconds_later=STALE_AFTER_SECONDS)
        self._launch_game(rpm=2000)
        self.game.connect()
        self._read_percent()
        self._game_writes(rpm=6000)

        self.assertEqual(self._read_percent(), 75)

    def test_files_the_wrapper_has_not_sized_yet_are_not_opened(self) -> None:
        for name in ("acpmf_physics", "acpmf_static"):
            (self.shm_dir / name).write_bytes(b"")

        with self.assertRaisesRegex(Exception, "Unable to open shared memory"):
            self.game.connect()

    def test_a_truncated_page_is_survived(self) -> None:
        # Launching the game again truncates files a killed wrapper left
        # behind. A memory map would take the process down with SIGBUS here.
        self._launch_game(rpm=4000)
        self.game.connect()
        self._read_percent()
        (self.shm_dir / "acpmf_physics").write_bytes(b"")

        with mock.patch("builtins.print"):
            self.assertEqual(self._read_percent(), 0)

    def test_steam_flatpak_subdirectory_is_searched(self) -> None:
        flatpak_dir = self.shm_dir / "flatpak-com.valvesoftware.Steam-ABCDEF"
        self._launch_game(rpm=4000, directory=flatpak_dir)
        self.game.connect()
        self._read_percent()

        self._game_writes(rpm=6000, directory=flatpak_dir)

        self.assertEqual(self._read_percent(), 75)


if __name__ == "__main__":
    unittest.main()
