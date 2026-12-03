"""Tests for what is done to the sign-in services: by the Sign-in page's steps and buttons, by the Accounts page's links and by
the admin pages' own sign-in (tools/opendmtq_tools/admin/signin_work.py, signin_forms.py, accounts.py, auth.py), and for the
names the page, the API and the command line say it in (tools/opendmtq_tools/signin/owner.py). The service is the one
test_signin_providers.py makes, which answers as Keycloak does; a directory's answers are made up here, as real ones are asked
by tests/signin/run.sh.

Flask is installed in the tools image only; outside it these tests are skipped (CI runs them there).
"""

import html
import importlib.util
import io
import json
import re
import ssl
import tempfile
import threading
import time
import unittest
import urllib.parse
from unittest import mock

from opendmtq_tools.signin import handoff, ldap, links, owner, presets, providers
from opendmtq_tools.signin.errors import BadFields, SignInError
from opendmtq_tools.signin.mapping import Person

HAVE_FLASK = importlib.util.find_spec("flask") is not None
if HAVE_FLASK:
    from opendmtq_tools import admin
    from opendmtq_tools.admin import signin_forms
    from tests import made_directory, test_admin, test_signin, test_signin_providers

PAGE = "/opendmtq/admin/signin"
ACCOUNTS = "/opendmtq/admin/accounts"
# What the page's script sends with a form it waits for.
SCRIPT = {"X-Requested-With": "fetch"}


class Names(unittest.TestCase):
    """The owner's names, made into a provider's fields and back."""

    class Kept:
        """A provider as its row has it, made of its fields."""

        def __init__(self, fields, preset):
            whole = providers.whole_fields(fields["kind"], fields)
            self.kind, self.preset, self.on = fields["kind"], preset, whole["on"]
            self.name, self.doors, self.settings = whole["name"], whole["doors"], whole["settings"]
            self.rules, self.make_accounts = whole["rules"], whole["make_accounts"]

    def test_every_preset_goes_there_and_back(self):
        answers = {"address": "https://id.example.com", "realm": "main", "tenant": "4f2c", "application": "opendmtq", "issuer": "https://id.example.com"}
        for preset in presets.PRESETS:
            given = {"preset": preset["id"], "name": "Ours", "doors": ["site"], "who": "groups", "groups": ["A", "B"], "admin_groups": ["C"],
                     **{a["name"]: answers[a["name"]] for a in preset["ask"]}}
            given.update({"client_id": "x"} if preset["kind"] == "oidc" else {"address": "dc1.example.com"})
            with self.subTest(preset["id"]):
                back = owner.given_of(self.Kept(owner.fields(given), preset["id"]))
                # What was said, and what the preset fills in beside it, make the same provider again.
                for name, value in given.items():
                    if name != "address":
                        self.assertEqual(back[name], value, name)
                again = owner.given_of(self.Kept(owner.fields({k: v for k, v in back.items() if k in given or v not in ("", [])}), preset["id"]))
                self.assertEqual(again, back)

    def test_who_may_sign_in(self):
        refuse, admins = {"default": "refuse"}, {"group": "A", "role": "admin"}
        for given, make, rules in [
                ({"who": "all"}, True, {"rules": [], "default": "player"}),
                ({"who": "all", "admin_groups": ["A"]}, True, {"rules": [admins], "default": "player"}),
                ({"who": "groups", "groups": "B, C ,,B", "admin_groups": ["A"]}, True,
                 {"rules": [admins, {"group": "B", "role": "player"}, {"group": "C", "role": "player"}], **refuse}),
                ({"who": "domain", "domain": " Example.COM "}, True, {"rules": [{"claim": "hd", "has": "example.com", "role": "player"}], **refuse}),
                ({"who": "linked"}, False, {"rules": [], "default": "player"})]:
            with self.subTest(str(given)):
                self.assertEqual(owner.people(given), {"make_accounts": make, "rules": rules})
        for given, name in [({"who": "groups"}, "groups"), ({"who": "domain"}, "domain"), ({"who": "some"}, "who")]:
            with self.subTest(str(given)), self.assertRaises(BadFields) as stopped:
                owner.people(given)
            self.assertIn(name, stopped.exception.fields)

    def test_a_setting_left_empty_is_the_presets(self):
        kept = self.Kept(owner.fields({"preset": "ad", "address": "dc1.example.com", "filter": "(cn={login})", "group_lookup": "search"}), "ad")
        self.assertEqual((kept.settings["filter"], kept.settings["groups"]), ("(cn={login})", "search"))
        out = owner.fields({"filter": "", "group_lookup": ""}, kept)
        self.assertEqual(out["settings"], {"filter": presets.preset("ad")["fills"]["filter"], "groups": "chain"})
        # What is not named stays out of the change: nothing of the service's people or places is set by it.
        self.assertEqual(set(out), {"settings"})

    def test_one_part_of_an_address_changes(self):
        kept = self.Kept(owner.fields({"preset": "keycloak", "address": "https://id.example.com", "realm": "main", "client_id": "x"}), "keycloak")
        self.assertEqual(owner.fields({"realm": "studio"}, kept)["settings"], {"issuer": "https://id.example.com/realms/studio"})

    def test_what_is_of_the_other_kind_is_said(self):
        with self.assertRaises(BadFields) as stopped:
            owner.fields({"preset": "keycloak", "address": "https://id.example.com", "realm": "main", "bind_dn": "cn=x", "bind_password": "y"})
        self.assertEqual(stopped.exception.fields, {"bind_dn": "other_kind", "bind_password": "other_kind"})

    def test_a_field_is_called_what_the_owner_called_it(self):
        bad = {"settings.issuer": "not_https", "settings.groups": "unknown", "secrets.client_secret": "missing", "rules.rules.1.group": "missing", "name": "taken"}
        self.assertEqual(owner.named(bad, "keycloak"), {"address": "not_https", "group_lookup": "unknown", "client_secret": "missing", "groups": "missing", "name": "taken"})
        self.assertEqual(owner.named({"settings.issuer": "not_https"}, "oidc"), {"issuer": "not_https"})
        self.assertEqual(owner.named({"settings.urls": "not_address"}, "ad"), {"address": "not_address"})


