"""The program that prepares the database: the migrations' runner, in PHP, which every part runs at its start under the lock the
whole database shares (the first one migrates, the others wait and find nothing to do)."""

import os
import shutil


def command():
    """php and setup-db.php as this install has them: OPENDMTQ_PHP (the host program and the Windows zip name their own),
    else php on the PATH; OPENDMTQ_SETUP_DB, else game/bin/setup-db.php in OPENDMTQ_APP (the images' /opt/opendmtq), else
    the repository's server/game/bin/setup-db.php beside these tools. None where either cannot be found."""
    php = os.environ.get("OPENDMTQ_PHP") or shutil.which("php")
    script = os.environ.get("OPENDMTQ_SETUP_DB", "")
    if not script:
        app_dir = os.environ.get("OPENDMTQ_APP", "")
        here = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "server")
        for folder in ([app_dir] if app_dir else []) + [here]:
            candidate = os.path.join(folder, "game", "bin", "setup-db.php")
            if os.path.isfile(candidate):
                script = os.path.normpath(candidate)
                break
    if not php or not script or not os.path.isfile(script):
        return None
    return [php, script]
