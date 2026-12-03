"""Tests for the server's HTTPS certificate commands (cli/opendmtq_cli/https.py): what `https` says
of the certificate in use, how `https check`, `https use` and `https own` take the owner's files, hold them to the
server's own check and start the edge again, how up checks them again, and what doctor says of them. The check itself
(server/edge/check.php, PHP's openssl) and the edge's start (server/edge/start.sh) are stood in for by the sandbox, from
their answers on made-up certificates; tests/https/compose.sh runs both for real."""

import argparse
import contextlib
import io
import json
import os
import socket
import ssl
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from opendmtq_cli import app, checks, db, https

from .sandbox import REPO, Sandbox, check_answer
from .test_checks import install

# The address the made-up certificates are for, as .env names it with its port.
HOST = "play.example.org:8791"
ENV = f"PUBLIC_HOST={HOST}\nLISTEN_PORT=8791\n"

# What the real check answered on the made-up certificates of tests/site/https-make.php, read once from a run of
# server/edge/check.php in the server's image: each refusal as it gives it, the files named inside its container.
REFUSED = {
    "not_certificate": {"ok": False, "why": "not_certificate", "detail": "/opt/opendmtq-check/server.crt holds no PEM certificate"},
    "no_key": {"ok": False, "why": "no_key", "detail": "/opt/opendmtq-check/server.key holds no PEM key it can open"},
    "key_encrypted": {"ok": False, "why": "key_encrypted", "detail": "/opt/opendmtq-check/server.key holds no PEM key it can open"},
    "key_mismatch": {"ok": False, "why": "key_mismatch", "detail": "/opt/opendmtq-check/server.key is not the key of the "
                                                                   "certificate in /opt/opendmtq-check/server.crt"},
    "expired": {"ok": False, "why": "expired", "detail": "the certificate ended at 2026-11-26 05:57 UTC"},
    "not_yet": {"ok": False, "why": "not_yet", "detail": "the certificate begins at 2026-11-26 05:57 UTC"},
    "names": {"ok": False, "why": "names", "detail": "the certificate names DNS:another.example.org, not play.example.org"},
    "chain": {"ok": False, "why": "chain", "detail": "the chain does not end at the authority in /opt/opendmtq-check/ca.crt"},
}


# subprocess.run itself, before a sandbox stands in for every program: the made-up certificates are the test's own.
REAL_RUN = subprocess.run


def openssl(*args, cwd):
    """openssl run in a folder; skips the test on a PC without it."""
    try:
        r = REAL_RUN(["openssl", *args], cwd=cwd, capture_output=True, text=True)
    except FileNotFoundError:
        raise unittest.SkipTest("no openssl on this PC to make certificates")
    if r.returncode != 0:
        raise unittest.SkipTest(f"openssl could not make a certificate here: {r.stderr.strip()[:200]}")


def made(folder, name="play", days=60, names="DNS:play.example.org,IP:127.0.0.1", authority=None):
    """A made-up authority of the owner's ({authority or name}-ca.pem and its key) and a certificate it signed for names,
    valid days days ({name}.pem, {name}.key): paths (chain, key, ca)."""
    ca = authority or name
    if not os.path.isfile(os.path.join(folder, f"{ca}-ca.pem")):
        openssl("req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-keyout",
                f"{ca}-ca.key", "-out", f"{ca}-ca.pem", "-days", "365", "-subj", f"/CN=Home Test Authority {ca}/O=Made Up",
                "-addext", "basicConstraints=critical,CA:TRUE", "-addext", "keyUsage=critical,keyCertSign,cRLSign",
                cwd=folder)
    with open(os.path.join(folder, f"{name}.cnf"), "w") as f:
        f.write(f"subjectAltName={names}\nbasicConstraints=critical,CA:FALSE\nextendedKeyUsage=serverAuth\n"
                "keyUsage=critical,digitalSignature\n")
    openssl("req", "-new", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-keyout", f"{name}.key",
            "-out", f"{name}.csr", "-subj", "/CN=play.example.org/O=Made Up", cwd=folder)
    openssl("x509", "-req", "-in", f"{name}.csr", "-CA", f"{ca}-ca.pem", "-CAkey", f"{ca}-ca.key", "-CAcreateserial",
            "-days", str(days), "-out", f"{name}.pem", "-extfile", f"{name}.cnf", cwd=folder)
    return (os.path.join(folder, f"{name}.pem"), os.path.join(folder, f"{name}.key"), os.path.join(folder, f"{ca}-ca.pem"))