@unittest.skipUnless(HAVE_FLASK, "Flask is not installed here")
class OnAServer(unittest.TestCase):
    """The admin pages on a new server, and a service that answers as Keycloak does."""

    @classmethod
    def setUpClass(cls):
        if not test_signin_providers.HAVE:
            raise unittest.SkipTest("the sign-in libraries are not installed here")
        test_signin_providers.setUpModule()

    def setUp(self):
        self.install = test_admin.Install()
        self.install.__enter__()
        self.addCleanup(self.install.__exit__)
        self.service = test_signin_providers.Lying()
        self.addCleanup(self.service.server_close)
        threading.Thread(target=self.service.serve_forever, daemon=True).start()
        self.addCleanup(self.service.shutdown)
        self.address = self.service.issuer[:-len("/realms/main")]
        self.install.sign_in()

    def post(self, data, path=PAGE, script=False, **more):
        """A form of a page sent, with its token."""
        with self.install.client.session_transaction("/opendmtq/admin/") as session:
            data = {"csrf": session["csrf"], **data}
        return self.install.client.post(path, data=data, headers=SCRIPT if script else {}, **more)

    def page(self, path=PAGE):
        return self.install.client.get(path).get_data(as_text=True)

    def kept(self):
        """The services as the database has them."""
        with admin.core.db() as con:
            return providers.listed(con)

    def steps(self, **more):
        """What the steps that add this service send."""
        return {"action": "add", "preset": "keycloak", "keycloak_address": self.address, "keycloak_realm": "main", "client_id": "opendmtq",
                "client_secret": "s3cret", "scopes": "", "claim_login": "", "claim_groups": "", "who": "all", "door": ["site", "launcher"], "name": "Keycloak", **more}

    def added(self, **more):
        """The service kept and in use."""
        self.assertEqual(self.post(self.steps(**more)).status_code, 302)
        return self.kept()[-1]

    @staticmethod
    def wrong(page):
        """What is not right in a form of the steps, as the page hands it to its script: (the form, the field, the words)."""
        m = re.search(r'<div id="sign-in-wrong" data-region data-wrong hidden(?: data-form="([^"]*)" data-field="([^"]*)" data-words="([^"]*)")?>', page)
        return m.group(1), m.group(2), html.unescape(m.group(3) or "")


