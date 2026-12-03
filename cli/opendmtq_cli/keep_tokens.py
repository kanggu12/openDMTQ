"""What `./opendmtq restore` keeps of the live server on SQLite, as the admin pages' restore keeps it: the restored database
gets the server's API tokens, accounts, webhooks, game sign-ins of the players it has, the highest player number handed
out, the broadcast switches and settings, the server's own state (its address records, its settings) and every table a
backup leaves out (the keys, the admin pages' sessions, the throttles, the one-time links), and none of the backup's. An old
backup must not bring back a token revoked since, an account deleted since, an old password or a webhook deleted since,
nor end what was made since, nor the sign-in of a game playing now, nor hand a player number out again. A server with no
account yet (a new machine) takes the backup's accounts, and one with nothing of its own yet (no account, player or play)
the backup's webhooks too, where it has none; what the webhooks' loop knew and had waiting in the backup goes either way.

The rules themselves are the data layer's, the admin pages' restore's too (tools/opendmtq_tools/data/move.py read_kept()
and put_kept()): they live there once. The restore runs this in the tools container, beside the database (backup.restore
copies it there), once the restored database is at this release's schema (setup-db.php --snapshot, in the server's
image), before it takes the live one's place:

    python3 -I keep_tokens.py <the live database> <the restored database>

Its last line is JSON: what the owner has to know of the kept (put_kept()'s answer), which the restore says (backup.kept_words).

The tools image's Python has the data layer; this file names the schema it reads by OPENDMTQ_SCHEMA (the command line
mounts this copy's). Python 3.9 and later, as the command line.
"""

import json
import os
import sys


def keep_all(live, restored):
    """Puts into the restored database (a SQLite file at this release's schema) what the live one keeps, by the data
    layer's rules, in one transaction. Returns (tokens kept or None when the backup's stay, accounts kept or None when the
    backup's stay, webhooks kept or None when the backup's stay, what the owner has to know of them). A live database that is
    not there (a new machine) or cannot be read (damaged) keeps nothing: the backup's accounts, webhooks, API tokens, game
    sign-ins and broadcast switches and settings stay then, as they do on a live database with nothing of its own yet (a new
    server)."""
    from opendmtq_tools.data import db, move
    from opendmtq_tools.data.settings import DbSettings
    kept = move.KEPT_NOTHING
    if os.path.isfile(live):
        try:
            source = db.Database.connect(DbSettings("sqlite", path=live), "restore", timed=False)
        except db.DbError:
            # Damaged past opening: nothing of it to keep.
            source = None
        if source is not None:
            try:
                kept = move.read_kept(source)
            except db.DbError:
                kept = move.KEPT_NOTHING
            finally:
                source.close()
    target = db.Database.connect(DbSettings("sqlite", path=restored), "restore", timed=False)
    try:
        # Every rule in one write: the restored file takes the live one's place whole, or not at all.
        known = target.write("restore", lambda tx: move.put_kept(tx, kept))
    finally:
        target.close()
    accounts = len(kept["accounts"]) if kept["accounts"] else None
    webhooks = None if kept["empty"] and not kept["webhooks"] else len(kept["webhooks"])
    # A server with nothing of its own keeps the backup's tokens (with any made here): None says so.
    tokens = None if kept["empty"] else len(kept["tokens"])
    return tokens, accounts, webhooks, known


if __name__ == "__main__":
    # Said on the way, for the restore's log: how many tokens, accounts and webhooks stay. Never the tokens, passwords or
    # webhooks' addresses themselves.
    tokens, accounts, hooks, known = keep_all(sys.argv[1], sys.argv[2])
    print("API tokens: the backup's (this server has nothing of its own yet)" if tokens is None else f"API tokens kept: {tokens}")
    print("accounts: the backup's (this server has none)" if accounts is None else f"accounts kept: {accounts}")
    print("webhooks: the backup's (this server has none of its own yet)" if hooks is None else f"webhooks kept: {hooks}")
    print(json.dumps(known))