def own_certificates(sb):
    """The server's own authority and its certificate, as tools/opendmtq_tools/tls.py lays them out in data/https (a
    made-up pair of the same shape): ca.crt, serve/server.crt and server.key, public/ca.crt."""
    folder = tempfile.mkdtemp()
    try:
        chain, key, ca = made(folder, name="own", names="DNS:play.example.org,DNS:localhost,IP:127.0.0.1",
                              authority="own")
        for source, there in ((ca, "data/https/ca.crt"), (ca, "data/https/public/ca.crt"),
                              (chain, "data/https/serve/server.crt"), (key, "data/https/serve/server.key")):
            sb.write(there, Sandbox.read_file(source))
    finally:
        for name in os.listdir(folder):
            os.remove(os.path.join(folder, name))
        os.rmdir(folder)


def given(sb, *args, **kwargs):
    """The owner's files (made()), under the sandbox's folder: paths (chain, key, ca)."""
    folder = sb.path("given")
    os.makedirs(folder, exist_ok=True)
    return made(folder, *args, **kwargs)


def run(sb, name, **args):
    """One HTTPS command on the sandbox's copy: its exit status (a SystemExit's included)."""
    return sb.call(lambda a: app.run_https(name, a), **args)


def owner_files(sb):
    """The files in data/https/serve/owner, by name."""
    folder = sb.path("data/https/serve/owner")
    return sorted(os.listdir(folder)) if os.path.isdir(folder) else []


class ShowTest(unittest.TestCase):
    def test_the_servers_own_certificate_and_its_authority(self):
        # CLI-225: `https` with the server's own certificate, as the HTTPS group says it: the state, the certificate's
        # subject, issuer, names, fingerprint and end, and /ca.crt's authority with its fingerprint (before, it had no such
        # command: it stopped at the parser).
        with Sandbox(ENV) as sb:
            own_certificates(sb)
            self.assertEqual(run(sb, "https-show"), 0, sb.output())
            said = sb.output()
            self.assertIn("On, with this server's own certificate authority", said)
            self.assertIn("CN=play.example.org, O=Made Up", said)
            self.assertIn("Issued by", said)
            self.assertIn("CN=Home Test Authority own, O=Made Up", said)
            self.assertIn("play.example.org, localhost, 127.0.0.1", said)
            self.assertRegex(said, r"Fingerprint\s+SHA-256 ([0-9A-F]{2}:){31}[0-9A-F]{2}")
            self.assertRegex(said, r"Valid until\s+\d{4}-\d{2}-\d{2}")
            self.assertRegex(said, r"/ca\.crt hands out\s+This server's own authority: CN=Home Test Authority own")
            # Nothing ran: what the edge answers with is read from its files.
            self.assertEqual(sb.compose_calls, [])

    def test_the_owners_certificate_as_the_edge_says_it(self):
        # CLI-225: the owner's certificate the edge answers with (its edge-owner, the check's description), its authority
        # what /ca.crt hands out; a public one's, nothing; its end within 30 days said in the state.
        with Sandbox(ENV) as sb:
            own_certificates(sb)
            chain, key, ca = given(sb, days=60)
            sb.write("data/https/public/edge-owner", json.dumps(check_answer(
                {"cert": chain, "key": key, "ca": ca})))
            sb.write("data/https/public/owner-ca.crt", Sandbox.read_file(ca))
            self.assertEqual(run(sb, "https-show"), 0, sb.output())
            said = sb.output()
            self.assertIn("On, with the owner's certificate", said)
            self.assertNotIn("which ends on", said)
            self.assertIn("play.example.org, 127.0.0.1", said)
            self.assertIn("The owner's authority: CN=Home Test Authority play, O=Made Up, SHA-256 ", said)
        with Sandbox(ENV) as sb:
            chain, key, ca = given(sb, days=10)
            answer = check_answer({"cert": chain, "key": key})
            sb.write("data/https/public/edge-owner", json.dumps(answer))
            self.assertEqual(run(sb, "https-show"), 0, sb.output())
            said = sb.output()
            self.assertRegex(said, r"On, with the owner's certificate, which ends on \d{4}-\d{2}-\d{2}")
            self.assertIn("Nothing: a public authority signed it", said)

    def test_plain_http_and_nothing_yet(self):
        # CLI-225: an edge with no certificate it can use, and a copy before its first up.
        with Sandbox(ENV) as sb:
            sb.write("data/https/public/edge-plain", "")
            self.assertEqual(run(sb, "https-show"), 0)
            self.assertIn("Off: the server answers on plain HTTP alone (./opendmtq logs edge says why)", sb.output())
        with Sandbox(ENV) as sb:
            self.assertEqual(run(sb, "https-show"), 0)
            self.assertIn("Off: no certificate yet (./opendmtq up makes the server's own)", sb.output())

    def test_an_owners_certificate_the_edge_does_not_answer_with_says_why(self):
        # CLI-225: the owner's files in data/https/serve/owner while the edge answers with the server's own: why, by the
        # server's check run again on them (not marked: nothing written).
        with Sandbox(ENV) as sb:
            own_certificates(sb)
            chain, key, ca = given(sb)
            for source, name in ((chain, "server.crt"), (key, "server.key"), (ca, "ca.crt")):
                sb.write(f"data/https/serve/owner/{name}", Sandbox.read_file(source))
            sb.edge_check = lambda files, host: REFUSED["expired"]
            self.assertEqual(run(sb, "https-show"), 0, sb.output())
            self.assertIn("not in use: it has ended: the certificate ended at 2026-11-26 05:57 UTC", sb.output())
            self.assertEqual([c["mark"] for c in sb.edge_checks], [None])
            self.assertEqual(owner_files(sb), ["ca.crt", "server.crt", "server.key"])