class Steps(OnAServer):
    def test_a_service_is_added_step_by_step(self):
        # The check passes: every line of it, and the service is kept on its way, off and not finished.
        page = self.post(self.steps(step="check"), script=True, follow_redirects=True).get_data(as_text=True)
        self.assertIn('id="add-check" data-region data-ok="1"', page)
        one, = self.kept()
        self.assertEqual((one.never_on, one.on, one.name), (True, False, "Keycloak"))
        self.assertRegex(page, rf'<span id="add-draft" data-region data-draft><input type="hidden" name="service" value="{one.id}" data-answers="')
        # With its address as it was understood, for the fields it was typed into.
        answers = json.loads(html.unescape(re.search(r'data-answers="([^"]*)"', page).group(1)))
        self.assertEqual(answers, {"keycloak_address": self.address, "keycloak_realm": "main"})
        # Nobody else sees it: the sign-in pages are as they were.
        self.assertNotIn("way-button", self.install.client.application.test_client().get("/opendmtq/admin/login").get_data(as_text=True))
        # A trial sign-in with what the last step holds now, in a window of its own.
        away = self.post(self.steps(step="try", service=one.id, who="groups", groups="players"))
        self.assertEqual(away.status_code, 303)
        self.assertRegex(away.headers["Location"], r"/opendmtq/sso/open\?lang=en#[\w-]{20,}$")
        self.assertEqual(owner.given_of(self.kept()[0])["groups"], ["players"])
        # Turned on: the same one, no second; the script loads the page anew, which says so.
        done = self.post(self.steps(service=one.id, door=["admin", "site"], admins="ops"), script=True)
        self.assertEqual(done.get_data(as_text=True), f'<p data-load="{PAGE}"></p>')
        one, = self.kept()
        self.assertTrue(one.on)
        self.assertEqual((one.doors, owner.given_of(one)["admin_groups"]), (["admin", "site"], ["ops"]))
        page = self.page()
        self.assertIn("People can now sign in with Keycloak.", page)
        self.assertIn("data-sheet=\"sheet-%s\"" % one.id, page)
        # Once in the record of changes, whatever the steps kept on their way.
        with admin.core.db() as con:
            self.assertEqual([r[0] for r in con.execute("SELECT what FROM AuditLog WHERE what LIKE 'signin_page:%'")], ["signin_page:add"])

    def test_steps_that_were_closed_go_on_from_there(self):
        self.post(self.steps(step="check"), script=True)
        one, = self.kept()
        self.page()
        page = self.page()
        # Its tile says so, with the way on and the way out; nothing asks for it on the steps that add another.
        tile = re.search(rf'<article class="set-tile" id="way-{one.id}"[\s\S]*?</article>', page).group(0)
        self.assertIn("Not finished", tile)
        self.assertIn('value="remove"', tile)
        self.assertNotIn("tile-more", tile)
        self.assertIn('<span id="add-draft" data-region data-draft></span>', page)
        # Its steps have what was typed, but the secret, which they leave as it is.
        sheet = page[page.index(f'id="sheet-{one.id}"'):]
        self.assertIn(f'value="{self.address}"', sheet)
        self.assertNotIn("s3cret", page)
        self.assertEqual(self.post(self.steps(service=one.id, of="service", client_secret="", step="check"), script=True).status_code, 302)
        self.assertIn(f'id="w-{one.id}-check" data-region data-ok="1"', self.page())
        self.post(self.steps(service=one.id, of="service", client_secret=""))
        self.assertTrue(self.kept()[0].on)
        with admin.core.db() as con:
            self.assertEqual(self.kept()[0].secret(con, "client_secret"), "s3cret")

    def test_a_return_address_of_its_own(self):
        def shown():
            """The end of the address each card of the steps that add one shows, which is the one its form sends."""
            found = re.findall(r'/callback/([a-z0-9-]+)</code>(?:(?!</code>)[\s\S])*?name="([a-z]+)_key" value="([^"]+)"', self.page().replace("<wbr>", ""))
            self.assertEqual([end for end, _, _ in found], [sent for _, _, sent in found])
            return {card: end for end, card, _ in found}
        # Every card shows the address its service would have, and sends its end with the rest.
        self.assertEqual(shown(), {p["id"]: p["id"] for p in presets.PRESETS if p["kind"] == "oidc"})
        self.post(self.steps(step="check", keycloak_key="keycloak"), script=True)
        # The steps on their way keep theirs; looked at anew, another of it has the next.
        self.assertEqual(shown()["keycloak"], "keycloak")
        self.assertEqual(shown()["keycloak"], "keycloak-2")
        one, = self.kept()
        self.post(self.steps(service=one.id, keycloak_key="keycloak"))
        self.assertEqual([p.key for p in self.kept()], ["keycloak"])
        self.assertEqual(self.page().replace("<wbr>", "").count("/opendmtq/sso/callback/keycloak</code>"), 2)
        # Two windows with these steps at once: the second is told that its address is another's now, and nothing is kept.
        self.post(self.steps(name="Second", keycloak_key="keycloak"), script=True)
        self.assertEqual(self.wrong(self.page()), ("add-form", "keycloak_key", "Another service took this address meanwhile. Open these steps again for the next one."))
        self.post(self.steps(name="Second", keycloak_key="keycloak-2"), script=True)
        self.assertEqual([p.key for p in self.kept()], ["keycloak", "keycloak-2"])

    def test_another_card_chosen_after_the_check(self):
        self.post(self.steps(step="check"), script=True)
        first, = self.kept()
        # The issuer's own card now: another service, and the one kept before is gone.
        self.post({**self.steps(service=first.id, preset="oidc", name="Ours"), "oidc_issuer": self.service.issuer})
        one, = self.kept()
        self.assertEqual((one.preset, one.on, one.settings["issuer"]), ("oidc", True, self.service.issuer))
        self.assertNotEqual(one.id, first.id)

    def test_what_is_not_right_is_said_beside_its_field(self):
        self.added()
        for data, want in [
                # An address on the internet without encryption: back at the step that asks for it.
                ({"step": "check", "keycloak_address": "http://id.example.com"}, ("add-form", "keycloak_address", "An address on the internet starts with https://.")),
                ({"step": "check", "scopes": "profile"}, ("add-form", "scopes", "The scopes have to include openid.")),
                ({"name": "keycloak"}, ("add-form", "name", "Another sign-in service has this name.")),
                ({"name": "Second", "who": "groups", "groups": " , "}, ("add-form", "groups", "This is empty."))]:
            with self.subTest(str(data)):
                page = self.post(self.steps(**data), script=True, follow_redirects=True).get_data(as_text=True)
                self.assertEqual(self.wrong(page), want)
                self.assertEqual(len(self.kept()), 1)
        # Said once; and without its script the page says which field it is.
        self.assertEqual(self.wrong(self.page()), (None, None, ""))
        self.assertIn("Name on the sign-in pages: Another sign-in service has this name.",
                      html.unescape(self.post(self.steps(name="keycloak"), follow_redirects=True).get_data(as_text=True)))

    def test_what_a_check_found_is_no_cookie(self):
        # SSO-128: a person in hundreds of groups, and group names that many groups have: the list names the first few and how many
        # more there are, and what the browser keeps stays as small as it was, whatever was found.
        def most(answer):
            """The longest cookie an answer sets."""
            return max([len(c) for c in answer.headers.getlist("Set-Cookie")] or [0])

        groups = [f"Regulars of the arcade number {n}" for n in range(260)]
        found = {"ok": True, "steps": [{"key": k, "state": "ok", "why": "", "values": {}} for k in ("reach", "tls", "bind", "base", "person")], "linked": 0,
                 "found": {"person": {"login": "minseo", "name": "Minseo", "email": "", "groups": groups}, "role": "player"}}
        given = {"action": "add", "preset": "openldap", "host": "ldap.example.test", "port": "636", "tls": "ldaps", "bind_dn": "cn=reader,dc=example,dc=test",
                 "bind_password": "x", "who": "all", "door": "site", "name": "Directory", "step": "check", "try_login": "minseo"}
        with mock.patch.object(owner, "test", lambda *a, **k: found):
            answer = self.post(given, script=True)
        self.assertLess(most(answer), 1000)
        page = self.page()
        self.assertIn("Minseo, in " + ", ".join(groups[:5]) + " and 255 more", page)
        self.assertNotIn(groups[5], page)
        # Shown once.
        self.assertNotIn(groups[0], self.page())
        # Twenty names that ten groups each have, at places as long as they get.
        places = {f"Group {n}": [f"cn=Group {n},ou=Team {m}," + "ou=A department with a long name," * 8 + "dc=example,dc=test" for m in range(10)] for n in range(20)}

        def twice(*a, **k):
            raise BadFields({"groups": "group_twice"}, {"groups": places})

        with mock.patch.object(signin_forms.signin_work.owner, "add", twice):
            answer = self.post({**given, "step": "", "who": "groups", "groups": ", ".join(places)}, script=True)
        self.assertLess(most(answer), 1000)
        page = self.page()
        self.assertEqual(self.wrong(page)[:2], ("add-form", "groups"))
        self.assertEqual(page.count('class="choices places"'), 20)
        self.assertIn(html.escape(places["Group 19"][9]), page)

    def test_a_check_that_stops_keeps_nothing(self):
        self.service.answers["/token"] = (401, {"error": "invalid_client"})
        page = self.post(self.steps(step="check"), script=True, follow_redirects=True).get_data(as_text=True)
        self.assertIn('id="add-check" data-region data-ok="0"', page)
        self.assertIn("It does not know the client opendmtq, or its secret is not right", html.unescape(page))
        self.assertEqual(self.kept(), [])

    def test_how_it_is_reached_and_who_signs_in_are_changed_apart(self):
        one = self.added(who="groups", groups="players", admins="ops", door=["site", "admin"])
        mine = {"of": "service", "service": one.id, "preset": "keycloak"}
        self.post({"action": "connect", **mine, "keycloak_address": self.address, "keycloak_realm": "main", "client_id": "other", "client_secret": "",
                   "scopes": "openid email", "claim_login": "", "claim_groups": "roles", "sign_out_there": "1"})
        now = owner.given_of(self.kept()[0])
        self.assertEqual((now["client_id"], now["scopes"], now["claim_groups"], now["sign_out_there"]), ("other", "openid email", "roles", True))
        # Who signs in, where, and its name are as they were; and the other way round.
        self.assertEqual((now["groups"], now["admin_groups"], now["doors"], now["name"]), (["players"], ["ops"], ["admin", "site"], "Keycloak"))
        self.post({"action": "who", **mine, "who": "linked", "door": ["launcher"], "name": "Studio"})
        now = owner.given_of(self.kept()[0])
        self.assertEqual((now["who"], now["admin_groups"], now["doors"], now["name"], now["client_id"]), ("linked", [], ["launcher"], "Studio", "other"))
        with admin.core.db() as con:
            self.assertEqual([r[0] for r in con.execute("SELECT what FROM AuditLog WHERE what LIKE 'signin_page:%' ORDER BY id")],
                             ["signin_page:add", "signin_page:connect", "signin_page:who"])

    def test_one_whose_issuer_was_given_whole(self):
        with admin.core.db() as con:
            one = owner.add(con, {"preset": "keycloak", "name": "K", "issuer": "https://id.example.com/auth", "client_id": "x", "client_secret": "y", "on": True})
        page = self.page()
        sheet = page[page.index(f'id="sheet-{one.id}"'):]
        self.assertIn('name="oidc_issuer" value="https://id.example.com/auth"', sheet)
        self.assertNotIn('name="keycloak_address" value="https://id', sheet)
        self.post({"action": "connect", "of": "service", "service": one.id, "preset": "oidc", "oidc_issuer": "https://id.example.com/auth2", "client_id": "x", "client_secret": "y"})
        self.assertEqual((self.kept()[0].settings["issuer"], self.kept()[0].preset), ("https://id.example.com/auth2", "keycloak"))

    def test_a_secret_stays_with_the_address_it_was_saved_for(self):
        one = self.added()
        mine = {"action": "connect", "of": "service", "service": one.id, "preset": "keycloak", "keycloak_address": self.address.replace("127.0.0.1", "localhost"),
                "keycloak_realm": "main", "client_id": "opendmtq", "client_secret": ""}
        for step in ({"step": "check"}, {}):
            self.service.asked.clear()
            page = self.post({**mine, **step}, script=True, follow_redirects=True).get_data(as_text=True)
            self.assertEqual(self.wrong(page), (f"w-{one.id}-connect", "client_secret", "It was saved for another address. Enter it again for this one."))
            self.assertEqual((self.service.asked, self.kept()[0].settings["issuer"]), ([], self.service.issuer))

    def test_another_service_asks_about_the_accounts(self):
        one = self.added()
        mine = {"action": "connect", "of": "service", "service": one.id, "preset": "keycloak", "keycloak_address": "https://id.example.com", "keycloak_realm": "main",
                "client_id": "opendmtq", "client_secret": "new"}
        with admin.core.db() as con:
            con.execute("INSERT INTO SiteUser (name, pass, note, admin, created_at) VALUES ('sena', 'external:none', '', 0, 1)")
            links.link(con, one.id, "person-1", "sena", "sena")
        # Its check says that the steps go by the question, which the sheet has ready.
        with mock.patch.object(owner.trial, "run", return_value={"ok": True, "steps": [], "found": {}}):
            page = self.post({**mine, "step": "check"}, script=True, follow_redirects=True).get_data(as_text=True)
            self.assertIn(f'id="w-{one.id}-check" data-region data-ok="1" data-has-data="1"', page)
            page = self.post({**mine, "keycloak_address": self.address, "client_id": "other", "step": "check"}, script=True, follow_redirects=True).get_data(as_text=True)
            self.assertIn(f'id="w-{one.id}-check" data-region data-ok="1" data-has-data=""', page)
        self.assertIn("Accounts that stay linked: 1", page)
        # Not answered, nothing is changed.
        self.assertIn("Say whether the accounts linked to its people (1) stay linked.", html.unescape(self.post(mine, follow_redirects=True).get_data(as_text=True)))
        self.assertEqual(self.kept()[0].settings["issuer"], self.service.issuer)
        with admin.core.db() as con:
            page = self.post({**mine, "links": "keep"}, follow_redirects=True).get_data(as_text=True)
            self.assertIn("is changed.", page)
            self.assertNotIn("not linked to it any more", page)
            self.assertEqual((self.kept()[0].settings["issuer"], links.count(con, one.id)), ("https://id.example.com/realms/main", 1))
            page = self.post({**mine, "keycloak_realm": "second", "links": "drop"}, follow_redirects=True).get_data(as_text=True)
            self.assertIn("is changed. Accounts that are not linked to it any more: 1.", page)
            self.assertEqual((self.kept()[0].settings["issuer"], links.count(con, one.id)), ("https://id.example.com/realms/second", 0))
            self.assertEqual(con.value("SELECT COUNT(*) FROM SiteUser WHERE name = 'sena'"), 1)

    def test_the_buttons_of_a_tile(self):
        first, second = self.added(), self.added(name="Second")
        act = lambda action, one, script=True: self.post({"action": action, "service": one.id}, script=script, follow_redirects=True).get_data(as_text=True)
        self.assertIn("Sign-in with Keycloak is off.", act("off", first))
        self.assertFalse(self.kept()[0].on)
        # Off already (another page's press): nothing is said, nothing is wrong.
        self.assertNotIn("flash", act("off", first).split("<main")[1].split("</main")[0].replace("data-flash", ""))
        act("on", first)
        self.assertTrue(self.kept()[0].on)
        # One place later: the page comes anew with its details open.
        self.assertIn("data-load", act("down", first))
        self.assertEqual([p.id for p in self.kept()], [second.id, first.id])
        page = self.page()
        self.assertIn(f'id="way-{first.id}-more-wrap">', page)
        self.assertIn(f'id="way-{second.id}-more-wrap" hidden>', page)
        self.assertIn("data-load", act("remove", second))
        self.assertEqual([p.id for p in self.kept()], [first.id])
        self.assertIn("Second is removed.", self.page())
        # One that is gone meanwhile is said, and the page goes on.
        self.assertIn("The service was removed meanwhile", act("on", second))

    def test_a_tiles_test_sets_its_lamp(self):
        one = self.added()
        with admin.core.db() as con:
            con.execute("UPDATE IdentityProvider SET ok_at = ?, fail_at = ?, fail_why = 'timeout' WHERE id = ?", (int(time.time()) - 60, int(time.time()) - 5, one.id))
        self.assertIn("Not answering", self.page())
        page = self.post({"action": "test", "service": one.id}, script=True, follow_redirects=True).get_data(as_text=True)
        self.assertIn("Keycloak answers, and every step passed.", page)
        self.assertNotIn("Not answering", page)
        self.service.shutdown()
        self.service.server_close()
        page = html.unescape(self.post({"action": "test", "service": one.id}, script=True, follow_redirects=True).get_data(as_text=True))
        self.assertIn("Not answering", page)
        self.assertRegex(re.sub(r"<[^>]+>", " ", page), r"Keycloak: Nothing answers at 127\.0\.0\.1:\d+\.?\s+It has to be the address and port")

    def test_a_secret_never_comes_back(self):
        one = self.added(client_secret="zx-very-secret")
        for path in (PAGE, ACCOUNTS, "/opendmtq/admin/logs?tab=changes"):
            self.assertNotIn("zx-very-secret", self.page(path), path)
        self.assertIn("Empty: the one set now stays", self.page())
        self.assertEqual(one.settings["client_id"], "opendmtq")

    def test_a_change_of_how_it_is_reached_puts_its_tile_right(self):
        # SSO-099: what stopped the old address or secret is not said of the new one; a change of its people leaves it.
        one = self.added()
        with admin.core.db() as con:
            con.execute("UPDATE IdentityProvider SET fail_at = ?, fail_why = 'tls_authority' WHERE id = ?", (int(time.time()) - 5, one.id))
        state = lambda: owner.state_of(next(r for r in admin.signin_work.rows() if r["id"] == one.id))
        with admin.app.test_request_context("/"):
            self.assertEqual(state(), "down")
            self.post({"action": "who", "of": "service", "service": one.id, "who": "linked", "door": ["site"], "name": "Keycloak"})
            self.assertEqual(state(), "down")
            self.post(self.steps(action="connect", of="service", service=one.id, client_secret="an0ther"))
            self.assertEqual(state(), "on")

    def test_a_tiles_button_puts_right_what_it_says(self):
        # PAGE-343: the step with the address, the certificates or the client where the owner can put it right there; else it is
        # asked again.
        one = self.added()
        for why, step in (("tls_authority", "certs"), ("client_wrong", "client"), ("name_unknown", "where"),
                          ("timeout", ""), ("answered_badly", "")):
            with self.subTest(why):
                with admin.core.db() as con:
                    con.execute("UPDATE IdentityProvider SET fail_at = ?, fail_why = ? WHERE id = ?", (int(time.time()) + 5, why, one.id))
                page = self.page()
                foot = re.search(rf'id="way-{one.id}"[\s\S]*?<div class="tile-foot">([\s\S]*?)</div>', page).group(1)
                self.assertEqual(re.findall(r'data-at="(\w+)"', foot), [step] if step else [])
                self.assertEqual('value="test"' in foot, not step)
                self.assertIn("Cannot connect" if step else "Not answering", page)

    def test_the_forms_need_the_pages_token(self):
        self.install.client.post(PAGE, data=self.steps())
        self.assertEqual(self.kept(), [])
        self.assertIn("flash", self.page())


