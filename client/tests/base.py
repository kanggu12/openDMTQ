"""What the tests share: a launcher folder of their own for each test, and a stand-in for the player."""

import contextlib
import os
import shutil
import tempfile
import textwrap
import threading
import unittest

# A stand-in for the player: a script that writes the arguments it was started with and the settings file it was given
# into a file beside itself, lists two made-up sound devices for --audio-devices, and ends with the code it is told.
FAKE_PLAYER = textwrap.dedent('''\
    import json, os, sys
    here = os.path.dirname(os.path.abspath(__file__))
    if sys.argv[1:] == ["--audio-devices"]:
        print(json.dumps({"id": "{0.0.0.00000000}.{aaaa}", "name": "Speakers (made up)", "default": True}))
        print("a line that is no device")
        print(json.dumps({"id": "{0.0.0.00000000}.{bbbb}", "name": "Headphones (made up)", "default": False}))
        sys.exit(0)
    args = sys.argv[1:]
    print("stand-in player: started")
    if os.environ.get("FAKE_PLAYER_FRAME"):
        # The real player's line as the game's first frame shows (arm32/desktop/frames.cpp), as its log has it.
        print("player: the game's first frame")
    settings = open(args[args.index("--settings") + 1], encoding="utf-8").read() if "--settings" in args else ""
    with open(os.path.join(here, "started.json"), "w", encoding="utf-8") as f:
        json.dump({"args": args, "settings": settings}, f)
    sys.exit(int(os.environ.get("FAKE_PLAYER_EXIT", "0")))
''')


# The last game's sound as the player writes it beside the settings file (arm32/desktop/mixer.cpp, Mixer::result), its
# lines and notes as they are, with made-up values: shared, a 10 ms period, 18.4 ms from the mix to the device's output.
SOUND_RESULT = textwrap.dedent('''\
    # The last game's sound as the player measured it: how it had the device, the device's period and buffer, the time
    # from the mix to the device's output (its own clock's), and the gaps: the device running dry, and the game's own
    # sound falling behind. The PC client's Sound page shows it.
    time=2026-11-17T09:30:12
    output=WASAPI
    mode=shared
    asked=shared low
    rate=48000
    period_ms=10.00
    buffer_ms=22.0
    latency_ms=18.4
    latency_min_ms=16.9
    latency_max_ms=21.2
    latency_measures=31204
    seconds=183.2
    gaps=0
    game_gaps=0
''')


def begin(work, name):
    """The window's app.begin, for a stand-in without a look of its own: the worker alone."""
    threading.Thread(target=work, daemon=True, name=name).start()


@contextlib.contextmanager
def full_disk():
    """A full disk for the launcher's own files (state.put): an empty file can be made, and takes not a byte."""
    from unittest import mock

    class Full:
        def __init__(self, fd, *given, **more):
            self.fd = fd

        def __enter__(self):
            return self

        def __exit__(self, *failure):
            os.close(self.fd)

        def write(self, text):
            # As the system says it: no file's name with it.
            raise OSError(28, "No space left on device")
    with mock.patch("os.fdopen", Full):
        yield


class Folder(unittest.TestCase):
    """A test with its own launcher folder (OPENDMTQ_CLIENT_DIR), its own user folder, and the stand-in player."""

    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="odq-client-test-")
        self.saved = {k: os.environ.get(k) for k in ("OPENDMTQ_CLIENT_DIR", "LOCALAPPDATA", "XDG_DATA_HOME",
                                                     "OPENDMTQ_PLAYER", "FAKE_PLAYER_EXIT", "FAKE_PLAYER_FRAME")}
        os.environ["OPENDMTQ_CLIENT_DIR"] = os.path.join(self.home, "client")
        os.environ["LOCALAPPDATA"] = os.path.join(self.home, "local")
        os.environ["XDG_DATA_HOME"] = os.path.join(self.home, "local")
        os.environ.pop("FAKE_PLAYER_EXIT", None)
        os.environ.pop("FAKE_PLAYER_FRAME", None)
        self.player = os.path.join(self.home, "player", "fake_player.py")
        os.makedirs(os.path.dirname(self.player))
        with open(self.player, "w", encoding="utf-8") as f:
            f.write(FAKE_PLAYER)
        os.environ["OPENDMTQ_PLAYER"] = self.player
        # The installer's logs in a temporary folder of the test's own, never the system's (Delete all takes them).
        from unittest import mock
        from opendmtq_client import installer
        self.setup_logs = os.path.join(self.home, "temp")
        os.makedirs(self.setup_logs)
        self.logs_patch = mock.patch.object(installer, "log_folder", lambda: self.setup_logs)
        self.logs_patch.start()

    def tearDown(self):
        self.logs_patch.stop()
        for k, v in self.saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self.home, ignore_errors=True)

    def started(self):
        """What the stand-in player was started with: {"args", "settings"}, or None."""
        import json
        path = os.path.join(os.path.dirname(self.player), "started.json")
        if not os.path.isfile(path):
            return None
        with open(path, encoding="utf-8") as f:
            return json.load(f)
