"""Run as python host/opendmtq_host <command>: this folder's parent goes on the path (Python is started isolated, so
nothing else puts it there), and the command line takes over."""

import os
import signal
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from opendmtq_host.cli import main  # noqa: E402  (needs the path above)

# A command piped into `head` and the like ends quietly (not the running server: a connection its other end closed is no end
# of it). Windows has no such signal.
if hasattr(signal, "SIGPIPE") and sys.argv[1:2] != ["run"]:
    signal.signal(signal.SIGPIPE, signal.SIG_DFL)
try:
    sys.exit(main())
except KeyboardInterrupt:
    # Ctrl+C at a question or in a wait: the shell's next line starts on one of its own.
    print(file=sys.stderr)
    sys.exit(130)