class Directory(OnAServer):
    """A directory's steps, its certificates, and the people of it the Accounts page links."""

    PEOPLE = {"sena": Person("id-1", "sena", "Sena Kim", "sena@corp.example", ["dmtq-players"]), "juno": Person("id-2", "juno", "Juno Lee")}

    def steps(self, **more):
        return {"action": "add", "preset": "ad", "host": "dc1.corp.example", "port": "636", "directory_tls": "ldaps", "bind_dn": "dmtq@corp.example",
                "bind_password": "s3cret", "base": "", "filter": "", "groups_base": "", "attr_login": "", "attr_id": "",
                "who": "all", "door": ["site"], "name": "Active Directory", **more}

    def find(self, db, provider, login, until=None):
        """A directory's look-up, without one."""
        if login not in self.PEOPLE:
            raise SignInError("nobody", login=login)
        return self.PEOPLE[login]

    def test_its_addresses_as_the_steps_have_them(self):
        for text, port, tls, urls in [
                ("dc1.corp.example", "636", "ldaps", ["ldaps://dc1.corp.example:636"]),
                ("dc1.corp.example, dc2.corp.example:1636", "636", "ldaps", ["ldaps://dc1.corp.example:636", "ldaps://dc2.corp.example:1636"]),
                ("ldap1 ldaps://ldap2:636", "389", "starttls", ["ldap://ldap1:389", "ldaps://ldap2:636"]),
                ("fd00::10", "636", "ldaps", ["ldaps://[fd00::10]:636"])]:
            with self.subTest(text):
                self.assertEqual(signin_forms.addresses(text, port, tls), urls)
                again = signin_forms.hosts(urls)
                self.assertEqual((again["port"], again["tls"]), (int(port), tls))
                self.assertEqual(signin_forms.addresses(again["host"], str(again["port"]), again["tls"]), urls)

    def test_its_settings_come_back_as_they_were(self):
        one = self.added(host="dc1.corp.example, dc2.corp.example", filter="(cn={login})")
        self.assertEqual(one.settings["urls"], ["ldaps://dc1.corp.example:636", "ldaps://dc2.corp.example:636"])
        page = self.page()
        sheet = page[page.index(f'id="sheet-{one.id}"'):]
        self.assertIn('value="dc1.corp.example, dc2.corp.example"', sheet)
        # What was typed is in its field; what the preset fills in is not, and its field says that it is found by itself.
        self.assertIn('name="filter" value="(cn={login})"', sheet)
        self.assertIn('name="attr_login" value=""', sheet)

    def test_how_many_wrong_passwords_are_sent_on(self):
        # SSO-101: the owner's own number, which no field shows while it is the usual one.
        shown = lambda: re.search(r'name="tries" value="([^"]*)"[^>]* placeholder="([^"]*)"', (lambda page: page[page.index(f'id="sheet-{self.kept()[0].id}"'):])(self.page())).groups()
        one = self.added(tries="")
        self.assertEqual((one.settings["tries"], shown()), (4, ("", "4")))
        send = lambda tries: self.post(self.steps(action="connect", of="service", service=one.id, bind_password="", tries=tries), script=True, follow_redirects=True).get_data(as_text=True)
        send("2")
        self.assertEqual((self.kept()[0].settings["tries"], shown()), (2, ("2", "4")))
        for text in ("0", "21", "many", "1.5", "-1"):
            with self.subTest(text):
                form, field, words = self.wrong(send(text))
                self.assertEqual((form, field), (f"w-{one.id}-connect", "tries"))
                self.assertIn("1 to 20", words)
                self.assertEqual(self.kept()[0].settings["tries"], 2)
        # Emptied, it is the usual one again.
        send("")
        self.assertEqual(self.kept()[0].settings["tries"], 4)

    def test_the_groups_a_person_types(self):
        # SSO-123: a place in a directory has commas of its own.
        players, admins = "cn=players,ou=groups,dc=corp,dc=example", "CN=Domain Admins,CN=Users,DC=corp,DC=example"
        for text, want in [("players, regulars\n", ["players", "regulars"]), (f"{players}, regulars", [players, "regulars"]),
                           (f"regulars,{admins}, {players},staff", ["regulars", admins, players, "staff"]),
                           ("cn=a,ou=g,o=corp,cn=b,ou=g,o=corp", ["cn=a,ou=g,o=corp", "cn=b,ou=g,o=corp"]),
                           (r"cn=Lee\, Juno,dc=corp,dc=example", [r"cn=Lee\, Juno,dc=corp,dc=example"]), ("players, players,,", ["players"])]:
            with self.subTest(text):
                self.assertEqual(owner.names_of(text), want)

    def test_a_group_is_the_one_that_is_meant(self):
        # SSO-123: a directory with two groups of one name, asked over LDAP.
        there = made_directory.Directory()
        there.__enter__()
        self.addCleanup(there.__exit__)
        there.person("sena", groups=[there.group("players")])
        school, staff = there.group("players", "ou=school,dc=example,dc=test"), there.group("staff")
        mine = there.url.partition("://")[2]
        steps = {"preset": "openldap", "host": mine.split(":")[0], "port": mine.split(":")[1], "bind_dn": made_directory.READER, "bind_password": "reader",
                 "base": "ou=people,dc=example,dc=test", "ca_path": there.ca, "who": "groups", "door": ["site", "admin"], "name": "Books"}
        # The check that comes first keeps the service without looking at who may sign in, which is asked after it.
        page = self.post(self.steps(**steps, step="check", groups="nobodys"), script=True, follow_redirects=True).get_data(as_text=True)
        self.assertIn('id="add-check-ldap" data-region data-ok="1"', page)
        draft = self.kept()[-1].id
        send = lambda **more: self.post(self.steps(**steps, service=draft, **more), script=True, follow_redirects=True).get_data(as_text=True)
        # Asked before the next step, where they were typed, and nothing is kept by it.
        page = send(groups="nobodys, staff", step="people")
        self.assertEqual(self.wrong(page), ("add-form", "groups", "The directory has no group named nobodys."))
        self.assertIn(f'<input type="hidden" name="service" value="{draft}">', page)
        self.assertEqual(self.wrong(send(groups="staff", step="people")), (None, None, ""))
        self.assertEqual((self.kept()[-1].never_on, owner.given_of(self.kept()[-1])["groups"]), (True, []))
        self.assertEqual(self.wrong(send(groups="nobodys, staff")), ("add-form", "groups", "The directory has no group named nobodys."))
        # Two have the name: both places to choose from, under the field, for each field that names them.
        page = send(groups="players, staff", admins="players")
        self.assertEqual(self.wrong(page), ("add-form", "admins", "The directory has several groups named players. Choose one."))
        picks = re.findall(r'name="(\w+)_place_(\d)" value="([^"]+)"', page)
        self.assertEqual(sorted(picks), sorted((field, n, at) for field, n in (("admins", "1"), ("groups", "2")) for at in (school, "cn=players,ou=groups,dc=example,dc=test")))
        self.assertTrue(self.kept()[-1].never_on)
        # One chosen: kept by its place, which stands small under its name.
        send(groups="Players, staff", groups_place_2=school, admins="staff")
        one = self.kept()[-1]
        self.assertEqual((one.on, [(r["group"], r["role"]) for r in one.rules["rules"]]), (True, [(staff, "admin"), (school, "player"), (staff, "player")]))
        page = self.page()
        tile = page[page.index(f'id="way-{one.id}-more"'):]
        self.assertIn(f'<td>Members of players, staff<span class="set-note">{school}</span><span class="set-note">{staff}</span></td>', tile)
        sheet = page[page.index(f'id="w-{one.id}-who"'):]
        self.assertIn('name="groups" value="players, staff"', sheet)
        self.assertIn(f'<p class="set-note" data-group="players"><input type="hidden" name="groups_place" value="{school}">{school}</p>', sheet)
        # Sent again as it stands there it is the same group; another is asked about again.
        who = {"action": "who", "of": "service", "service": one.id, "who": "groups", "door": ["site"], "name": "Books", "admins": ""}
        self.post({**who, "groups": "players", "groups_place": [school, staff]}, script=True)
        self.assertEqual([r["group"] for r in self.kept()[-1].rules["rules"]], [school])
        page = self.post({**who, "groups": "players"}, script=True, follow_redirects=True).get_data(as_text=True)
        self.assertEqual(self.wrong(page)[1], "groups")
        # The API says the places too.
        with admin.app.test_request_context():
            _, token = admin.tokens.make("groups", "write", ("admin", True, None))
        token = {"Authorization": "Bearer " + token}
        answer = self.install.client.put(f"/opendmtq/api/v1/sign-in/providers/{one.id}", json={"groups": ["players"]}, headers=token)
        self.assertEqual((answer.status_code, answer.json["error"]["fields"], answer.json["error"]["choices"]),
                         (400, {"groups": "group_twice"}, [{"field": "groups", "group": "players", "places": ["cn=players,ou=groups,dc=example,dc=test", school]}]))

    def test_a_certificate_is_kept_in_the_server(self):
        with tempfile.TemporaryDirectory() as folder:
            made = test_signin.made_up_certificates(folder)
            pem = test_signin.read(made["cert"])
        # The form Windows writes by itself is read too.
        der = ssl.PEM_cert_to_DER_cert(pem[pem.index("-----BEGIN CERT"):])
        for sent in (pem.encode(), der):
            data = self.steps(name=f"AD {len(sent)}", ca_file=(io.BytesIO(sent), "root.cer"))
            self.assertEqual(self.post(data, content_type="multipart/form-data").status_code, 302)
            self.assertIn("-----BEGIN CERTIFICATE-----", self.kept()[-1].settings["ca"])
        one = self.kept()[-1]
        # Shown by its subject, never as its text; sent back untouched it stays, emptied it goes.
        page = self.page()
        self.assertNotIn("-----BEGIN", page)
        self.assertIn('name="ca_path" value="#kept"', page)
        mine = {"action": "connect", "of": "service", "service": one.id, "preset": "ad", "host": "dc1.corp.example", "port": "636", "directory_tls": "ldaps", "bind_dn": "x@corp.example"}
        self.post({**mine, "ca_path": "#kept"})
        self.assertEqual(self.kept()[-1].settings["ca"], one.settings["ca"])
        self.post({**mine, "ca_path": ""})
        self.assertEqual(self.kept()[-1].settings["ca"], "")
        # A path is read where the server sees the server PC's files.
        with mock.patch.object(admin.setup, "HOST_INSTALL", True):
            page = self.post({**mine, "ca_path": "/nowhere/ca.pem", "step": "check"}, script=True, follow_redirects=True).get_data(as_text=True)
        self.assertEqual(self.wrong(page), (f"w-{one.id}-connect", "ca_path", "The server PC cannot read that file."))

    def test_an_account_is_linked_to_its_person(self):
        one = self.added()
        admin.accounts.auth.account_create("sena", "password-1")
        admin.accounts.auth.account_create("dmtq", "password-1")
        link = lambda **more: html.unescape(self.post({"action": "sso_link", "name": "sena", "service": one.id, **more}, ACCOUNTS, follow_redirects=True).get_data(as_text=True))
        with mock.patch.object(ldap, "find", self.find):
            # Looked up first: who it is, or that nobody is there.
            self.assertIn("Sena Kim", link(login="sena", step="check"))
            self.assertIn("Nobody named yerin is found", link(login="yerin", step="check"))
            self.assertIn("sena is linked to sena of Active Directory.", link(login="sena"))
            with admin.core.db() as con:
                self.assertEqual([tuple(r) for r in con.execute("SELECT provider, subject, account FROM IdentityLink")], [(one.id, "id-1", "sena")])
            # Nobody is taken from an account, and no account from its person: the look says whose it is, and so does the link.
            for step in ({"step": "check"}, {}):
                self.assertIn("sena signs in to the account sena already", link(name="dmtq", login="sena", **step))
                self.assertIn("the account sena is linked to sena already".capitalize(), link(login="juno", **step))
            with admin.core.db() as con:
                self.assertEqual([tuple(r) for r in con.execute("SELECT subject, account FROM IdentityLink")], [("id-1", "sena")])
        page = self.page(ACCOUNTS)
        self.assertIn('data-tip="Active Directory: sena"', page)
        self.post({"action": "sso_unlink", "name": "sena", "service": one.id}, ACCOUNTS)
        with admin.core.db() as con:
            self.assertEqual(con.value("SELECT COUNT(*) FROM IdentityLink"), 0)

    def test_a_long_id_at_the_admin_pages(self):
        # SSO-127: an ID as long as a directory's can be is tried whole, as the players' site tries it (an address of 45 characters
        # was cut at 40 and wrong); a longer one is nobody's. The record of changes keeps where it came from.
        self.added(door=["admin", "site"], admins="ops")
        asked = []

        def check(db, login, password, door, owner="", address=""):
            asked.append(login)
            return handoff.Arrived("wrong", "password_wrong", "admin", "x", "Active Directory", login)

        with mock.patch.object(handoff, "check_password", check):
            for name in ("a-rather-long-name-of-somebody@corp.example.com", "a" * 179 + "@example.com", "b" * 400):
                with self.subTest(len(name)):
                    self.assertIn("Wrong ID or password", self.install.client.application.test_client().post(
                        "/opendmtq/admin/login", data={"name": name, "password": "theirs"}).get_data(as_text=True))
        self.assertEqual([len(n) for n in asked], [47, 191])
        with admin.core.db() as con:
            noted = [r[0] for r in con.execute("SELECT target FROM AuditLog WHERE what = 'login:failed' ORDER BY id")]
        self.assertEqual(noted[0], "a-rather-long-name-of-somebody@corp.example.com, 127.0.0.1, Active Directory")
        self.assertEqual([n.lstrip("ab") for n in noted[1:]], ["…, 127.0.0.1, Active Directory", "…, 127.0.0.1"])
        self.assertEqual([len(n) for n in noted[1:]], [100, 100])

    def test_the_admin_pages_take_a_directorys_password(self):
        self.added(door=["admin", "site"], admins="ops")
        admin.accounts.auth.account_create("minseo", "password-1", admin_rights=True)
        came = {}

        def check(db, login, password, door, owner="", address=""):
            """What the directory says of them."""
            asked.append((login, password, door))
            return came["now"]

        asked = []
        sign_in = lambda name, password: self.install.client.application.test_client().post(
            "/opendmtq/admin/login", data={"name": name, "password": password})
        with mock.patch.object(handoff, "check_password", check):
            # Accounts first: a password of this server's is never sent there, right or wrong, nor is the owner's ID.
            self.assertEqual(sign_in("minseo", "password-1").status_code, 302)
            self.assertIn("Wrong ID or password", sign_in("minseo", "wrong").get_data(as_text=True))
            self.assertIn("Wrong ID or password", sign_in("admin", "wrong").get_data(as_text=True))
            self.assertEqual(asked, [])
            # A person of the directory's with admin rights is in; the others read why.
            with admin.core.db() as con:
                con.execute("UPDATE SiteUser SET pass = 'external:none' WHERE name = 'minseo'")
            came["now"] = handoff.Arrived("ok", "", "admin", "x", "Active Directory", "minseo", "minseo", True)
            self.assertEqual(sign_in("minseo", "theirs").status_code, 302)
            self.assertEqual(asked, [("minseo", "theirs", "admin")])
            for outcome, why, says in [("wrong", "password_wrong", "Wrong ID or password"),
                                       ("wrong", "person_tries", "Too many failed sign-ins for minseo. Try again in 17 minutes."), ("not_allowed", "not_admin", "minseo of Active Directory has no admin rights"),
                                       ("off", "person_locked", "minseo is locked at Active Directory"), ("down", "timeout", "You cannot sign in with Active Directory right now")]:
                came["now"] = handoff.Arrived(outcome, why, "admin", "x", "Active Directory", "minseo", values={"minutes": 17})
                with self.subTest(why), admin.core.db() as con:
                    # (Each a first wrong one from here.)
                    con.execute("DELETE FROM SignInTry")
                    self.assertIn(says, html.unescape(sign_in("minseo", "theirs").get_data(as_text=True)))
        with admin.core.db() as con:
            self.assertEqual([r[0] for r in con.execute("SELECT target FROM AuditLog WHERE what = 'login:ok' ORDER BY id DESC LIMIT 1")], ["minseo, 127.0.0.1, Active Directory"])