class CheckTest(unittest.TestCase):
    def test_a_certificate_that_can_be_used_is_said_and_nothing_kept(self):
        # CLI-226: `https check CHAIN KEY --ca AUTHORITY` (POST /server/https/check's twin): the server's own check in its
        # image, this copy's server/edge read-only beside the files, held to PUBLIC_HOST, nothing marked; its answer in
        # the pages' sentence; the copies gone, nothing of the owner's in data/https/serve (before, it had no such command).
        with Sandbox(ENV) as sb:
            chain, key, ca = given(sb)
            # The files as the check sees them: the owner's bytes, the key and its folder the data owner's alone.
            seen = {}

            def check(files, host):
                seen.update({name: (Sandbox.read_file(path), stat.S_IMODE(os.stat(path).st_mode))
                             for name, path in files.items()})
                seen["folder"] = stat.S_IMODE(os.stat(os.path.dirname(files["key"])).st_mode)
                return check_answer(files)

            sb.edge_check = check
            self.assertEqual(run(sb, "https-check", chain=chain, key=key, ca=ca), 0, sb.output())
            self.assertEqual(seen["cert"], (Sandbox.read_file(chain), 0o644))
            self.assertEqual(seen["key"], (Sandbox.read_file(key), 0o600))
            self.assertEqual(seen["ca"], (Sandbox.read_file(ca), 0o644))
            self.assertEqual(seen["folder"], 0o700)
            self.assertRegex(sb.output(), r"This certificate can be used: CN=play\.example\.org, O=Made Up, issued by "
                                          r"CN=Home Test Authority play, O=Made Up, for play\.example\.org, 127\.0\.0\.1, "
                                          r"valid until \d{4}-\d{2}-\d{2}, SHA-256 ([0-9A-F]{2}:){31}[0-9A-F]{2}\.")
            (asked,) = sb.edge_checks
            args = asked["args"]
            self.assertEqual(args[:3], ("run", "--rm", "--no-deps"))
            self.assertIn(f"{os.path.join(sb.root, 'server', 'edge')}:/opt/opendmtq-edge:ro", args)
            self.assertEqual(args[args.index("--entrypoint") + 1:args.index("--entrypoint") + 4],
                             ("php", "server", "/opt/opendmtq-edge/check.php"))
            self.assertEqual(args[args.index("--host") + 1], HOST)
            self.assertEqual(args[args.index("--ca") + 1], "/opt/opendmtq-check/ca.crt")
            self.assertIsNone(asked["mark"])
            self.assertEqual(os.listdir(sb.path("data/https/serve")), [])
            # The server's image is built first where it is not there (a copy before its first up).
            self.assertIn(("build", "--quiet", "server"), [c for c in sb.compose_calls if c[0] == "build"])

    def test_every_refusal_has_its_words(self):
        # CLI-226: each reason the check gives (as it gave them on made-up certificates), in words naming the owner's
        # files as they were given; exit 1, nothing kept.
        words = {
            "not_certificate": "{chain} holds no certificate",
            "no_key": "{key} holds no private key",
            "key_encrypted": "the key in {key} is encrypted, and the server's HTTPS takes a key without a password",
            "key_mismatch": "{key} is not the key of the certificate in {chain}",
            "expired": "it has ended: the certificate ended at 2026-11-26 05:57 UTC",
            "not_yet": "it is not valid yet: the certificate begins at 2026-11-26 05:57 UTC",
            "names": "its names do not cover the server's address, play.example.org (it names another.example.org)",
            "chain": "the chain in {chain} does not end at the authority in {ca}",
        }
        for why, sentence in words.items():
            with self.subTest(why=why), Sandbox(ENV) as sb:
                chain, key, ca = given(sb)
                sb.edge_check = lambda files, host, why=why: dict(REFUSED[why])
                self.assertEqual(run(sb, "https-check", chain=chain, key=key, ca=ca), 1)
                self.assertIn("This certificate cannot be used: " + sentence.format(chain=chain, key=key, ca=ca) + ".",
                              sb.output())
                self.assertEqual(os.listdir(sb.path("data/https/serve")), [])
        # Without the owner's authority: one the server trusts, or --ca.
        answer = {"ok": False, "why": "chain", "detail": "the chain does not end at an authority this system trusts (give "
                                                         "the owner's own with --ca)"}
        self.assertEqual(https.refusal_words(answer, {"cert": "c.pem", "key": "k.pem"}, HOST),
                         "the chain in c.pem does not end at an authority the server trusts (an authority of the owner's "
                         "is given with --ca)")
        # An authority that holds no certificate is named as the authority.
        self.assertEqual(https.refusal_words({"why": "not_certificate", "detail": "/x/.owner-new/ca.crt holds no PEM "
                                              "certificate"}, {"cert": "c.pem", "key": "k.pem", "ca": "a.pem"}, HOST),
                         "a.pem holds no certificate")

    def test_files_that_cannot_be_taken_are_said_before_anything_runs(self):
        # CLI-226: a file that is not there, and one larger than a certificate's file can be.
        with Sandbox(ENV) as sb:
            chain, key, ca = given(sb)
            self.assertEqual(run(sb, "https-check", chain=sb.path("none.pem"), key=key, ca=None), 1)
            self.assertIn(f"cannot read the certificate chain {sb.path('none.pem')}", sb.output())
            big = sb.write("big.pem", b"x" * (https.PEM_MAX + 1))
            self.assertEqual(run(sb, "https-check", chain=chain, key=big, ca=None), 1)
            self.assertIn(f"{big} is larger than a certificate file can be (256 KB)", sb.output())
            self.assertEqual(sb.edge_checks, [])
        with Sandbox("") as sb:
            chain, key, ca = given(sb)
            self.assertEqual(run(sb, "https-check", chain=chain, key=key, ca=None), 1)
            self.assertIn("this server is not set up yet: run ./opendmtq setup first", sb.output())


