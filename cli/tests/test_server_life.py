"""The server's life on the command line, as the admin pages' Server page names it: with Docker Compose ./opendmtq
delete-data, repair and uninstall (cli/opendmtq_cli/app.py), and the host install's own removal of itself
(host/opendmtq_host/remove.py), which its uninstall and the Server page's Uninstall both use."""

import importlib
import json
import os
import re
import sys
import tempfile
import unittest
from unittest import mock

from opendmtq_cli import app, system

from .sandbox import DOWN, Sandbox, done, game_database

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class DeleteDataTest(unittest.TestCase):
    """./opendmtq delete-data (SRV-48)."""

    def sizes(self, args, env):
        """The tools container's count of the parts, as opendmtq_tools.server_data prints it."""
        return done(0, json.dumps({p: {"bytes": 1048576, "can_delete": True} for p in app.DATA_PARTS}) + "\n")

    def test_without_parts_it_lists_them_with_their_size(self):
        with Sandbox() as sb:
            sb.tools["server_data"] = self.sizes
            self.assertEqual(sb.call(app.cmd_delete_data, parts=[], yes=False, no_backup=False), 0, sb.output())
            for part in app.DATA_PARTS:
                self.assertIn(part, sb.output())
            self.assertIn("1.0 MB", sb.output())
            self.assertEqual([c[1] for c in sb.tool_calls], [("sizes",)])

    def test_a_part_there_is_not_is_refused(self):
        with Sandbox() as sb:
            self.assertEqual(sb.call(app.cmd_delete_data, parts=["everything"], yes=True, no_backup=False), 1)
            self.assertIn("no such part: everything", sb.output())
            self.assertEqual(sb.tool_calls, [])

    def test_without_a_terminal_to_answer_nothing_goes(self):
        with Sandbox() as sb:
            self.assertEqual(sb.call(app.cmd_delete_data, parts=["logs"], yes=False, no_backup=False), 1)
            self.assertIn("--yes", sb.output())
            self.assertEqual(sb.tool_calls, [])

    def test_a_backup_first_kept_then_the_parts_in_the_tools_container(self):
        with Sandbox() as sb:
            sb.write("data/state/dmtq.db3", game_database())
            self.assertEqual(sb.call(app.cmd_delete_data, parts=["logs", "apps"], yes=True, no_backup=False), 0, sb.output())
            made = sb.backups()
            self.assertEqual(len(made), 1)
            self.assertIn("before-delete", made[0])
            module, args, env = sb.tool_calls[0]
            self.assertEqual((module, args), ("server_data", ("delete", "logs", "apps", "--keep", made[0])))
            # Where the tools container sees the data (compose.yaml, service tools).
            self.assertEqual(env["OPENDMTQ_DB"], "/data/state/dmtq.db3")
            self.assertEqual(env["OPENDMTQ_CONTENT"], "/data/content")
            self.assertIn("deleted: logs, apps", sb.output())

    def test_what_stays_is_said_before_the_database_goes(self):
        # As the Server page says it: what goes is the players' and their accounts, and the server stays as its owner set it up.
        with Sandbox() as sb:
            sb.tools["server_data"] = self.sizes
            self.assertEqual(sb.call(app.cmd_delete_data, parts=["database"], yes=False, no_backup=True), 1)
            self.assertIn("Players, their records, quests done and mails, and the site's accounts go.\n"
                          "Locks, quests, prices, settings, mails for new players, planned mails, webhooks, API tokens and sign-in services stay.\n", sb.output())
            # The look at the file alone.
            self.assertEqual([call[:2] for call in sb.tool_calls], [("repair", ("file",))])
        with Sandbox() as sb:
            sb.call(app.cmd_delete_data, parts=["logs"], yes=False, no_backup=True)
            self.assertNotIn("stay.", sb.output())
        # CLI-345: of a damaged one nothing stays, and it is not said to.
        with Sandbox() as sb:
            sb.write("data/state/dmtq.db3", "no database " * 80)
            sb.call(app.cmd_delete_data, parts=["database"], yes=False, no_backup=True)
            self.assertIn("The database is damaged: a new, empty one takes its place, and the damaged file is kept beside it.\n", sb.output())
            self.assertNotIn("stay.", sb.output())


