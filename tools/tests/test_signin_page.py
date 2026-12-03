"""Tests for the pages of the sign-in services (tools/opendmtq_tools/admin/signin_page.py): what the Sign-in page says of each
service, what the steps that add one ask, what a sign-in page shows of the services, and what a person is told there.

Flask is installed in the tools image only; outside it these tests are skipped (CI runs them there).
"""

import contextlib
import html
import importlib.util
import os
import re
import time
import unittest
from unittest import mock

HAVE_FLASK = importlib.util.find_spec("flask") is not None
if HAVE_FLASK:
    from opendmtq_tools import admin, strings
    from opendmtq_tools.admin import signin_page
    from opendmtq_tools.signin import owner
    from tests import test_admin

BACK = "https://play.example.com:8791/opendmtq/sso/callback"


def service(key="keycloak", **more):
    """A service as the sign-in module gives it to the page, in use and with nothing wrong."""
    preset = signin_page.BY_KEY[key]
    ldap = preset["kind"] == "ldap"
    settings = {"preset": key, "urls": ["ldaps://dc1.corp.example:636"], "bind_dn": "reader@corp.example", "base": "dc=corp,dc=example"} if ldap \
        else {"preset": key, "issuer": "https://auth.example.com/realms/studio", "client_id": "client-of-ours"}
    return {"id": key, "kind": preset["kind"], "preset": key, "name": signin_page.button_name(preset), "on": True, "doors": ["admin", "site", "launcher"],
            "settings": settings, "answers": {}, "make_accounts": True, "rules": {"rules": [], "default": "player"}, "ok_at": int(time.time()) - 60,
            "fail_at": None, "fail_why": "", "problem": "", "events": [], "key": key if preset["kind"] == "oidc" else "", "returns": {"now": f"{BACK}/{key}", "moved": False}, **more}