class UseTest(unittest.TestCase):
    def test_a_certificate_is_checked_put_in_place_and_answered_with(self):
        # CLI-227: `https use CHAIN KEY --ca AUTHORITY`: checked and marked, in data/https/serve/owner (the key and its
        # folder the data owner's alone), the edge started again, and its start answers with it (edge-owner, and
        # /ca.crt's owner-ca.crt); the server and the admin pages left running (before, it had no such command).
        with Sandbox(ENV) as sb:
            own_certificates(sb)
            sb.state = "running"
            chain, key, ca = given(sb)
            self.assertEqual(run(sb, "https-use", chain=chain, key=key, ca=ca), 0, sb.output())
            self.assertEqual(owner_files(sb), ["ca.crt", "owner.json", "owner.ok", "server.crt", "server.key"])
            self.assertEqual(sb.read("data/https/serve/owner/server.key"), Sandbox.read_file(key))
            self.assertEqual(stat.S_IMODE(os.stat(sb.path("data/https/serve/owner/server.key")).st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(os.stat(sb.path("data/https/serve/owner")).st_mode), 0o700)
            self.assertEqual(sb.edge_checks[0]["mark"], sb.path("data/https/serve/.owner-new"))
            self.assertIn(("up", "-d", "--no-deps", "--force-recreate", "edge"), sb.compose_calls)
            self.assertEqual(sb.edge_starts, 1)
            self.assertEqual(sb.read("data/https/public/owner-ca.crt"), Sandbox.read_file(ca))
            self.assertEqual(https.state_of(sb.data)["state"], "owner")
            self.assertIn("HTTPS answers with the owner's certificate now; /ca.crt hands out the owner's authority.",
                          sb.output())
            self.assertEqual(sorted(os.listdir(sb.path("data/https/serve"))), ["owner", "server.crt", "server.key"])

    def test_another_certificate_takes_the_place_of_the_one_before(self):
        # CLI-227: a public one's chain after one of the owner's authority: no ca.crt left beside it, /ca.crt hands out
        # nothing.
        with Sandbox(ENV) as sb:
            own_certificates(sb)
            sb.state = "running"
            chain, key, ca = given(sb)
            self.assertEqual(run(sb, "https-use", chain=chain, key=key, ca=ca), 0, sb.output())
            chain2, key2, _ = given(sb, name="public", days=90)
            self.assertEqual(run(sb, "https-use", chain=chain2, key=key2, ca=None), 0, sb.output())
            self.assertEqual(owner_files(sb), ["owner.json", "owner.ok", "server.crt", "server.key"])
            self.assertEqual(sb.read("data/https/serve/owner/server.crt"), Sandbox.read_file(chain2))
            self.assertFalse(os.path.exists(sb.path("data/https/public/owner-ca.crt")))
            self.assertEqual(https.state_of(sb.data)["authority"], "public")
            self.assertIn("/ca.crt hands out nothing: a public authority signed it.", sb.output())

    def test_a_refused_certificate_changes_nothing(self):
        # CLI-227: a key that is not the certificate's: refused in words, the owner's certificate in use as it was, the
        # edge not started again.
        with Sandbox(ENV) as sb:
            own_certificates(sb)
            sb.state = "running"
            chain, key, ca = given(sb)
            self.assertEqual(run(sb, "https-use", chain=chain, key=key, ca=ca), 0, sb.output())
            before = {name: sb.read(f"data/https/serve/owner/{name}") for name in owner_files(sb)}
            starts = sb.edge_starts
            sb.edge_check = lambda files, host: dict(REFUSED["key_mismatch"])
            other_chain, other_key, _ = given(sb, name="other")
            self.assertEqual(run(sb, "https-use", chain=other_chain, key=key, ca=ca), 1)
            self.assertIn(f"This certificate cannot be used: {key} is not the key of the certificate in {other_chain}. "
                          "Nothing changed: HTTPS answers as before.", sb.output())
            self.assertEqual({name: sb.read(f"data/https/serve/owner/{name}") for name in owner_files(sb)}, before)
            self.assertEqual(sb.edge_starts, starts)
            self.assertEqual(sorted(os.listdir(sb.path("data/https/serve"))), ["owner", "server.crt", "server.key"])

    def test_a_certificate_the_edge_does_not_take_is_taken_back(self):
        # CLI-227: the check passed it and nginx refused it at the edge's start: the folder as it was (none here), the
        # edge started again with the server's own, nginx's words said; exit 1.
        with Sandbox(ENV) as sb:
            own_certificates(sb)
            sb.state = "running"
            sb.edge_refuses_owner = True
            chain, key, ca = given(sb)
            self.assertEqual(run(sb, "https-use", chain=chain, key=key, ca=ca), 1)
            self.assertIn('The edge did not take it: SSL_CTX_use_PrivateKey("/etc/opendmtq/https/owner/server.key") '
                          "failed. Nothing changed: HTTPS answers as before.", sb.output())
            self.assertEqual(owner_files(sb), [])
            self.assertEqual(sb.edge_starts, 2)
            self.assertEqual(https.state_of(sb.data)["state"], "own")

    def test_a_stopped_server_answers_with_it_from_its_next_start(self):
        # CLI-227: the edge not running: checked and in place, nothing started.
        with Sandbox(ENV) as sb:
            own_certificates(sb)
            sb.edge = "exited"
            chain, key, ca = given(sb)
            self.assertEqual(run(sb, "https-use", chain=chain, key=key, ca=ca), 0, sb.output())
            self.assertIn("In place: the server answers HTTPS with it from its next start (./opendmtq up).", sb.output())
            self.assertEqual(owner_files(sb), ["ca.crt", "owner.json", "owner.ok", "server.crt", "server.key"])
            self.assertEqual(sb.edge_starts, 0)


class OwnTest(unittest.TestCase):
    def test_back_to_the_servers_own(self):
        # CLI-228: `https own`: the owner's folder gone (its key with it), the server's own made where it has to be, the
        # edge started again with it, /ca.crt's authority and its fingerprint said (before, it had no such command).
        with Sandbox(ENV) as sb:
            own_certificates(sb)
            sb.state = "running"
            chain, key, ca = given(sb)
            self.assertEqual(run(sb, "https-use", chain=chain, key=key, ca=ca), 0, sb.output())
            self.assertEqual(run(sb, "https-own"), 0, sb.output())
            self.assertEqual(owner_files(sb), [])
            self.assertFalse(os.path.exists(sb.path("data/https/serve/.owner-old")))
            self.assertEqual(https.state_of(sb.data)["state"], "own")
            self.assertIn(("tls", ("--host", HOST, "--dir", "/data/https")), [(m, a) for m, a, _ in sb.tool_calls])
            self.assertEqual(sb.edge_starts, 2)
            self.assertRegex(sb.output(), r"HTTPS answers with the server's own certificate again; /ca\.crt hands out its "
                                          r"authority, SHA-256 ([0-9A-F]{2}:){31}[0-9A-F]{2}\.")

    def test_nothing_of_the_owners_starts_nothing(self):
        # CLI-228: already the server's own: said, nothing run.
        with Sandbox(ENV) as sb:
            own_certificates(sb)
            self.assertEqual(run(sb, "https-own"), 0)
            self.assertIn("HTTPS answers with the server's own certificate already.", sb.output())
            self.assertEqual((sb.compose_calls, sb.tool_calls), ([], []))


def game_data(sb):
    """The files up needs before it starts anything (test_commands' own)."""
    sb.write("data/content/web/patch/phone_new/1.003.005/android/patch_new.csv.lz4", b"")
    sb.write("data/apk/base/client.apk", b"apk")


class UpTest(unittest.TestCase):
    def up(self, sb):
        with mock.patch.object(app.time, "sleep"):
            return sb.call(app.cmd_up, no_firewall=True)

    def test_up_holds_the_owners_certificate_to_its_check_again(self):
        # CLI-229: up with the owner's certificate in use, which has ended since: its check again (marked), refused, its
        # mark gone, said, and the edge started again on the server's own (before, it never looked at it again: the edge
        # would have kept answering with an ended certificate, and with one changed by hand never again).
        with Sandbox(ENV + "ADMIN_PASSWORD=x\n") as sb:
            game_data(sb)
            own_certificates(sb)
            sb.state = "running"
            chain, key, ca = given(sb)
            self.assertEqual(run(sb, "https-use", chain=chain, key=key, ca=ca), 0, sb.output())
            starts = sb.edge_starts
            sb.edge_check = lambda files, host: dict(REFUSED["expired"])
            self.assertEqual(self.up(sb), 0, sb.output())
            self.assertEqual(sb.edge_checks[-1]["mark"], sb.path("data/https/serve/owner"))
            self.assertIn(f"the owner's certificate in {sb.path('data/https/serve/owner')} cannot be used: it has ended: "
                          "the certificate ended at 2026-11-26 05:57 UTC; HTTPS answers with the server's own", sb.output())
            self.assertNotIn("owner.ok", owner_files(sb))
            self.assertEqual(sb.edge_starts, starts + 1)
            self.assertEqual(https.state_of(sb.data)["state"], "own")

    def test_up_leaves_an_edge_that_answers_as_it_should(self):
        # CLI-229: the same certificate passing again: the edge not started again for it; the HTTPS line names it.
        with Sandbox(ENV + "ADMIN_PASSWORD=x\n") as sb:
            game_data(sb)
            own_certificates(sb)
            sb.state = "running"
            chain, key, ca = given(sb)
            self.assertEqual(run(sb, "https-use", chain=chain, key=key, ca=ca), 0, sb.output())
            starts = sb.edge_starts
            self.assertEqual(self.up(sb), 0, sb.output())
            self.assertEqual(sb.edge_starts, starts)
            self.assertIn("owner.ok", owner_files(sb))
            self.assertRegex(sb.output(), r"HTTPS on the same port: https://play\.example\.org:8791/ \(the owner's "
                                          r"certificate: CN=play\.example\.org, O=Made Up, valid until \d{4}-\d{2}-\d{2}\)")

    def test_files_changed_since_their_check_are_checked_before_the_edge_answers_with_them(self):
        # CLI-229: the owner's chain put there by hand after its check: the edge goes by the mark (start.sh), so up checks
        # them again and the edge starts again with them.
        with Sandbox(ENV + "ADMIN_PASSWORD=x\n") as sb:
            game_data(sb)
            own_certificates(sb)
            sb.state = "running"
            chain, key, ca = given(sb)
            self.assertEqual(run(sb, "https-use", chain=chain, key=key, ca=ca), 0, sb.output())
            renewed, renewed_key, _ = given(sb, name="renewed", authority="play")
            sb.write("data/https/serve/owner/server.crt", Sandbox.read_file(renewed))
            sb.write("data/https/serve/owner/server.key", Sandbox.read_file(renewed_key))
            starts = sb.edge_starts
            self.assertEqual(self.up(sb), 0, sb.output())
            self.assertEqual(sb.edge_starts, starts + 1)
            self.assertEqual(https.edge_owner(sb.data)["fingerprint"],
                             db.certificate(renewed)["fingerprint"])

    def test_a_restart_checks_it_for_the_address_as_it_is_now(self):
        # CLI-229: restart_server (a new address, a new name) checks it again before every part starts again.
        with Sandbox(ENV + "ADMIN_PASSWORD=x\n") as sb:
            game_data(sb)
            own_certificates(sb)
            sb.state = "running"
            chain, key, ca = given(sb)
            self.assertEqual(run(sb, "https-use", chain=chain, key=key, ca=ca), 0, sb.output())
            sb.edge_check = lambda files, host: dict(REFUSED["names"])
            checks_before = len(sb.edge_checks)
            with mock.patch.object(app.time, "sleep"):
                app.restart_server()
            self.assertEqual(len(sb.edge_checks), checks_before + 1)
            self.assertEqual(https.state_of(sb.data)["state"], "own")
            self.assertIn("its names do not cover the server's address", sb.output())


class Door(threading.Thread):
    """An HTTPS door on this PC's loopback with a made-up certificate, answering the health page as the edge does."""

    def __init__(self, chain, key):
        super().__init__(daemon=True)
        self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.context.load_cert_chain(chain, key)
        self.listener = socket.socket()
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen(4)
        self.port = self.listener.getsockname()[1]

    def run(self):
        while True:
            try:
                raw, _ = self.listener.accept()
            except OSError:
                return
            try:
                with self.context.wrap_socket(raw, server_side=True) as tls:
                    tls.recv(1024)
                    tls.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok")
            except (OSError, ssl.SSLError):
                # A client that refused the certificate: the next one.
                continue

    def close(self):
        self.listener.close()


class DoctorTest(unittest.TestCase):
    def door(self, chain, key):
        door = Door(chain, key)
        door.start()
        self.addCleanup(door.close)
        return door

    def test_the_owners_certificate_is_held_to_the_owners_authority(self):
        # CLI-230: doctor's HTTPS check while the edge answers with the owner's certificate: verified by the owner's
        # authority (the one /ca.crt hands out then), not the server's own (before: "no HTTPS certificate yet", or a
        # certificate that does not fit, for an owner's that works); one that does not fit said as the owner's.
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        data = os.path.join(tmp.name, "data")
        os.makedirs(os.path.join(data, "https", "public"))
        chain, key, ca = made(tmp.name)
        door = self.door(chain, key)
        env_file = os.path.join(tmp.name, ".env")
        with open(env_file, "w") as f:
            f.write(f"PUBLIC_HOST={HOST}\nLISTEN_PORT={door.port}\n")
        with open(os.path.join(data, "https", "public", "edge-owner"), "w") as f:
            json.dump(check_answer({"cert": chain, "key": key, "ca": ca}), f)
        with open(os.path.join(data, "https", "public", "owner-ca.crt"), "wb") as f:
            f.write(Sandbox.read_file(ca))
        with mock.patch.multiple(checks, DATA=data, ENV_FILE=env_file):
            self.assertIsNone(checks.https_problem(HOST))
            # Another authority's in its place: the owner's certificate does not fit, and its own way out is named.
            other = made(tmp.name, name="stranger")[2]
            with open(os.path.join(data, "https", "public", "owner-ca.crt"), "wb") as f:
                f.write(Sandbox.read_file(other))
            problem = checks.https_problem(HOST)
            self.assertIn("HTTPS presents the owner's certificate, which does not fit play.example.org", problem)
            self.assertIn("./opendmtq https use takes another, ./opendmtq https own goes back to the server's own", problem)

    def test_doctor_says_the_owners_certificate_and_its_end_ahead(self):
        # CLI-230: doctor's lines for the owner's certificate: what it is, what /ca.crt hands out with its fingerprint,
        # and its end within 30 days (said, not a failure: its renewal is the owner's).
        with Sandbox("PUBLIC_HOST=192.168.0.10:8791\nLISTEN_PORT=8791\n") as sb:
            install(sb)
            chain, key, ca = given(sb, days=12, names="DNS:play.example.org,IP:192.168.0.10")
            sb.write("data/https/public/edge-owner", json.dumps(check_answer({"cert": chain, "key": key, "ca": ca})))
            sb.write("data/https/public/owner-ca.crt", Sandbox.read_file(ca))
            self.assertEqual(checks.doctor(), 0, sb.output())
            said = sb.output()
            self.assertIn("HTTPS on the same port: https://192.168.0.10:8791/ (the owner's certificate: "
                          "CN=play.example.org, O=Made Up", said)
            self.assertRegex(said, r"/ca\.crt hands out the owner's authority; its SHA-256 fingerprint: "
                                   r"([0-9A-F]{2}:){31}[0-9A-F]{2}")
            self.assertRegex(said, r"the owner's certificate the server answers HTTPS with ends on \d{4}-\d{2}-\d{2}, in "
                                   r"1[12] days: \./opendmtq https use takes the new one")
            self.assertNotIn("own certificate; a phone", said)


class HostProgramTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # The host program as its own Python finds it.
        sys.path.insert(0, os.path.join(REPO, "host"))
        from opendmtq_host import cli
        cls.cli = cli

    def main(self, argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch("os.geteuid", return_value=1000, create=True):
            try:
                code = self.cli.main(argv)
            except SystemExit as e:
                code = e.code
        return code, out.getvalue()

    def test_a_host_install_answers_on_plain_http_alone(self):
        # CLI-231: the host program and the Windows bundle's take the same commands: `https` says the install answers
        # on plain HTTP alone, as the HTTPS group does there; check, use and own say there is no HTTPS door for a
        # certificate, exit 1, nothing run (before, it had no such command).
        code, said = self.main(["https"])
        self.assertEqual(code, 0, said)
        self.assertIn("This install answers on plain HTTP alone", said)
        for argv in (["https", "check", "c.pem", "k.pem"], ["https", "use", "c.pem", "k.pem", "--ca", "a.pem"],
                     ["https", "own"]):
            with self.subTest(argv=argv):
                with mock.patch("subprocess.run", side_effect=AssertionError("nothing runs")):
                    code, said = self.main(argv)
                self.assertEqual(code, 1, said)
                self.assertIn("This install answers on plain HTTP alone: it has no HTTPS door for a certificate.", said)

    def test_the_docker_command_line_takes_them(self):
        # CLI-231: Docker Compose's ./opendmtq parses each with its files and --ca, and runs it on this copy.
        for argv, name in ((["https"], "https-show"), (["https", "check", "c.pem", "k.pem"], "https-check"),
                           (["https", "use", "c.pem", "k.pem", "--ca", "a.pem"], "https-use"), (["https", "own"], "https-own")):
            with self.subTest(argv=argv), mock.patch.object(app, "require"), mock.patch.object(app, "run_https", return_value=0) as ran:
                self.assertEqual(app.main(argv), 0)
                self.assertEqual(ran.call_args.args[0], name)
                if name == "https-use":
                    a = ran.call_args.args[1]
                    self.assertEqual((a.chain, a.key, a.ca), ("c.pem", "k.pem", "a.pem"))


if __name__ == "__main__":
    unittest.main()