class ToolsContainerTest(unittest.TestCase):
    """What the module in the tools container is given reaches it inside the container: its names on compose's command line,
    their values through compose's environment (SRV-48)."""

    def test_container_env_goes_into_the_container(self):
        from opendmtq_cli import system
        calls = []
        with mock.patch.object(system, "compose", lambda *args, **kw: calls.append((args, kw)) or done()), \
                mock.patch.object(system, "_tools_built", True):
            system.tool("server_data", "sizes", container_env={"OPENDMTQ_DB": "/data/state/dmtq.db3", "ADMIN_PASSWORD": "pw"})
        args, kw = calls[0]
        self.assertEqual(args[:4], ("--profile", "tools", "run", "--rm"))
        self.assertEqual(args[4:8], ("-e", "OPENDMTQ_DB", "-e", "ADMIN_PASSWORD"))
        self.assertEqual(args[8:], ("tools", "opendmtq_tools.server_data", "sizes"))
        # The values only in compose's environment: a password never in a process list.
        self.assertEqual(kw["extra_env"]["ADMIN_PASSWORD"], "pw")
        self.assertNotIn("pw", args)


class RepairTest(unittest.TestCase):
    """./opendmtq repair (SRV-49)."""

    def test_the_images_the_data_and_every_part_again(self):
        with Sandbox("PUBLIC_HOST=192.168.0.10\nADMIN_PASSWORD=pw\n") as sb:
            # No git here: the program's files are not looked at.
            sb.programs[("git", "-C")] = done(128)
            self.assertEqual(sb.call(app.cmd_repair), 0, sb.output())
            module, args, env = next(c for c in sb.tool_calls if c[0] == "repair")
            self.assertEqual(env["OPENDMTQ_DB"], "/data/state/dmtq.db3")
            self.assertEqual(env["ADMIN_PASSWORD"], "pw")
            self.assertIn(("up", "-d", "--force-recreate", "server", "admin", "edge"), sb.compose_calls)
            self.assertIn(("up", "-d", "builder"), sb.compose_calls)
            self.assertIn("the server runs again", sb.output())

    def test_changed_program_files_are_named(self):
        with Sandbox("PUBLIC_HOST=192.168.0.10\nADMIN_PASSWORD=pw\n") as sb:
            sb.programs[("git", "-C")] = done(0, " M server/portal/login.php\n")
            self.assertEqual(sb.call(app.cmd_repair), 0, sb.output())
            self.assertIn("files changed from this folder's commit: server/portal/login.php", sb.output())

    def test_a_missing_database_leaves_the_server_as_it_is_with_the_restore(self):
        # The repair in the tools container finds the database gone while backups of the server's are beside it (its
        # status for that, repair.DATABASE_MISSING): the server is not started, as its start would make a new, empty
        # database in its place, and the restore of the newest backup is said (CLI-243; before, the repair said
        # "database: skip", started the server on a new, empty database, and the players were gone without a word).
        with Sandbox("PUBLIC_HOST=192.168.0.10\nADMIN_PASSWORD=pw\n") as sb:
            sb.programs[("git", "-C")] = done(128)
            sb.write("data/backups/opendmtq-server-backup-20261126-191900-stop.tar.gz", b"x")
            sb.write("data/backups/opendmtq-server-backup-20261126-192000-uploaded.tar.gz", b"x")
            sb.tools["repair"] = lambda args, extra: app.REPAIR_DATABASE_MISSING
            self.assertEqual(sb.call(app.cmd_repair), 1, sb.output())
            # The repair's own line names the backup and its restore (its words: ADM-520); the command adds the server's
            # state alone, the loss said once (before: said again whole, in other words, under the repair's line).
            said = " ".join(sb.output().split())
            self.assertIn("the server was not started: its start would make a new, empty database in the missing one's "
                          "place; ./opendmtq up starts it with the data once that backup is restored", said)
            self.assertNotIn("is missing", said)
            self.assertFalse([c for c in sb.compose_calls if c[:1] == ("up",)], sb.compose_calls)
            self.assertNotIn("the server runs again", sb.output())
        # The status is the repair module's own.
        from opendmtq_tools import repair
        self.assertEqual(app.REPAIR_DATABASE_MISSING, repair.DATABASE_MISSING)

    def test_the_song_lists_lines_are_the_commands_own(self):
        # CLI-275: the song list made again (setup, up, restart, delete-data): its lines in the command's own marks, an ok
        # for what it made and a warning for what is wrong with the game's files (before: "song list: 26 songs" stood bare
        # among the command's marks).
        with Sandbox("PUBLIC_HOST=192.168.0.10\nADMIN_PASSWORD=pw\n") as sb:
            sb.tools["songs"] = lambda args, extra: done(0, "song list: 26 songs, 3 small jackets made for the site\n"
                                                         "song list: the client data lacks 2 files of the game's own: a, b\n")
            made = []
            sb.call(lambda args: made.append(app.song_list()))
            self.assertEqual(made, [True])
            lines = [line.rstrip() for line in sb.output().splitlines() if "song list" in line]
            self.assertEqual(lines, ["  ok    song list: 26 songs, 3 small jackets made for the site",
                                     "  warn  song list: the client data lacks 2 files of the game's own: a, b"])
            sb.tools["songs"] = lambda args, extra: done(1, "", "Traceback (most recent call last):\nOSError: made up\n")
            sb.call(lambda args: made.append(app.song_list()))
            self.assertEqual(made, [True, False])

    def test_a_database_gone_under_a_running_server_is_said_as_such(self):
        # CLI-263: the file gone while the server runs (by hand, a disk): the server is left running, and the words say it
        # runs without its database until the restore, which starts it again with the data (before, it said "The server was
        # not started" of a server that ran, its health 503 and its site refused).
        with Sandbox("PUBLIC_HOST=192.168.0.10\nADMIN_PASSWORD=pw\n") as sb:
            sb.programs[("git", "-C")] = done(128)
            sb.state = "running"
            sb.write("data/backups/opendmtq-server-backup-20261126-191900-stop.tar.gz", b"x")
            sb.tools["repair"] = lambda args, extra: app.REPAIR_DATABASE_MISSING
            self.assertEqual(sb.call(app.cmd_repair), 1, sb.output())
            said = " ".join(sb.output().split())
            self.assertIn("until that backup is restored, the server runs without its database: its players cannot sign in, "
                          "and the site does not open", said)
            self.assertNotIn("was not started", said)
            self.assertNotIn("is missing", said)
            self.assertEqual(sb.state, "running")