@unittest.skipUnless(HAVE_FLASK, "Flask is not installed here")
class Pages(unittest.TestCase):
    def setUp(self):
        self.install = test_admin.Install()
        self.install.__enter__()
        self.addCleanup(self.install.__exit__)

    @contextlib.contextmanager
    def serving(self, *rows):
        """The pages on a server with these services, at an address every one of them takes."""
        with mock.patch.object(signin_page, "rows", lambda: list(rows)), mock.patch.object(signin_page, "brief", lambda: list(rows)), mock.patch.object(signin_page.signin_work.this_pc, "site_url", lambda: BACK.partition("/opendmtq")[0]):
            yield

    def page(self, path="/opendmtq/admin/signin", lang="en"):
        self.install.client.set_cookie("opendmtq_lang", lang)
        answer = self.install.client.get(path)
        self.assertEqual(answer.status_code, 200)
        return answer.get_data(as_text=True)

    @staticmethod
    def tile(page, name):
        """One service's tile, as its text."""
        part = re.search(rf'<article class="set-tile" id="way-{name}"[\s\S]*?</article>', page).group(0)
        return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", part))), part

    def test_a_sign_in_page_without_services_is_as_before(self):
        with self.serving():
            page = self.page("/opendmtq/admin/login")
        self.assertNotIn("or-rule", page)
        self.assertNotIn("way-button", page)
        self.assertNotIn("/opendmtq/sso/", page)

    def test_a_sign_in_page_names_its_services(self):
        off, elsewhere = service("okta", on=False), service("google", doors=["site"])
        with self.serving(service(), service("ad"), off, elsewhere):
            page = self.page("/opendmtq/admin/login")
        self.assertEqual(re.findall(r'href="/opendmtq/sso/start\?provider=(\w+)&amp;door=admin', page), ["keycloak"])
        self.assertIn("Sign in with Keycloak", page)
        # A directory is the same form's: a sentence, no button.
        self.assertIn("The ID and password of Active Directory work here too.", page)
        # From four on, the names alone under the words they share.
        with self.serving(*(service(k) for k in ("keycloak", "google", "okta", "authentik"))):
            page = self.page("/opendmtq/admin/login")
        self.assertIn('class="ways many"', page)
        self.assertNotIn("Sign in with Keycloak", page)

    def test_the_page_needs_a_sign_in(self):
        answer = self.install.client.get("/opendmtq/admin/signin")
        self.assertEqual((answer.status_code, "/admin/login" in answer.headers["Location"]), (302, True))

    def test_a_tile_says_what_stops_a_service_and_offers_what_helps(self):
        self.install.sign_in()
        moved = {"now": BACK, "moved": True}
        tried = {"at": int(time.time()), "who": "mina", "door": "test", "outcome": "ok", "why": "", "values": {}, "account": ""}
        for name, row, says, offers in [
                ("in use", service(), "In use", 'data-sheet="sheet-keycloak"'),
                ("nobody yet", service(ok_at=None), "Nobody has signed in with it yet", 'value="try"'),
                ("nobody yet, and tried", service(ok_at=None, events=[tried]), "Nobody has signed in with it yet", 'data-sheet="sheet-keycloak"'),
                ("off", service(on=False), "Off", 'value="on"'),
                ("another server's secret", service(problem="secret_unreadable"), "client secret", 'data-at="client"'),
                ("another server's password", service("ad", problem="secret_unreadable"), "password", 'data-at="account"'),
                ("this server moved", service(returns=moved), "The new redirect address to register", 'value="try"'),
                ("its address is not registered there", service(returns=moved, fail_at=int(time.time()), fail_why="return_refused", fail_values={"return_url": BACK}),
                 "Redirect address not registered The address to register at the service:", 'value="try"'),
                ("the one before was not registered", service(returns=moved, fail_at=int(time.time()), fail_why="return_refused", fail_values={"return_url": "https://old"}),
                 "Redirect address changed", 'value="try"'),
                ("no answer", service("ad", fail_at=int(time.time()), fail_why="no_answer"), "Nothing answers at dc1.corp.example:636", 'value="test"')]:
            with self.subTest(name), self.serving(row):
                words, markup = self.tile(self.page(), row["id"])
                self.assertIn(says, words)
                foot = markup[markup.index('class="tile-foot"'):]
                self.assertIn(offers, foot[:foot.index("tile-more")])
                # One button of a tile, and it is none of the page's lit ones.
                self.assertEqual(foot.count("btn-primary"), 0)

    def test_a_certificate_by_its_path_only_where_the_server_reads_one(self):
        # In a container there is no file of the server PC's: the file's contents alone, and an answer that says so.
        self.install.sign_in()
        way = r'<button type="button"[^>]*data-way[^>]*>'
        for host_install in (False, True):
            with self.subTest(host_install=host_install), mock.patch.object(signin_page.signin_work.setup, "HOST_INSTALL", host_install):
                with self.serving():
                    page = self.page()
                # The button, and the row under the box, which has nothing else on a new service.
                for part in (way, r'<div class="drop-ways"[^>]*>'):
                    found = re.findall(part, page)
                    self.assertEqual([" hidden" in b for b in found], [not host_install] * 3, part)
                with test_admin.admin.app.test_request_context():
                    said = signin_page.signin_work.refusal(signin_page.signin_work.BadFields({"settings.ca": "missing_file"}), "keycloak", "").extra
                self.assertEqual(said["fields"], {"ca": "missing_file"})
                self.assertEqual(said["says"], "The server PC cannot read that file." if host_install else
                                 "This server cannot open a file by its path. The file's contents are needed, from -----BEGIN to the end.")

    def test_the_status_page_names_a_service_that_signs_nobody_in(self):
        self.install.sign_in()
        stopped = [
            (service(problem="secret_unreadable"), "Nobody can sign in with Keycloak: its client secret has to be entered again.",
             "Keycloak: 클라이언트 시크릿을 다시 입력해야 로그인할 수 있습니다."),
            (service("ad", problem="secret_unreadable"), "Nobody can sign in with Active Directory: the password of its service account has to be entered again.",
             "Active Directory: 서비스 계정 비밀번호를 다시 입력해야 로그인할 수 있습니다."),
            (service("okta", returns={"now": BACK, "moved": True}), "Nobody can sign in with Okta until its redirect address is registered there.",
             "Okta: 리디렉션 주소를 서비스에 등록해야 로그인할 수 있습니다."),
            (service("ad", fail_at=int(time.time()), fail_why="no_answer"), "Nobody can sign in with Active Directory now. Nothing answers at dc1.corp.example:636",
             "Active Directory: 지금 로그인할 수 없습니다. ")]
        for row, english, korean in stopped:
            for lang, words in (("en", english), ("ko", korean)):
                with self.subTest(words), self.serving(row):
                    page = html.unescape(self.page("/opendmtq/admin/", lang))
                    self.assertIn(words, page.replace("\u2060", "").replace("\u200b", "").replace("<wbr>", ""))
                    self.assertIn(f'href="/opendmtq/admin/signin#way-{row["id"]}"', page)
        # One in use, one nobody has signed in with yet, one that is off and one whose steps were closed: nothing.
        with self.serving(service(), service("google", ok_at=None), service("okta", on=False), service("authentik", on=False, never_on=True)):
            self.assertNotIn("/opendmtq/admin/signin#way-", self.page("/opendmtq/admin/"))

    def test_a_service_is_added_with_under_five_answers(self):
        self.install.sign_in()
        with self.serving():
            page = self.page()
        sheet = page[page.index('id="sheet-add"'):]
        # The ones an owner types, with the rest as it starts: the preset's own in its address step, the client's or the
        # directory's, and no more (its name is filled in).
        typed = {}
        for preset in signin_page.PRESETS:
            if preset["kind"] == "oidc":
                part = re.search(rf'<fieldset class="part" data-show="preset={preset["key"]}"[\s\S]*?</fieldset>', sheet).group(0)
                typed[preset["key"]] = len(re.findall(r"<input[^>]*\brequired", part)) + 2
            else:
                typed[preset["key"]] = 3
        steps = {name: re.search(rf'<fieldset class="step" data-page="{name}"[\s\S]*?</fieldset>', sheet).group(0) for name in ("client", "where_ldap", "account")}
        required = {name: re.findall(r'<input[^>]*name="(\w+)"[^>]*\brequired', step) for name, step in steps.items()}
        self.assertEqual((required["client"], required["where_ldap"], required["account"]),
                         (["client_id", "client_secret"], ["host", "port"], ["bind_dn", "bind_password"]))
        # The port is filled in already.
        self.assertIn('value="636"', steps["where_ldap"])
        self.assertLess(max(typed.values()), 5, typed)

    def test_a_service_that_does_not_take_the_address_says_what_it_takes(self):
        fits = lambda key, address: owner.fits(key, address + "/opendmtq/sso/callback/" + key)
        for address, google, entra in [("https://play.example.com", None, None), ("http://play.example.com", "https", "https"),
                                       ("https://192.168.0.10:8791", "domain", None), ("http://192.168.0.10:8791", "both", "https"),
                                       ("http://localhost:8791", None, None), ("https://mini:8791", "domain", None), ("https://[fd00::10]:8791", "domain", None)]:
            with self.subTest(address):
                self.assertEqual((fits("google", address), fits("entra", address), fits("keycloak", address)), (google, entra, None))
        self.install.sign_in()
        with mock.patch.object(signin_page.signin_work.this_pc, "site_url", lambda: "http://192.168.0.10:8791"):
            page = self.page()
        # What it takes, and the way to what makes it fit.
        google = re.search(r'<fieldset class="part" data-show="preset=google"[\s\S]*?</fieldset>', page).group(0)
        fact = google[google.index('class="fact-box"'):]
        self.assertIn("/opendmtq/admin/server#set-https", fact)
        self.assertIn("/opendmtq/admin/setup", fact)

    def test_a_person_is_told_nothing_of_the_setup(self):
        with admin.app.test_request_context("/"):
            for lang in ("en", "ko"):
                with mock.patch.object(admin.core, "lang", lambda: lang):
                    words = {key.partition("person_")[2] for key in strings.STRINGS[lang] if key.startswith("sso.person_")}
                    self.assertTrue(words)
                    # Their own sign-in's reason in its own words; any other is its outcome's, whatever stopped it.
                    for why in words:
                        self.assertNotIn("{", str(signin_page.said("refused", why, "Keycloak", "minseo")), (lang, why))
                    for why in ("client_wrong", "return_refused", "tls_authority", "bind_wrong", "base_unknown", "token_signature"):
                        said = {str(signin_page.said(outcome, why, "Keycloak", "minseo")) for outcome in ("down", "refused")}
                        self.assertEqual(said, {strings.text(lang, f"sso.out_{o}", name="Keycloak", who="minseo") for o in ("down", "refused")})

    def test_what_a_service_calls_a_person_is_shown_as_text(self):
        with admin.app.test_request_context("/"):
            for words in (signin_page.said("not_allowed", "rules_refuse", "Keycloak", "<b>x</b>"), signin_page.sentence(signin_page.why_words("nobody", {"login": "<b>x</b>"}))):
                self.assertNotIn("<b>", str(words))
                self.assertIn("&lt;b&gt;x", str(words))

    def test_who_may_sign_in_is_read_back_from_the_rules(self):
        group, admins, hd = {"group": "players", "role": "player"}, {"group": "admins", "role": "admin"}, {"claim": "hd", "has": "corp.example", "role": "player"}
        for rules, make, want in [
                ([], True, {"who": "all", "groups": [], "domain": "", "admin_groups": []}),
                ([admins], True, {"who": "all", "groups": [], "domain": "", "admin_groups": ["admins"]}),
                ([admins, group], True, {"who": "groups", "groups": ["players"], "domain": "", "admin_groups": ["admins"]}),
                ([hd], True, {"who": "domain", "groups": [], "domain": "corp.example", "admin_groups": []}),
                ([], False, {"who": "linked", "groups": [], "domain": "", "admin_groups": []})]:
            with self.subTest(str(want)):
                self.assertEqual(signin_page.rules_of({"rules": {"rules": rules, "default": "player"}, "make_accounts": make}), want)

    def test_a_check_says_where_it_stopped_and_what_passes_it(self):
        step = lambda key, state="ok", why="", **values: {"key": key, "state": state, "why": why, "values": values}
        with admin.app.test_request_context("/"):
            stopped = signin_page.check_lines("oidc", {"steps": [
                step("reach", fact="ms", ms=12), step("tls", "bad", "tls_authority"), step("document", "skip"), step("keys", "skip"),
                step("client", "skip"), step("return", "skip"), step("person", "skip")], "found": {}})
            self.assertEqual([line["state"] for line in stopped], ["ok", "bad", "skip", "skip", "skip"])
            # Its certificate is the list's own next step, in place of words.
            self.assertEqual([line["certs"] for line in stopped], [False, True, False, False, False])
            refused = signin_page.check_lines("oidc", {"steps": [step("client", "bad", "client_wrong", client="opendmtq")], "found": {}})[0]
            self.assertIn("opendmtq", refused["note"])
            self.assertIn("<br>", refused["note"])
            # A directory's person, once one was looked up: who, and the groups the next question is about.
            found = {"person": {"login": "minseo", "name": "", "groups": ["players", "staff"]}}
            lines = signin_page.check_lines("ldap", {"steps": [step("reach"), step("person"), step("rights")], "found": found})
            self.assertTrue(any("minseo" in line["note"] and "players, staff" in line["note"] for line in lines), lines)

    def test_where_a_check_stopped_has_the_step_that_puts_it_right(self):
        # PAGE-344: each reason of the owner's own has one, the same in the check's list and on the tile.
        step = lambda key, state="bad", why="", **values: {"key": key, "state": state, "why": why, "values": values}
        with admin.app.test_request_context("/"):
            for kind, key, why, put in (("oidc", "reach", "name_unknown", "where"), ("oidc", "tls", "tls_authority", "certs"), ("oidc", "client", "client_wrong", "client"),
                                        ("oidc", "return", "return_refused", "return"), ("oidc", "return", "sign_out_refused", "return"),
                                        ("ldap", "reach", "name_unknown", "where_ldap"), ("ldap", "bind", "bind_wrong", "account"), ("ldap", "base", "base_empty", "account"),
                                        ("oidc", "reach", "timeout", "")):
                with self.subTest(why, kind=kind):
                    values = {"address": "dc1.corp.example:636", "host": "dc1.corp.example", "base": "dc=x", "account": "x", "client": "x", "seconds": 5, "return_url": BACK}
                    self.assertEqual(signin_page.check_lines(kind, {"steps": [step(key, why=why, **values)], "found": {}})[0]["put"], put)
        # What a step is called in the forms is what it is called here.
        with open(os.path.join(os.path.dirname(admin.__file__), "templates", "signin_macros.html"), encoding="utf-8") as f:
            page = f.read()
        for put in (*owner.PUT_RIGHT, "where_ldap"):
            if put != "return":
                self.assertIn(f'data-page="{put}"', page)
        # The redirect address is in the step of the service's address.
        self.assertIn("'where' if step == 'return'", page)

    def test_the_last_sign_ins_are_people(self):
        # PAGE-345: what came of each person's sign-ins, once, with how often it did; the owner's own doors and somebody's change of
        # mind in their own words.
        now = int(time.time())
        one = lambda who, outcome, why="", door="site", ago=0: {"at": now - ago, "who": who, "door": door, "outcome": outcome, "why": why, "values": {}, "account": ""}
        rows = [one("juno", "wrong", "password_wrong", ago=n) for n in range(40)] + [one("Juno", "ok", ago=50), one("sena", "ok", ago=60),
                one("", "refused", "cancelled", ago=70), one("", "refused", "cancelled", ago=80), one("mina", "ok", door="test", ago=90),
                one("mina", "not_allowed", "rules_refuse", "test", 95), one("mina", "ok", door="link", ago=99)]
        with admin.app.test_request_context("/"):
            shown = [signin_page.event(e) for e in signin_page.by_person(rows)]
            self.assertEqual([(e["who"], e["words"], e["times"]) for e in shown], [
                ("juno", "Wrong ID or password", 40), ("Juno", "Signed in", 1), ("sena", "Signed in", 1), ("", "Cancelled", 2),
                ("mina", "Could sign in", 1), ("mina", "Could not sign in", 1), ("mina", "Linked", 1)])
            self.assertEqual([(e["lamp"], e["door"]) for e in shown[3:5]], [("off", "Players' site"), ("on", "Try signing in")])
            self.assertEqual(signin_page.event(rows[-1])["words"], "Linked")
            self.assertEqual(signin_page.event(rows[-2])["words"], "Could not sign in")
            # A password that was not even sent is no wrong one, and no trouble of the service's.
            stopped = signin_page.event(one("juno", "refused", "person_stopped"))
            self.assertEqual((stopped["words"], stopped["lamp"]), ("Not checked", "off"))
            self.assertIn("juno", str(stopped["why"]))
            # A service that answered, and would not go on with this server, is not one that did not answer.
            self.assertEqual([signin_page.event(one("juno", "down", why))["words"] for why in ("no_answer", "timeout", "client_wrong", "tls_authority")],
                             ["No answer", "No answer", "Cannot connect", "Cannot connect"])
            many = [one(f"person-{n}", "ok", ago=n) for n in range(30)]
            self.assertEqual(len(signin_page.by_person(many)), signin_page.PEOPLE_SHOWN)

    def test_the_marks_are_letters_or_the_pages_own_drawing(self):
        for preset in signin_page.PRESETS:
            self.assertRegex(preset["mark"], r"^[A-Z0-9]{0,3}$", preset["key"])

    def test_the_page_on_the_way_posts_a_links_key_from_behind_the_hash(self):
        with admin.app.test_request_context("/"):
            page = lambda **land: admin.core.render_template("signin_land.html", lands=signin_page.lands(**land))
            opened = page(state="open", to="/opendmtq/sso/open")
            self.assertIn('name="key" value=""', opened)
            self.assertIn("location.hash", opened)
            handed = page(state="hand", name="Keycloak", mark="K", to="/opendmtq/login.php", form={"once": "a-token", "next": "/opendmtq/"})
            # By a POST: a one-time sign-in is in no address.
            self.assertIn('method="post" action="/opendmtq/login.php"', handed)
            self.assertNotIn("a-token", "".join(re.findall(r'(?:href|action)="[^"]*"', handed)))
            for one in (opened, handed):
                self.assertIn('<meta name="referrer" content="strict-origin">', one)
                # It goes on by itself, once, and has no switch of the language.
                self.assertEqual((one.count("<form"), one.count("lang-switch")), (1, 0))

    def test_the_page_between_speaks_both_languages(self):
        # SSO-097: most of these pages are the answer to an address that works once: the switch has both at hand.
        with admin.app.test_request_context("/"):
            for state in (dict(state="link", account="sena", to="/opendmtq/sso/open", form={"key": "k"}), dict(state="linked", who="sena.kim", account="sena", to="/opendmtq/sso/start"),
                          dict(state="ask", who="sena.kim", account="sena", to="/opendmtq/sso/open", form={"going": "g"}, other="/opendmtq/sso/open", asks={"going": "g", "other": "1"}),
                          dict(state="refused", outcome="not_allowed", why="rules_refuse", who="sena", to="/opendmtq/login.php", other="/opendmtq/sso/start?other=1"),
                          dict(state="gone")):
                with self.subTest(state["state"]):
                    values = dict(state) if state["state"] == "gone" else dict(state, name="Keycloak", mark="K")
                    page = admin.core.render_template("signin_land.html", lands=signin_page.lands(**values))
                    self.assertEqual(re.findall(r'<main class="wrap" lang="(\w+)" data-title="[^"]+"( hidden)?>', page), [("en", ""), ("ko", " hidden")])
                    self.assertIn('href="/opendmtq/lang.php?to=ko&amp;next=%2Fopendmtq%2F"', page)
                    # The same buttons in both.
                    self.assertEqual(page.count('class="way-button plain"'), 2 if "other" in state else 0)


