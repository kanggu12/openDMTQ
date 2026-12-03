"""A backup put back by a host install's command line (opendmtq restore; host/opendmtq_host/commands.py), by the Backups page's
own work (admin/backups.py), also where the server does not run or cannot start. Docker Compose's command line has its own
(cli/opendmtq_cli/backup.py), as its server's files are a container's.

    python3 -I -m opendmtq_tools.restore ARCHIVE [--with-key | --key-only]

Its last line is what came of it, as JSON: {"done": true, "saved": the backup of the state before it, "kept": the file the damaged
database before it was kept as, "missing": whether there was none, "known": what became of the accounts and the sign-in
services (data/move.py put_kept()), "key": "restored", "same", "other" or "none", "key_kept": the folder the key before it went to},
or {"done": false, "why": words}.
"""

import argparse
import json
import os
import sys


def main(argv=None):
    p = argparse.ArgumentParser(prog="restore", description="A backup put back.")
    p.add_argument("archive", help="the path of a backup")
    which = p.add_mutually_exclusive_group()
    which.add_argument("--with-key", action="store_true", help="its signing key too")
    which.add_argument("--key-only", action="store_true", help="its signing key alone")
    args = p.parse_args(argv)
    # The pages' code without their service: no worker, no migrations and no start's work of the server's beside a running one.
    os.environ.update({"WORKER": "apart", "OPENDMTQ_PREPARE": "no"})
    from .admin import backups, core
    path, out = os.path.abspath(args.archive), {"done": True}
    name = os.path.basename(path)
    with core.acting_as("en", ("OpenDMTQ.exe" if os.name == "nt" else "./opendmtq") + " restore"):
        try:
            if not args.key_only:
                with backups.restoring():
                    out.update(backups.put_back(name, path))
                core.changed("backup_action:restore", name)
            theirs, ours = backups.key_digest_in(path), backups.current_key_digest()
            out["key"] = "none" if theirs is None else "same" if theirs == ours else "other"
            # The key too where this server has none. The key alone: whatever it is, as put_key() refuses none and the same one in
            # its words.
            if args.key_only or out["key"] == "other" and (args.with_key or ours is None):
                out["key_kept"], out["key"] = backups.put_key(name, path), "restored"
        except backups.NotRestored as e:
            out = {"done": False, "why": core.plain(str(e))}
        except core.Refused as e:
            out = {"done": False, "why": core.plain(e.words) if e.words else e.sentence()}
    print(json.dumps(out))
    return 0 if out["done"] else 1


if __name__ == "__main__":
    sys.exit(main())