class Images:
    """Docker's images and the containers made from them, as far as an update and an uninstall ask: images {one: its names}, ran
    {a container: (its image, the name it was made by)}, labelled: those that Compose built for this copy."""

    def __init__(self, sb, images, ran, labelled=(), elsewhere=()):
        self.images, self.ran, self.labelled, self.elsewhere = images, ran, set(labelled), set(elsewhere)
        sb.programs[("docker", "ps", "-aq")] = lambda cmd, **k: done(0, "\n".join(self.ran) + "\n")
        sb.programs[("docker", "inspect", "-f", "{{.Image}} {{.Config.Image}}")] = (
            lambda cmd, **k: done(0, "".join(f"{' '.join(self.ran[c])}\n" for c in cmd[4:])))
        sb.programs[("docker", "image", "inspect", "-f", "{{json .RepoTags}}")] = (
            lambda cmd, **k: done(0, json.dumps(self.images[cmd[-1]]) + "\n") if cmd[-1] in self.images else done(1))
        sb.programs[("docker", "image", "ls")] = (
            lambda cmd, **k: done(0, "".join(f"{one}\n" for one in self.labelled if self.images.get(one) == [])))
        sb.programs[("docker", "image", "rm")] = self.remove
        sb.programs[("docker", "image", "inspect")] = done(0)
        sb.programs[("docker", "image", "inspect", "-f", "{{.Id}}")] = self.named

    def named(self, cmd, **kwargs):
        one = next((i for i, names in self.images.items() if cmd[-1] in (i, *names)), None)
        return done(0, f"{one}\n") if one else done(1)

    def remove(self, cmd, **kwargs):
        said, code = "", 0
        for asked in cmd[3:]:
            one = next((i for i, names in self.images.items() if asked in (i, *names)), None)
            if one is None or one in self.elsewhere or one in [image for image, _ in self.ran.values()]:
                code = 1
                continue
            if asked in self.images[one]:
                self.images[one].remove(asked)
                said += f"Untagged: {asked}\n"
            if not self.images[one]:
                del self.images[one]
                said += f"Deleted: {one}\nDeleted: sha256:alayer\n"
        return done(code, said)