@unittest.skipUnless(HAVE_FLASK, "Flask is not installed here")
class SiteWords(unittest.TestCase):
    """The site's sign-in page says what the admin pages' does, in the same words and with the same marks."""

    PORTAL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "server", "portal")
    SAME = {"signin.or": "sso.or", "signin.with": "sso.button", "signin.others": "sso.others", "signin.ldap_too": "sso.ldap_too", "signin.way_down": "sso.out_down",
            "signin.way_person_off": "sso.person_person_off", "signin.way_person_locked": "sso.person_person_locked",
            "signin.way_person_expired": "sso.person_person_expired",
            "signin.way_password_expired": "sso.person_password_expired", "signin.way_rules_refuse": "sso.person_rules_refuse",
            "signin.way_person_tries": "sso.person_person_tries", "signin.way_person_stopped": "sso.person_person_stopped",
            "signin.way_no_account": "sso.person_no_account", "signin.way_no_free_id": "sso.person_no_free_id"}

    def setUp(self):
        if not os.path.isdir(self.PORTAL):
            self.skipTest("the portal is not at hand")

    def read(self, name):
        with open(os.path.join(self.PORTAL, name), encoding="utf-8") as f:
            return f.read()

    def test_the_same_words(self):
        table = self.read("strings.php")
        en, ko = table.index("'en' => ["), table.index("'ko' => [")
        for lang, part in (("en", table[en:ko]), ("ko", table[ko:])):
            lines = {m.group(1): m.group(3) for m in re.finditer(r"""^\s+'([\w.]+)' => (['"])(.*)\2,$""", part, re.M)}
            for site, shared in self.SAME.items():
                self.assertEqual(lines.get(site), strings.STRINGS[lang][shared], (lang, site))

    def test_the_same_marks(self):
        marks = dict(re.findall(r"'(\w+)' => '(\w+)'", re.search(r"const WAY_MARKS = \[(.*?)\];", self.read("signin_lib.php"), re.S).group(1)))
        want = {p["key"]: p["mark"] for p in signin_page.PRESETS if p["kind"] == "oidc"}
        self.assertEqual(marks, want)
        # And on the PC client's buttons.
        with open(os.path.join(self.PORTAL, "..", "..", "client", "opendmtq_client", "sso.py"), encoding="utf-8") as f:
            client = re.search(r"^MARKS = \{(.*?)\}", f.read(), re.M | re.S).group(1)
        self.assertEqual(dict(re.findall(r'"(\w+)": "(\w+)"', client)), want)


if __name__ == "__main__":
    unittest.main()