class NewIds(OnAServer):
    def test_an_id_that_is_somebodys_of_a_directory(self):
        # SSO-129: an account made here (the Accounts page, the setup's Players step, the API) does not take the ID of somebody whose
        # account is made at their first sign-in through a directory: they would be another one here for ever.
        asked = []

        def known(con, login, account="", owner=""):
            asked.append((login, account, owner))
            return login.lower() == "mina"

        says = "“%s” is somebody of a sign-in service. Their account is made at their first sign-in."
        make = lambda name, path=ACCOUNTS: html.unescape(self.post({"action": "create", "name": name, "password": "", "note": ""}, path, follow_redirects=True).get_data(as_text=True))
        with mock.patch.object(handoff, "known_elsewhere", known):
            self.assertIn(says % "mina", make("mina"))
            self.assertIn(says % "Mina", make("Mina", "/opendmtq/admin/setup/player"))
            self.assertIsNone(admin.auth.account_find("mina"))
            self.assertNotIn("is somebody of", make("sena"))
            self.assertIsNotNone(admin.auth.account_find("sena"))
            self.assertEqual(asked, [("mina", "", "admin"), ("Mina", "", "admin"), ("sena", "", "admin")])
            # One that an account or the owner has is taken as ever, and no directory is asked.
            del asked[:]
            self.assertIn("The ID “SENA” is taken.", make("SENA"))
            self.assertIn("The ID “Admin” is taken.", make("Admin"))
            self.assertEqual(asked, [])
        # A database that does not answer the question refuses nothing by itself.
        with mock.patch.object(handoff, "known_elsewhere", side_effect=admin.core.DB_ERRORS[0]("away")):
            self.assertFalse(admin.auth.id_known("juno"))