class OldImagesTest(unittest.TestCase):
    """CLI-342: an update takes the images it replaced away, this copy's alone, once the new version runs."""

    BUILT = {"sha256:s1": [], "sha256:t1": [], "sha256:t0": [], "sha256:s2": ["opendmtq-server:local"], "sha256:t2": ["opendmtq-tools:local"],
             "sha256:other": [], "sha256:edge": ["nginx:1"]}
    BEFORE = {"server": ("sha256:s1", "opendmtq-server:local"), "admin": ("sha256:t1", "opendmtq-tools:local"), "edge": ("sha256:edge", "nginx:1")}
    AFTER = {"server": ("sha256:s2", "opendmtq-server:local"), "admin": ("sha256:t2", "opendmtq-tools:local"), "edge": ("sha256:edge", "nginx:1")}

    def test_those_built_here(self):
        with Sandbox() as sb:
            docker = Images(sb, {i: list(n) for i, n in self.BUILT.items()}, dict(self.BEFORE), labelled=("sha256:t0", "sha256:t1"))
            system.note_images()
            # Not while the version before still runs: nothing of it goes.
            self.assertEqual(system.old_images(), ["sha256:t0"])
            docker.ran = dict(self.AFTER)
            system.drop_old_images()
            # Both that ran, and one that a build before gave up the name of; the edge's is still run, and another program's
            # image without a name is nobody's here.
            self.assertEqual(sorted(docker.images), ["sha256:edge", "sha256:other", "sha256:s2", "sha256:t2"])
            self.assertIn("removed 3 images this server ran before", sb.output())
            system.drop_old_images()
            self.assertEqual(sb.output().count("removed"), 1)

    def test_a_releases_by_name(self):
        with Sandbox() as sb:
            images = {"sha256:s1": ["ghcr.io/x/server:1"], "sha256:t1": ["ghcr.io/x/tools:1", "mine:kept"], "sha256:m1": ["mariadb:1"],
                      "sha256:s2": ["ghcr.io/x/server:2"], "sha256:t2": ["ghcr.io/x/tools:2"], "sha256:m2": ["mariadb:2"]}
            ran = lambda n: {"server": (f"sha256:s{n}", f"ghcr.io/x/server:{n}"), "admin": (f"sha256:t{n}", f"ghcr.io/x/tools:{n}"),
                             "mariadb": (f"sha256:m{n}", f"mariadb:{n}")}
            docker = Images(sb, images, ran(1), elsewhere=("sha256:m1",))
            system.note_images()
            docker.ran = ran(2)
            system.drop_old_images()
            # The name somebody gave one stays with them, and so does the one another server's container is made from.
            self.assertEqual(docker.images, {"sha256:t1": ["mine:kept"], "sha256:m1": ["mariadb:1"], "sha256:s2": ["ghcr.io/x/server:2"],
                                             "sha256:t2": ["ghcr.io/x/tools:2"], "sha256:m2": ["mariadb:2"]})

    def test_another_servers_stay_and_those_before_a_stop_go(self):
        # CLI-349: the same release twice on one PC; this one is updated while the other one runs, and while down had taken this one's
        # containers: what ran until then is noted, in data/state.
        images = lambda: {"sha256:s1": ["ghcr.io/x/server:1"], "sha256:t1": ["ghcr.io/x/tools:1"], "sha256:s2": ["ghcr.io/x/server:2"],
                          "sha256:t2": ["ghcr.io/x/tools:2"]}
        ran = lambda n: {"server": (f"sha256:s{n}", f"ghcr.io/x/server:{n}"), "admin": (f"sha256:t{n}", f"ghcr.io/x/tools:{n}")}
        for others, left in (({"theirs": ran(1)["server"]}, {"sha256:s1", "sha256:s2", "sha256:t2"}), ({}, {"sha256:s2", "sha256:t2"})):
            with self.subTest(others), Sandbox() as sb:
                docker = Images(sb, images(), {**ran(1), **others})
                os.makedirs(os.path.join(sb.data, "state"))
                system.note_images(stopping=True)
                docker.ran = dict(others)
                # The next start, a run of its own.
                with mock.patch.object(system, "_ran", {}):
                    system.note_images()
                    docker.ran = {**ran(2), **others}
                    system.drop_old_images()
                self.assertEqual(set(docker.images), left)
                self.assertNotIn("images.json", os.listdir(os.path.join(sb.data, "state")))

    def test_one_named_in_env_is_fetched(self):
        # CLI-349: a release image that is not here is fetched by the start, for the processor compose.yaml says; where it cannot be, the way to
        # bring it, with what Docker said. (Before: refused, also where Docker had only to be asked.)
        env_text = "PUBLIC_HOST=192.168.0.10\nOPENDMTQ_SERVER_IMAGE=ghcr.io/x/server:2\nOPENDMTQ_TOOLS_IMAGE=ghcr.io/x/tools:2\n"
        for there in (True, False):
            with self.subTest(there), Sandbox(env_text) as sb:
                have, pulled = {"ghcr.io/x/tools:2"}, []
                sb.programs[("docker", "image", "inspect")] = lambda cmd, **k: done(0 if cmd[-1] in have else 1)

                def compose(*args, **kwargs):
                    if "pull" in args:
                        pulled.append(args)
                        if there:
                            have.add("ghcr.io/x/server:2")
                            return done()
                        return done(18, "", "dial tcp: lookup ghcr.io: no such host\n")
                    self.fail(args)
                with mock.patch.object(system, "compose", compose):
                    status = sb.call(lambda args: system.build("server", "tools", profile="tools"))
                self.assertEqual(pulled, [("--profile", "tools", "pull", "server")])
                self.assertIn("Fetching the image ghcr.io/x/server:2, named in .env", sb.output())
                self.assertEqual(status, 0 if there else 1)
                if not there:
                    self.assertIn("the image ghcr.io/x/server:2, named in .env, is not here and could not be fetched (dial tcp: lookup ghcr.io: no such host): "
                                  "docker load or docker pull it first (docs/closed-network.md)", sb.output())

    def test_up_does_it_once_the_server_answers_and_a_failed_one_not(self):
        for healthy in (True, False):
            with Sandbox() as sb, mock.patch.object(app, "wait_builder"):
                sb.write("data/content/mobile/patch.txt", "x")
                sb.state = "running"
                docker = Images(sb, {i: list(n) for i, n in self.BUILT.items()}, dict(self.BEFORE))
                real = sb._compose

                def compose(*args, **kwargs):
                    if args[0] == "up":
                        docker.ran = dict(self.AFTER)
                    return real(*args, **kwargs)
                with mock.patch.object(system, "compose", compose), mock.patch.object(app, "have_game_data", return_value=True), \
                        mock.patch.object(app, "song_list", return_value=True), mock.patch.object(app, "database_problem", return_value=""), \
                        mock.patch.object(app, "wait_healthy", return_value={"songs": 1, "players": 0} if healthy else None):
                    status = sb.call(app.cmd_up)
                self.assertEqual((status, "sha256:s1" in docker.images), (0, False) if healthy else (1, True), sb.output())


