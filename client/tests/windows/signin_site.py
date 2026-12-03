"""The stand-in site of signin.sh: a server with a sign-in service and a directory (client/tests/stub.py), its address in
OUT/site.url, what its service answers as OUT/answer says at the moment ("ok", or an error's name; no file: "ok")."""

import os
import sys
import time

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from tests import stub  # noqa: E402


def main(out):
    site = stub.Site()
    site.providers = [stub.CLUB, stub.DIRECTORY]
    site.start()
    # Whole at once: signin.sh reads it as soon as it is there.
    with open(os.path.join(out, "site.tmp"), "w", encoding="ascii") as f:
        f.write(site.url)
    os.replace(os.path.join(out, "site.tmp"), os.path.join(out, "site.url"))
    while True:
        try:
            with open(os.path.join(out, "answer"), encoding="ascii") as f:
                site.provider_answer = f.read().strip() or "ok"
        except OSError:
            site.provider_answer = "ok"
        time.sleep(0.05)


main(sys.argv[1])