class Links(OnAServer):
    def test_a_service_with_a_page_of_its_own_gets_a_link(self):
        one = self.added()
        admin.accounts.auth.account_create("sena", "password-1")
        page = self.post({"action": "sso_link", "name": "sena", "service": one.id}, ACCOUNTS, follow_redirects=True).get_data(as_text=True)
        self.assertIn("The link that connects “sena” to Keycloak", page)
        # Shown once, as a new password is: the message to send, with the link in it, in the language of whoever made it.
        self.assertRegex(page, r'id="link-message"[^>]*>[^<]+, an OpenDMTQ server\nLink your account sena to Keycloak: http[^\s<]+/opendmtq/sso/open\?lang=en#[\w-]{20,}\n')
        self.assertNotIn("sso/open", self.page(ACCOUNTS))
        # None for an account that has its person there: that link is taken off first.
        with admin.core.db() as con:
            links.link(con, one.id, "person-1", "sena", "sena.kim")
        page = html.unescape(self.post({"action": "sso_link", "name": "sena", "service": one.id}, ACCOUNTS, follow_redirects=True).get_data(as_text=True))
        self.assertIn("The account sena is linked to sena.kim already", page)
        self.assertNotIn("The link that connects", page)

    def test_admin_rights_a_service_gave_say_until_when(self):
        one = self.added()
        admin.accounts.auth.account_create("sena", "password-1", admin_rights=True)

        def rights(sql="", *given):
            """What the account's line says of its rights, with what its tip says, after a change of them."""
            with admin.core.db() as con:
                if sql:
                    con.execute("UPDATE SiteUser SET " + sql + " WHERE name = 'sena'", given)
            cell = re.search(r'class="account-rights">(.*?)</td>', self.page(ACCOUNTS), re.S).group(1)
            tip = re.search(r'data-tip="([^"]*)"', cell)
            return html.unescape(re.sub("<[^>]+>", " ", cell)).split(), html.unescape(tip.group(1)) if tip else None

        day = lambda days: time.strftime("%Y-%m-%d", time.localtime(time.time() + days * 86400))
        keep = "Admin rights without an end"
        # Given on this page: nothing more to say, and no end to take away.
        self.assertEqual(rights(), (["Admin"], None))
        self.assertNotIn(keep, self.page(ACCOUNTS))
        end = int(time.time()) + 27 * 86400
        self.assertEqual(rights("admin_by = ?, admin_until = ?", one.id, end),
                         (["Admin", "Keycloak,", "until", day(27)], "30 days from the last sign-in with Keycloak"))
        self.assertIn(keep, self.page(ACCOUNTS))
        # Over since; and given by a service that was removed.
        self.assertEqual(rights("admin_until = ?", end - 30 * 86400), (["Player", "Admin", "rights", "ended", day(-3)], "30 days from the last sign-in with Keycloak"))
        self.assertNotIn(keep, self.page(ACCOUNTS))
        self.assertEqual(rights("admin_by = 'gone', admin_until = ?", end), (["Admin", "Until", day(27)], None))
        # Without an end from now on.
        page = self.post({"action": "admin", "name": "sena"}, ACCOUNTS, follow_redirects=True).get_data(as_text=True)
        self.assertIn("“sena” has admin rights without an end.", html.unescape(page))
        self.assertEqual(rights(), (["Admin"], None))

    def test_an_account_without_a_password_says_so_before_it_gets_one(self):
        admin.accounts.auth.account_create("sena", "password-1")
        self.assertIn("The old one stops working.", self.page(ACCOUNTS))
        with admin.core.db() as con:
            con.execute("UPDATE SiteUser SET pass = 'external:none'")
        page = self.page(ACCOUNTS)
        self.assertIn("The account has none of its own", page)
        self.assertNotIn("external:none", page)

    def test_signing_out_goes_by_the_service(self):
        self.assertEqual(urllib.parse.urlsplit(self.post({}, "/opendmtq/admin/logout").headers["Location"]).path, "/opendmtq/sso/out")


if __name__ == "__main__":
    unittest.main()
