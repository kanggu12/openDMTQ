"""Runs tests/signin/life.py as the admin pages of an install without containers run: with their Python, their settings and the
environment their program gives them (a Linux install's and the Windows bundle's alike).

Usage: python life_here.py APP STAGE WHEN...     (APP: the folder with host/ and tools/, the install's own or the bundle's app)"""

import os
import runpy
import sys

here = os.path.dirname(os.path.abspath(__file__))
app = os.path.abspath(sys.argv[1])
# The bundle's Python looks in no folder of its own accord.
sys.path[:0] = [here, os.path.join(app, "host")]

from opendmtq_host import folders, programs, settings  # noqa: E402 (found by the line above)

values, found = settings.settings(), programs.find_programs()
os.environ.update(folders.tools_env(values, found))
# The admin service as the server's own pages ask it.
os.environ["ADMIN_URL"] = folders.server_env(values, found)["ADMIN_URL"]
# These installs speak HTTP on the one port, and the test authority's files lie beside this one.
os.environ.update(SCHEME="http", TLS=here, OUT=here)
sys.argv = ["life.py", *sys.argv[2:]]
runpy.run_path(os.path.join(here, "life.py"), run_name="__main__")
