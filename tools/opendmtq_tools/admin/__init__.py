"""OpenDMTQ admin pages (served at /opendmtq/admin through the game server, beside the players' site at /opendmtq), and its
HTTP API at /opendmtq/api/v1 (api.py, docs/api.md).

Runs in the tools image, which already has Java, apktool and the signer, so the phone app is built
right here. Sign-in with an ID and a password: the owner's from .env (ADMIN_USER, ADMIN_PASSWORD), or an
account with admin rights made on the Accounts page; every form carries a CSRF token; failed sign-ins are
throttled per address. The API takes a token made on the Accounts page instead.

Run: gunicorn -w 1 --threads 8 -b 0.0.0.0:8000 opendmtq_tools.admin:app
(the sign-ins, the throttle, the jobs and the values shown once live in the database: with a network database several
processes or replicas answer alike)
"""

from .. import songs, strings
# The application first; each page adds its addresses to it as it is imported.
from .core import app
from . import core, auth, assets, jobs, apps, players, recordings, song_pages, status, backups, accounts, logs
# A player's game state, after the Players page whose rows it reads.
from . import game
# The Game page: quests, mails and what is locked, from the songs and the players' states.
from . import game_page
from . import charts, insights, setup, lifecycle, this_pc
# What people sign in with: this server's accounts and the sign-in services.
from . import signin_page
# The Notices page and its cards beside the maintenance one (song_pages): the notice on the site, Discord and Slack.
from . import notices, notice, webhooks
# The sign-ins through a service, for every door.
from . import sso
# The API last: its routes call every page's actions, and its token check comes after the pages' sign-in gate.
from . import tokens, site, api_routes, api

# The addresses of what runs this service (health, readiness, figures) and every request's figures.
from . import probes
from .. import metrics, worker
# Every statement, transaction and connection of this process in the figures.
metrics.watch_database()

# Every page in place: the database brought to this release's schema, then the start's work (core.prepare_database), in a
# thread of its own while the pages already answer; and the worker's work (the webhooks, the daily backup, the clean-up)
# in a thread of its own, one for the whole server by its lease (WORKER=apart: a worker of its own does it).
core.start_prepare()
worker.start_inside()
# This service's own lines in the form and at the level LOG_FORMAT and LOG_LEVEL say (the environment, else what these
# pages keep in the database) from its start, once the database is prepared, and again every minute, so that a change
# made on another copy's pages holds here too.
core.at_start(worker.follow_logging)
worker.start_following_logging()

__all__ = ["app", "songs", "strings", "charts", "insights", "setup", "core", "auth", "assets", "jobs", "apps", "players", "recordings", "song_pages",
           "status", "backups", "accounts", "logs", "tokens", "site", "api_routes", "api", "lifecycle", "this_pc",
           "game", "game_page", "sso", "notices", "notice", "webhooks", "probes", "signin_page"]