class UninstallTest(unittest.TestCase):
    """./opendmtq uninstall (DEP-49)."""

    def server(self, sb):
        """The copy of OpenDMTQ inside the sandbox that is uninstalled: its program, its data and .env."""
        root = os.path.join(sb.root, "OpenDMTQ")
        for rel in ("opendmtq", "compose.yaml", "cli/opendmtq_cli/app.py", "data/state/dmtq.db3", ".env"):
            path = os.path.join(root, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.write("x")
        # (An update before images were taken away left one without a name.)
        self.docker = Images(sb, {"sha256:s1": ["opendmtq-server:local"], "sha256:t1": ["opendmtq-tools:local"], "sha256:t0": [],
                                  "sha256:e1": ["nginx:1"], "sha256:other": ["nginx:2"]},
                             {"server": ("sha256:s1", "opendmtq-server:local"), "edge": ("sha256:e1", "nginx:1")}, labelled=("sha256:t0",))
        return root, mock.patch.multiple(app, ROOT=root, DATA=os.path.join(root, "data"))

    def test_without_a_terminal_to_answer_nothing_goes(self):
        with Sandbox() as sb:
            root, paths = self.server(sb)
            with paths:
                self.assertEqual(sb.call(app.cmd_uninstall, keep_data=False, yes=False), 1)
            self.assertTrue(os.path.isfile(os.path.join(root, "opendmtq")))
            self.assertEqual(sb.compose_calls, [])

    def test_keeping_the_data_the_folder_keeps_data_and_env(self):
        with Sandbox() as sb:
            root, paths = self.server(sb)
            real = sb._compose

            def compose(*args, **kwargs):
                if "down" in args:
                    self.docker.ran = {}
                # Compose's own list, of the services .env asks for.
                return done(0, "nginx:1\nopendmtq-server:local\nopendmtq-tools:local\n") if "config" in args else real(*args, **kwargs)
            with paths, mock.patch.object(system, "compose", compose):
                self.assertEqual(sb.call(app.cmd_uninstall, keep_data=True, yes=True), 0, sb.output())
            # Every image built or downloaded for it, and nobody else's.
            self.assertEqual(self.docker.images, {"sha256:other": ["nginx:2"]})
            self.assertEqual(sorted(os.listdir(root)), [".env", "data"])
            self.assertTrue(os.path.isfile(os.path.join(root, "data", "state", "dmtq.db3")))
            self.assertIn((*DOWN, "--volumes", "--remove-orphans"), sb.compose_calls)
            self.assertIn("removed the image", sb.output())

    def test_every_service_of_compose_yaml_goes_whatever_env_asks_for(self):
        # CLI-348: a profile named on the command line takes the place of .env's (COMPOSE_PROFILES): the database of this PC's own and its
        # network stayed, its data deleted under it.
        with open(os.path.join(REPO, "compose.yaml"), encoding="utf-8") as f:
            profiles = set(re.findall(r'^ +profiles: \["([a-z]+)"\]', f.read(), re.M))
        for asked in ("", "COMPOSE_PROFILES=mariadb,valkey\n", "COMPOSE_PROFILES=mine\n"):
            with self.subTest(asked), Sandbox("PUBLIC_HOST=192.168.0.10\n" + asked) as sb:
                words = system.every_profile()
                self.assertEqual(set(words[::2]), {"--profile"})
                self.assertEqual(set(words[1::2]), profiles | ({"mine"} if "mine" in asked else set()))
                sb.call(app.cmd_down)
                self.assertEqual(sb.compose_calls[-1], (*words, "down"))

    def test_an_image_that_anything_else_is_made_from_stays(self):
        # CLI-349: another server's, or another program's, by the name it was made by or by another one of the same image (Docker refuses the
        # last name of an image alone).
        with Sandbox() as sb:
            root, paths = self.server(sb)
            self.docker.images["sha256:e1"] = ["nginx:1", "nginx:latest"]
            self.docker.images["sha256:db"] = ["mariadb:1"]
            self.docker.ran = {**self.docker.ran, "theirs": ("sha256:e1", "nginx:latest"), "theirs-db": ("sha256:db", "mariadb:1")}
            real = sb._compose

            def compose(*args, **kwargs):
                if "down" in args:
                    self.docker.ran = {one: made for one, made in self.docker.ran.items() if "theirs" in one}
                return done(0, "nginx:1\nmariadb:1\nopendmtq-server:local\nopendmtq-tools:local\n") if "config" in args else real(*args, **kwargs)
            with paths, mock.patch.object(system, "compose", compose):
                self.assertEqual(sb.call(app.cmd_uninstall, keep_data=True, yes=True), 0, sb.output())
            self.assertEqual(self.docker.images, {"sha256:other": ["nginx:2"], "sha256:e1": ["nginx:1", "nginx:latest"], "sha256:db": ["mariadb:1"]})

    def test_whole_the_folder_goes(self):
        with Sandbox() as sb:
            root, paths = self.server(sb)
            with paths:
                self.assertEqual(sb.call(app.cmd_uninstall, keep_data=False, yes=True), 0, sb.output())
            self.assertFalse(os.path.exists(root))

    def test_under_wsl_a_firewall_rule_that_is_not_there_asks_windows_nothing(self):
        with Sandbox(wsl=True) as sb:
            sb.windows_reachable()
            root, paths = self.server(sb)
            with paths:
                self.assertEqual(sb.call(app.cmd_uninstall, keep_data=True, yes=True), 0, sb.output())
            # Only the look, without administrator rights: no elevated PowerShell.
            self.assertTrue(sb.scripts)
            self.assertFalse([s for s in sb.scripts if "RunAs" in s])


class HostRequestTest(unittest.TestCase):
    """What the admin pages ask of a host install's running program: stop, restart, uninstall (DEP-383)."""

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, os.path.join(REPO, "host"))
        cls.server = importlib.import_module("opendmtq_host.server")

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.run_folder = folder.name
        patched = mock.patch.object(self.server, "RUN", folder.name)
        patched.start()
        self.addCleanup(patched.stop)

    def write(self, name, age):
        """A request written that many seconds ago."""
        path = os.path.join(self.run_folder, name)
        with open(path, "w", encoding="ascii") as f:
            f.write("1")
        then = self.server.time.time() - age
        os.utime(path, (then, then))
        return path

    def test_a_request_waits_until_its_page_has_answered(self):
        for name in ("stop.request", "restart.request", "uninstall.request"):
            self.assertIsNone(self.server.asked(name))
            self.write(name, 0)
            self.assertIsNone(self.server.asked(name), name)
            path = self.write(name, self.server.ANSWER_FIRST + 0.5)
            self.assertEqual(self.server.asked(name), path)
            # A clock set back by an hour after the page wrote it.
            self.write(name, -3600)
            self.assertEqual(self.server.asked(name), path)

    def test_the_running_program_takes_it_at_a_later_look(self):
        # A server's watch with its looks counted: the request is made right before one, and is done at the next.
        looks = []

        class Stopping:
            """The event watch() waits on: each wait is one look, two seconds later by the request's own time."""

            def wait(inner, seconds):
                looks.append(seconds)
                if len(looks) == 1:
                    self.write("restart.request", 0)
                elif len(looks) == 2:
                    self.write("restart.request", seconds)
                return len(looks) > 2

        server = mock.Mock(spec=self.server.Server, stopping=Stopping(), logs_look=self.server.time.time() + 60)
        server.commands.return_value = {}
        restarted_at = []
        server.restart.side_effect = lambda: restarted_at.append(len(looks))
        self.server.Server.watch(server)
        self.assertEqual(restarted_at, [2])
        self.assertFalse(os.path.exists(os.path.join(self.run_folder, "restart.request")))


