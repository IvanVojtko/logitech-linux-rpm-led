import struct
import mmap
import sys
import os
import time

from games.rev_limiter import flash_at_limiter

CURR_POS = 5
MAX_POS = 12
# ACR_PHYSICS_MAX_POS = 62

PHYSICS_TELEMETRY =     struct.Struct("<ifffiiff 3f3f 4f4f4f4f4f4f4f4f4f ffffff 5f iifffi 2f fffff 3f ff iiiiiiii 4f f 4f4f4f i 12f12f12f f 3f ii i 4f4f4f4f4fii4f4fii4f4ff4fii4f4fii ffff")
# ACR_PHYSICS_TELEMETRY = struct.Struct("<ifffiiff 3f3f 4f4f4f4f4f4f4f4f4f ffffff 5f iifffi 2f fffff 3f ff iiiiiiii 4f f 4f4f4f i 12f12f12f f 3f ii f 4f4f4f4f4fii4f4fii4f4ff4fii4f4fii i ffff")
PHYSICS_SIZE = PHYSICS_TELEMETRY.size
# ACR_PHYSICS_SIZE = ACR_PHYSICS_TELEMETRY.size
STATIC_TELEMETRY = struct.Struct("30s30sii66s66s66s66s66siffif4f4ffffifffifiiiiifiif66sfii66siiii66s66s")
STATIC_SIZE = STATIC_TELEMETRY.size
BLINK_THRESHOLD_PERCENT = 98
SHM_DIR = "/dev/shm"
# A running game rewrites the physics page many times a second, so one that
# has not changed for this long is a paused game, a closed one, or files a
# killed wrapper left behind.
STALE_AFTER_SECONDS = 2.0

class AssettoCorsaSharedMemory:
    def __init__(self, max_rpm = 0):
        self.max_rpm = max_rpm
        self.physics_page = None
        self.static_page = None
        # Deliberately kept across connect(): reopening the same frozen files
        # must not make them look alive again.
        self._last_physics_data = None
        self._last_change = 0.0
        self._stale = False

    def connect(self):
        if sys.platform == "win32":
            self.physics_page = mmap.mmap(-1, PHYSICS_SIZE, tagname="Local\\acpmf_physics", access=mmap.ACCESS_WRITE)
            self.static_page = mmap.mmap(-1, STATIC_SIZE, "Local\\acpmf_static", access=mmap.ACCESS_READ)
        else:
            self.physics_page = AssettoCorsaSharedMemory._load_linux_shm("acpmf_physics", PHYSICS_SIZE)
            self.static_page = AssettoCorsaSharedMemory._load_linux_shm("acpmf_static", STATIC_SIZE)
        if self.physics_page is None or self.static_page is None:
            self.disconnect()
            raise Exception('Unable to open shared memory. It may not be initialized yet.')

    @staticmethod
    def _load_linux_shm(shared_mem: str, size: int):
        """Open one telemetry page, or return None while it is not there yet.

        The page is read through an unbuffered file instead of a memory map:
        the wrapper truncates these files when the game is launched again, and
        touching a mapped page past the end of its file kills the whole
        process with SIGBUS. A file read just comes back short.
        """
        if not os.path.isdir(SHM_DIR):
            return None
        candidates = [os.path.join(SHM_DIR, shared_mem)]
        try:
            # Steam Flatpak variant adds shared memory to a "flatpak-com.valvesoftware.Steam-AAAAAA" directory,
            # so we search inside sub-directories
            candidates += [os.path.join(SHM_DIR, directory, shared_mem) for directory in sorted(os.listdir(SHM_DIR))]
        except OSError:
            pass
        for path in candidates:
            try:
                page = open(path, 'rb', buffering=0)
            except OSError:
                continue
            try:
                # Created by the wrapper but not given its size yet.
                usable = os.fstat(page.fileno()).st_size >= size
            except OSError:
                usable = False
            if usable:
                return page
            page.close()
        return None

    def disconnect(self):
        if self.physics_page:
            self.physics_page.close()
        if self.static_page:
            self.static_page.close()

        self.physics_page = None
        self.static_page = None

    @staticmethod
    def _read_page(page, size: int):
        page.seek(0)
        return page.read(size)

    def _needs_reopen(self, physics_data, now) -> bool:
        if physics_data != self._last_physics_data:
            # The first sample proves nothing, leftover files look the same.
            # Only a page seen changing between two reads is a running game.
            self._stale = self._last_physics_data is None
            self._last_physics_data = physics_data
            self._last_change = now
            return False
        if now - self._last_change < STALE_AFTER_SECONDS:
            return False
        self._stale = True
        self._last_change = now
        return True

    def read_data(self, now=None):
        now = time.monotonic() if now is None else now
        physics_data = self._read_page(self.physics_page, PHYSICS_SIZE)
        if self._needs_reopen(physics_data, now):
            # The wrapper deletes its files when the game exits and creates new
            # ones on the next launch, which the open handles would never see.
            # connect() raises once the files are gone, sending the caller back
            # to waiting for the game.
            self.disconnect()
            self.connect()
        static_data = self._read_page(self.static_page, STATIC_SIZE)

        return [physics_data, static_data]

    def get_rpm_percent(self, data, prev_value) -> int:
        if (data is None):
            print("Warning: data is None")
            return prev_value

        if self._stale:
            return 0

        if len(data[0]) < PHYSICS_SIZE or len(data[1]) < STATIC_SIZE:
            print("Warning: data is not long enough")
            return prev_value

        current_rpm = PHYSICS_TELEMETRY.unpack_from(data[0])[CURR_POS]
        # print(f"RPM: {current_rpm}")

        if self.max_rpm != 0:
            max_rpm = self.max_rpm
        else:
            max_rpm = STATIC_TELEMETRY.unpack_from(data[1])[MAX_POS]
            # max_rpm = ACR_PHYSICS_TELEMETRY.unpack_from(data[0])[ACR_PHYSICS_MAX_POS]
        # print(f"Max RPM: {max_rpm}")

        if current_rpm <= 0:
            return 0
        if max_rpm <= 0:
            return prev_value
        rpm_percent = int((current_rpm / max_rpm) * 100)
        return flash_at_limiter(rpm_percent, BLINK_THRESHOLD_PERCENT)