class HostRemoveTest(unittest.TestCase):
    """host/opendmtq_host/remove.py: the host install's removal of itself (DEP-48)."""

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, os.path.join(REPO, "host"))
        cls.remove = importlib.import_module("opendmtq_host.remove")

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = os.path.join(self._tmp.name, "OpenDMTQ")
        for rel in ("opendmtq", "host/opendmtq_host/cli.py", ".host/venv/bin/python", "data/state/dmtq.db3", ".env"):
            path = os.path.join(self.root, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.write("x")
        self.paths = mock.patch.multiple(self.remove, ROOT=self.root, WINDOWS=False, MAC=False)
        self.paths.start()

    def tearDown(self):
        self.paths.stop()
        self._tmp.cleanup()

    def test_keeping_the_data(self):
        with mock.patch("builtins.print"):
            self.remove.remove_folder(True)
        self.assertEqual(sorted(os.listdir(self.root)), [".env", "data"])

    def test_whole(self):
        with mock.patch("builtins.print"):
            self.remove.remove_folder(False)
        self.assertFalse(os.path.exists(self.root))

    def test_keeping_the_data_it_ends_with_the_one_command_back(self):
        # DEP-368: `uninstall --keep-data` ends with the one command that installs again over the data kept, made while
        # the program was still there: the removal takes the modules that make it (before: ModuleNotFoundError after
        # the removal, exit 1, the way back never said).
        with open(os.path.join(self.root, "VERSION"), "w", encoding="utf-8") as f:
            f.write("0.12.0")
        said = []

        def removed(keep_data):
            # As the removal leaves it: the program's modules and the VERSION file gone.
            os.remove(os.path.join(self.root, "VERSION"))
            for name in [n for n in sys.modules if n == "opendmtq_tools" or n.startswith("opendmtq_tools.")]:
                gone[name] = sys.modules.pop(name)
            sys.modules["opendmtq_tools"] = None

        gone = {}
        # The version as this folder's VERSION file names it, not one an earlier test kept (it is read once).
        folders = importlib.import_module("opendmtq_host.folders")
        folders.version.cache_clear()
        try:
            with mock.patch.object(self.remove, "remove_folder", removed), \
                    mock.patch.object(self.remove, "remove_service", lambda: None), \
                    mock.patch.object(self.remove, "remove_link", lambda: None), \
                    mock.patch.object(self.remove, "say", said.append), \
                    mock.patch("opendmtq_host.folders.APP", self.root):
                self.remove.uninstall(True)
        finally:
            sys.modules.pop("opendmtq_tools", None)
            sys.modules.update(gone)
            folders.version.cache_clear()
        self.assertIn("the one command into the same folder takes it back:", said[-2])
        self.assertIn("/v0.12.0/", said[-1])
        self.assertIn(f"OPENDMTQ_DIR={self.root}", said[-1])

    def test_the_command_on_the_path_when_it_is_this_folders(self):
        home = os.path.join(self._tmp.name, "home")
        os.makedirs(os.path.join(home, ".local", "bin"))
        mine = os.path.join(home, ".local", "bin", "opendmtq")
        os.symlink(os.path.join(self.root, "opendmtq"), mine)
        with mock.patch.dict(os.environ, {"HOME": home}), mock.patch("builtins.print"):
            self.remove.remove_link()
        self.assertFalse(os.path.lexists(mine))
        # Another install's stays.
        os.symlink("/opt/other/opendmtq", mine)
        with mock.patch.dict(os.environ, {"HOME": home}), mock.patch("builtins.print"):
            self.remove.remove_link()
        self.assertTrue(os.path.lexists(mine))

    def test_on_windows_the_script_is_started_outside_the_job_that_ends_with_the_program(self):
        # The server's program ties every program it starts to a job that ends with it (server.py): the script that deletes
        # the folder once it has ended must break away from it, which the job allows (BREAKAWAY_OK, 0x800). Without
        # that, under Wine as on Windows, the script ended with the program and deleted nothing.
        started = []
        with mock.patch.object(self.remove, "WINDOWS", True), \
                mock.patch.object(self.remove.subprocess, "Popen", lambda *a, **k: started.append(k)), \
                mock.patch.object(self.remove.tempfile, "gettempdir", lambda: self._tmp.name), mock.patch("builtins.print"):
            self.remove.remove_folder(False)
        self.assertTrue(started[0]["creationflags"] & self.remove.CREATE_BREAKAWAY_FROM_JOB)
        with open(os.path.join(REPO, "host", "opendmtq_host", "server.py"), encoding="utf-8") as f:
            self.assertIn("LimitFlags = 0x2000 | 0x800", f.read())

    def test_on_windows_a_folder_with_korean_letters_reaches_the_script_whole(self):
        # DEP-142: cmd reads a script's lines in the console's code page, which a script started without a console cannot
        # change: a folder's name written into the file came out as another name, and a folder such as a Korean user's
        # stayed after the uninstall. The folder goes to the script in its environment, which cmd reads in Unicode; the
        # file itself is plain ASCII and names no folder.
        folder = "C:\\Users\\홍길동\\Open DMTQ"
        started = []
        with mock.patch.object(self.remove, "WINDOWS", True), mock.patch.object(self.remove, "ROOT", folder), \
                mock.patch.object(self.remove.os.path, "abspath", lambda p: p), \
                mock.patch.object(self.remove.subprocess, "Popen", lambda *a, **k: started.append((a, k))), \
                mock.patch.object(self.remove.tempfile, "gettempdir", lambda: self._tmp.name), mock.patch("builtins.print"):
            self.remove.remove_folder(False)
        args, kwargs = started[0]
        self.assertEqual(kwargs["env"]["OPENDMTQ_REMOVE"], folder)
        with open(args[0][2], "rb") as f:
            script = f.read()
        self.assertTrue(script.isascii())
        self.assertNotIn(folder.encode("utf-8"), script)

    def test_the_windows_script_waits_and_keeps_what_is_kept(self):
        whole = self.remove.remover_script(False)
        # The folder from the environment, the file plain ASCII.
        self.assertIn('set "D=%OPENDMTQ_REMOVE%"', whole)
        self.assertTrue(whole.isascii())
        self.assertIn('rd /s /q "%D%"', whole)
        # Two seconds between tries, two minutes at most, then the script itself.
        self.assertIn("ping -n 3 127.0.0.1 >nul", whole)
        self.assertIn("if %N% GEQ 60 goto done", whole)
        self.assertIn('del /f /q "%~f0"', whole)
        self.assertTrue(whole.endswith("\r\n"))
        kept = self.remove.remover_script(True)
        self.assertIn('if /i not "%%~nxi"=="data" rd /s /q "%%i"', kept)
        self.assertIn('if /i not "%%~nxi"==".env" del /f /q "%%i"', kept)
        self.assertNotIn('rd /s /q "%D%"', kept)


if __name__ == "__main__":
    unittest.main()
