"""The sign-in with a server's providers as the launcher shows it, on the Online page and in the guide's SIGN IN step: each
state shot and measured as every screen is (shots.measure), with what it must say and do:

- the form under which the providers' buttons stand: none (a server that lists none, and one from before them: the page as
  it was), one, three, seven, names as long as an owner may type, a directory alone (its ID and password go into the form);
- a list that changed while the form is open: the buttons follow, what is typed stays;
- the wait while the browser has the sign-in: its words, Open the browser again, Copy the address, Cancel (nothing
  listens any more, the ID typed is there again), a PC where no browser opened;
- done, refused, the account not allowed or switched off, no answer in time, the server away: said where the sign-in is,
  or on the status line from another page;
- after it, the way back in: the provider's button lit and under the keyboard; Tab's order; another server chosen, the
  language switched and the window closed while the browser still has it.

Run inside the opendmtq-client-ui container only (client/tests/ui/run.sh); it refuses anywhere else, because it opens
windows. The server is the tests' stand-in site (tests/stub.py) on this machine's loopback, the browser a plain request.

  python tests/ui/signin.py --out DIR [--lang en|ko] [--size 1180x760]      (from client/)
Exit status 1 when a check fails; the problems are printed and written to DIR/problems-signin-<tag>.txt.
"""

import argparse
import importlib.util
import os
import socket
import sys
import tempfile
import threading
import time
import tkinter as tk

# Run from client/ (the container mounts the repository and works there).
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from opendmtq_client import safety, widgets  # noqa: E402
from tests import stub  # noqa: E402
from tests.base import FAKE_PLAYER  # noqa: E402

# The screens' measures and helpers, from the file beside this one.
_spec = importlib.util.spec_from_file_location("shots", os.path.join(os.path.dirname(__file__), "shots.py"))
shots = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(shots)

# Made-up providers, as an owner names them.
ONE = [stub.CLUB]
THREE = [{"id": "google", "name": "Google", "kind": "oidc", "preset": "google"},
         {"id": "entra", "name": "Microsoft", "kind": "oidc", "preset": "entra"},
         stub.CLUB]
SEVEN = THREE + [{"id": "a", "name": "Campus Net", "kind": "oidc", "preset": "adfs"},
                 {"id": "b", "name": "Authentik", "kind": "oidc", "preset": "authentik"},
                 {"id": "c", "name": "Rhythm Circle", "kind": "oidc", "preset": "okta"},
                 {"id": "d", "name": "GitLab", "kind": "oidc", "preset": "oidc"}]
LONG = [{"id": "long", "name": "The Long Afternoon Rhythm Game Club of Seogwipo, Members", "kind": "oidc"},
        {"id": "wide", "name": "서귀포시 오후의 리듬게임 동호회 정회원과 준회원 통합 로그인", "kind": "oidc"}, stub.CLUB]


def labels(root):
    """The words on show in the window, in no order."""
    return [w.cget("text") for w in shots.widgets_of(root) if isinstance(w, tk.Label) and w.winfo_ismapped()
            and w.cget("text")]


def buttons(root):
    """The buttons on show in the window, by their words."""
    return {w.words: w for w in shots.widgets_of(root) if isinstance(w, widgets.Button) and w.winfo_ismapped()}


def listening(port):
    with socket.socket() as probe:
        probe.settimeout(2)
        return probe.connect_ex(("127.0.0.1", port)) == 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True)
    parser.add_argument("--lang", default="en")
    parser.add_argument("--size", default="1180x760")
    # Only the pictures the sizes differ in: the form, the wait and the failures, on the page and in the guide.
    parser.add_argument("--short", action="store_true")
    args = parser.parse_args()
    if not safety.on_virtual_display():
        sys.exit("refusing: this opens windows; run it through client/tests/ui/run.sh")
    shots.FIELD_OUT = args.out
    os.makedirs(args.out, exist_ok=True)
    # The collector on the window's thread only (shots.collect at each settle), as shots.py runs.
    import gc
    gc.disable()
    home = tempfile.mkdtemp()
    os.environ["HOME"] = home
    os.environ["OPENDMTQ_CLIENT_DIR"] = os.path.join(home, "client")
    os.environ["XDG_DATA_HOME"] = os.path.join(home, "local")
    player = os.path.join(home, "player", "fake_player.py")
    os.makedirs(os.path.dirname(player))
    with open(player, "w", encoding="utf-8") as f:
        f.write(FAKE_PLAYER)
    os.environ["OPENDMTQ_PLAYER"] = player
    os.environ["OPENDMTQ_INSTALL_ROOT"] = shots.fake_install(home)
    site = stub.Site().start()
    other = stub.Site().start()
    from opendmtq_client import actions, i18n, sso
    from opendmtq_client import state as st
    from opendmtq_client.app import LauncherApp
    tag = "%s-%s" % (args.lang, args.size)
    problems = []

    # The browser: what it was given to open, and what it then does ("look": the player is on the provider's page; "go":
    # it follows the address to its end; None: this PC has none).
    browser = {"does": "look", "opened": [], "pages": []}

    def open_url(url):
        if browser["does"] is None:
            raise OSError(2, "no browser was found")
        browser["opened"].append(url)
        if browser["does"] == "go":
            threading.Thread(target=lambda: browser["pages"].append(stub.browse(url)), daemon=True).start()

    actions.open_url = open_url

    def expect(good, name, words):
        if not good:
            problems.append("%s_%s: %s" % (tag, name, words))

    def launcher(providers, guide_done=True, with_app=True):
        """The launcher on the stand-in, not signed in, with its app, at the run's size."""
        site.providers = providers
        s = st.LauncherState()
        s.language = args.lang
        s.guide_done = guide_done
        s.save()
        actions.connect(s, site.url)
        if with_app:
            actions.sign_in(s, stub.ACCOUNT, stub.PASSWORD)
            actions.get_app(s)
            s.forget_sign_in(s.server())
            s.server().update(account=None)
        s.save()
        made = LauncherApp(s)
        made.root.geometry("%s+0+0" % args.size)
        shots.take_keyboard(made)
        shots.settle(made)
        return made

    def close(made):
        """A window closed, its timers first (they would call widgets that are gone)."""
        made.cancel_sign_in()
        for job in made.root.tk.splitlist(made.root.tk.call("after", "info")):
            made.root.after_cancel(job)
        made.root.destroy()

    app = launcher(None)
    w = app.words
    words_with = lambda name: w("online.signin.with", name=name)  # noqa: E731

    def snap(name):
        shots.settle(app)
        full = "%s_signin-%s" % (tag, name)
        shots.shot(app.root, args.out, full)
        shots.measure(app, full, problems)
        # The form's controls start on one line: the fields, Sign in under them, the first of the providers' buttons.
        starts = {}
        for widget in shots.widgets_of(app.root):
            if isinstance(widget, (widgets.Field, widgets.ButtonLines)) and widget.winfo_viewable():
                starts[str(widget)] = widget.winfo_rootx()
            elif isinstance(widget, widgets.Button) and widget.winfo_viewable() and widget.words == w("online.signin") and \
                    any(isinstance(x, widgets.Field) and x.winfo_viewable() for x in shots.widgets_of(app.root)):
                starts[str(widget)] = widget.winfo_rootx()
        expect(len(set(starts.values())) <= 1, name, "the form's controls start at %r" % sorted(set(starts.values())))
        return full

    def clean(name):
        """Nothing of what stood there before shows between the rows on show: the page made anew, off the screen, looks the
        same pixel for pixel (but for the field with the keyboard, whose caret blinks)."""
        from PIL import ImageChops, ImageGrab
        pictures = []
        for again in (False, True):
            if again:
                app.go("online")
            shots.settle(app)
            shots.wait_out(app.root, 0.3)
            x, y = app.body.winfo_rootx(), app.body.winfo_rooty()
            picture = ImageGrab.grab(bbox=(x, y, x + app.body.winfo_width(), y + app.body.winfo_height()),
                                     xdisplay=os.environ["DISPLAY"]).convert("RGB")
            for entry in shots.entries(app):
                at = (entry.winfo_rootx() - x - 12, entry.winfo_rooty() - y - 12)
                picture.paste((0, 0, 0), (*at, at[0] + entry.winfo_width() + 80, at[1] + entry.winfo_height() + 24))
            pictures.append(picture)
        left = ImageChops.difference(*pictures).getbbox()
        expect(left is None, name, "something of the rows before shows at %r" % (left,))

    def form(providers, name):
        """The Online page's form with the providers as the server lists them."""
        site.providers = providers
        app.cancel_sign_in()
        app.signin_failed = app.signin_typed = None
        app.state.forget_sign_in(app.state.server())
        app.state.server().update(account=None, provider=None, providers=[])
        app.go("online")
        app.refresh_checks(force=True)
        shots.settle(app)
        if name:
            snap(name)

    def wait_for(test, seconds=15.0):
        end = time.time() + seconds
        while time.time() < end and not test():
            app.root.update()
            time.sleep(0.02)
        shots.settle(app)
        return test()

    def press(provider, does="look", answer="ok"):
        """A provider's button pressed, the browser doing `does`, the provider ending with `answer`."""
        browser["does"], site.provider_answer = does, answer
        before = len(browser["opened"])
        shots.button(app, words_with(provider["name"])).press()
        wait_for(lambda: len(browser["opened"]) > before or app.browser_signin is None or not app.browser_signin["opened"])

    def signed_in():
        return app.state.signed_in(app.state.server())

    # ------------------------------------------------------------------------------------ the form

    form(None, "none")
    plain = {"labels": sorted(labels(app.root)), "buttons": sorted(buttons(app.root))}
    expect(w("online.signin.hint") in labels(app.root), "none", "the form does not say whose ID it takes")
    form([], None)
    expect(plain == {"labels": sorted(labels(app.root)), "buttons": sorted(buttons(app.root))}, "none",
           "a server that lists no provider shows another form than one from before them")
    for listed, name in ((ONE, "one"), (THREE, "three"), (SEVEN, "seven"), (LONG, "long")):
        form(listed, name)
        offered = [b for b in buttons(app.root).values() if isinstance(b.master, widgets.ButtonLines)]
        expect(len(offered) == len(listed), name, "%d buttons for %d providers" % (len(offered), len(listed)))
        if name != "long":
            expect([b.words for b in offered] == [words_with(p["name"]) for p in listed], name,
                   "the providers' buttons say %r" % [b.words for b in offered])
        lines = offered[0].master
        for b in offered:
            expect(b.winfo_rootx() + b.winfo_width() <= lines.winfo_rootx() + lines.winfo_width() and
                   b.winfo_rooty() + b.winfo_height() <= lines.winfo_rooty() + lines.winfo_height(), name,
                   "%r runs out of its lines" % b.words)
            # A finger's target: as tall as every button of the launcher, none nearer to the next than its gap.
            expect(b.winfo_height() >= app.ui.px(36), name, "%r is %d px tall" % (b.words, b.winfo_height()))
    form([stub.DIRECTORY], "directory")
    said = w("online.signin.hint_form", names=stub.DIRECTORY["name"])
    expect(said in labels(app.root), "directory", "the form does not say that it takes the directory's ID")
    expect(not [b for b in buttons(app.root).values() if isinstance(b.master, widgets.ButtonLines)], "directory",
           "a directory has a button of its own")
    form(ONE + [stub.DIRECTORY], "both")

    if not args.short:
        # The list changes while the player types: the buttons follow, what is typed stays.
        form(None, None)
        fields = shots.entries(app)
        fields[1].insert(0, "player1")
        fields[2].insert(0, "pass-12")
        for listed, count in ((THREE, 3), (ONE, 1), (None, 0), (ONE + [stub.DIRECTORY], 1)):
            site.providers = listed
            app.refresh_checks(force=True)
            shots.settle(app)
            offered = [b for b in buttons(app.root).values() if isinstance(b.master, widgets.ButtonLines)]
            expect(len(offered) == count, "list-changed", "%d buttons for %d providers" % (len(offered), count))
            now = shots.entries(app)
            expect([e.get() for e in now[1:3]] == ["player1", "pass-12"] and now[1] is fields[1], "list-changed",
                   "what was typed did not stay: %r" % [e.get() for e in now[1:3]])
        expect(said in labels(app.root), "list-changed", "the line under Sign in did not follow the list")

        # Tab: the ID, the password, Show, Sign in, then the providers in their order.
        form(THREE, None)
        start = shots.entries(app)[1]
        start.focus_force()
        app.root.update()
        order, widget = [], start
        for _ in range(8):
            widget = widget.tk_focusNext()
            order.append(widget)
        wanted = [shots.entries(app)[2], None, shots.button(app, w("online.signin"))] + [
            shots.button(app, words_with(p["name"])) for p in THREE]
        expect(all(b is None or a is b for a, b in zip(order, wanted)), "keyboard", "Tab goes %r" % [str(o) for o in order])
        # Enter on a provider's button is its press.
        browser["does"], site.provider_answer = "look", "ok"
        last = shots.button(app, words_with(THREE[1]["name"]))
        last.focus_force()
        app.root.update()
        snap("keyboard")
        last.event_generate("<Return>")
        expect(wait_for(lambda: app.browser_signin is not None), "keyboard", "Enter on a provider's button does nothing")
        expect(app.browser_signin and app.browser_signin["provider"]["id"] == THREE[1]["id"], "keyboard",
               "Enter took another provider")

    # ------------------------------------------------------------------------------------ the wait

    form(THREE, None)
    shots.entries(app)[1].insert(0, "player1")
    press(stub.CLUB)
    snap("waiting")
    going = app.browser_signin
    expect(going is not None and w("online.signin.waiting", name="Club ID") in labels(app.root), "waiting",
           "the wait does not say what to do: %r" % labels(app.root))
    if going is not None:
        port = going["flow"].port
        expect(browser["opened"][-1] == going["flow"].address, "waiting", "the browser was given another address")
        expect(listening(port), "waiting", "nothing listens for the browser")
        expect(app.root.focus_get() is shots.button(app, w("online.signin.reopen")), "waiting",
               "the keyboard is not on %r" % w("online.signin.reopen"))
        # Again at once opens nothing more (at once by the clock, however long this computer took over the picture); after a moment it does.
        count = len(browser["opened"])
        going["at"] = time.monotonic()
        shots.button(app, w("online.signin.reopen")).press()
        shots.wait_out(app.root, 0.2)
        going["at"] -= 5
        shots.button(app, w("online.signin.reopen")).press()
        wait_for(lambda: len(browser["opened"]) > count)
        expect(browser["opened"][count:] == [going["flow"].address], "waiting",
               "Open the browser again opened %d" % (len(browser["opened"]) - count))
        shots.button(app, w("online.signin.copy")).press()
        expect(app.root.clipboard_get() == going["flow"].address, "copied", "the address is not on the clipboard")
        snap("copied")
        expect(w("online.signin.copied") in labels(app.root), "copied", "Copy says nothing")
        shots.button(app, w("common.cancel")).press()
        expect(wait_for(lambda: not listening(port), 3), "cancelled", "something listens after Cancel")
        fields = shots.entries(app)
        expect(len(fields) == 3 and fields[1].get() == "player1", "cancelled", "the ID typed is not there after Cancel")
        snap("cancelled")
        clean("cancelled")
        expect(not [t for t in labels(app.root) if t == w("status.error")], "cancelled", "Cancel is said as a failure")
    # A PC with no browser to open the address with.
    press(stub.CLUB, does=None)
    snap("no-browser")
    expect(w("online.signin.no_browser") in labels(app.root), "no-browser", "a browser that did not open is not said")
    expect(app.root.focus_get() is shots.button(app, w("online.signin.copy")), "no-browser",
           "the keyboard is not on %r" % w("online.signin.copy"))
    # The address copied, opened in a browser by hand: the sign-in goes on.
    site.provider_answer = "ok"
    site.exchange_takes = 1.5
    address = app.browser_signin["flow"].address
    threading.Thread(target=lambda: browser["pages"].append(stub.browse(address)), daemon=True).start()
    expect(wait_for(lambda: app.browser_signin is None or app.browser_signin["coming"]), "finishing", "nothing came")
    snap("finishing")
    expect(w("online.signing") in labels(app.root), "finishing", "the wait for the server is not said")
    expect(wait_for(signed_in), "done", "no sign-in came of the browser")
    site.exchange_takes = 0
    snap("done")
    expect(stub.LINKED_ACCOUNT in labels(app.root), "done", "who is signed in is not said")
    expect(app.browser_signin is None, "done", "the wait did not end")
    expect(app.status_text != w("status.signed_in", account=stub.LINKED_ACCOUNT), "done",
           "said twice, in the row and on the status line")

    # Signed out: the way back in is the provider's button, under the keyboard, and lit while PLAY is not.
    shots.button(app, w("online.signout")).press()
    shots.settle(app)
    back = shots.button(app, words_with("Club ID"))
    expect(app.root.focus_get() is back, "again", "the keyboard is not on the provider signed in with")
    expect(shots.entries(app)[1].get() == "", "again", "the form has the provider's account for an ID")
    expect(app.status_text == w("status.not_signed"), "again", "signed out, the launcher says %r" % app.status_text)
    expect(back in app.main_buttons and shots.button(app, w("online.signin")) not in app.main_buttons, "again",
           "the provider's button is not the page's main action")
    snap("again")
    clean("again")

    # -------------------------------------------------------------------------------- how it ends

    # The longest line first, then each end a player can meet.
    ends = [("no_free_id", "no-id"), ("rules_refuse", "not-allowed"), ("no_account", "no-account"), ("account_off", "off"),
            ("person_locked", "locked"), ("cancelled", "turned-back"), ("refused", "refused"), ("down", "provider-down"),
            ("ran_out", "expired")]
    for answer, name in ends[:1] if args.short else ends:
        form(THREE, None)
        press(stub.CLUB, does="go", answer=answer)
        expect(wait_for(lambda: app.browser_signin is None), name, "the wait did not end")
        text = w.error(actions.srv.refusal(answer, "Club ID"))
        expect(text in labels(app.root), name, "not said: %r" % text)
        expect(app.status_text != text, name, "said twice, in the form and on the status line")
        another = [b for b in shots.widgets_of(app.root) if isinstance(b, widgets.Button) and b.winfo_ismapped()
                   and b.words == w("online.signin.another", name="Club ID")]
        expect(len(another) == (answer in sso.ANOTHER), name, "the button for another account: %r" % another)
        snap(name)
        clean(name)
    # The account refused, by its name; and the service asked for another one, which signs the player in.
    form(THREE, None)
    site.who = "yuna.s"
    press(stub.CLUB, does="go", answer="rules_refuse")
    expect(wait_for(lambda: app.browser_signin is None), "not-allowed-who", "the wait did not end")
    expect(w("error.sso.not_allowed.who", name="Club ID", who="yuna.s") in labels(app.root), "not-allowed-who", "not said whose account")
    snap("not-allowed-who")
    clean("not-allowed-who")
    site.who, site.provider_answer = "", "ok"
    shots.button(app, w("online.signin.another", name="Club ID")).press()
    expect(wait_for(signed_in), "another", "another account does not sign in")
    expect(site.starts[-1].get("other") == "1", "another", "the service was not asked for another account")
    # Banned: the exchange's own answer, with the owner's reason.
    form(THREE, None)
    site.exchange = (403, {"error": "banned", "reason": "Made-up scores", "until": 1999999999})
    press(stub.CLUB, does="go")
    expect(wait_for(lambda: app.browser_signin is None), "banned", "the wait did not end")
    expect([t for t in labels(app.root) if "Made-up scores" in t], "banned", "the owner's reason is not said")
    snap("banned")
    site.exchange = None
    # A password sign-in after it: what the browser's ended with gives way.
    fields = shots.entries(app)
    fields[1].insert(0, stub.ACCOUNT)
    fields[2].insert(0, stub.PASSWORD)
    shots.button(app, w("online.signin")).press()
    app.root.update()
    expect(not [t for t in labels(app.root) if "Made-up scores" in t], "banned", "an old failure stays under a new try")
    expect(wait_for(signed_in), "banned", "the password does not sign in")

    # Nothing came back in time; the server gone while the browser had it.
    form(THREE, None)
    wait = sso.WAIT
    sso.WAIT = 1
    press(stub.CLUB)
    expect(wait_for(lambda: app.browser_signin is None, 6), "timed-out", "the wait has no end")
    expect(w("error.sso.timeout", name="Club ID", m=1) in labels(app.root), "timed-out", "the end of the wait is not said")
    snap("timed-out")
    sso.WAIT = wait

    # From another page the status line says it: a failure until the player acts, a sign-in in passing.
    form(THREE, None)
    press(stub.CLUB)
    flow = app.browser_signin["flow"]
    app.go("play")
    shots.settle(app)
    threading.Thread(target=lambda: stub.browse("http://127.0.0.1:%d/done?error=not_allowed&provider=club&state=%s"
                                                          % (flow.port, flow.mark)),
                     daemon=True).start()
    wait_for(lambda: app.browser_signin is None)
    expect(app.status_text == w("error.sso.not_allowed", name="Club ID") and app.status_sticky, "elsewhere-refused",
           "the status line says %r" % app.status_text)
    snap("elsewhere-refused")
    app.nav_go("online")
    shots.settle(app)
    expect(w("error.sso.not_allowed", name="Club ID") in labels(app.root), "elsewhere-refused",
           "the form does not say how the sign-in ended")
    press(stub.CLUB)
    address = app.browser_signin["flow"].address
    app.go("screen")
    threading.Thread(target=lambda: stub.browse(address), daemon=True).start()
    expect(wait_for(signed_in), "elsewhere-done", "no sign-in came of the browser")
    expect(app.status_text == w("status.signed_in", account=stub.LINKED_ACCOUNT), "elsewhere-done",
           "the status line says %r" % app.status_text)
    snap("elsewhere-done")

    if not args.short:
        # The language switched while the browser has it: the same wait in the other language.
        form(THREE, None)
        press(stub.CLUB)
        flow = app.browser_signin["flow"]
        swapped = "ko" if args.lang == "en" else "en"
        app.set_language(swapped)
        shots.settle(app)
        expect(i18n.Words(swapped)("online.signin.waiting", name="Club ID") in labels(app.root), "language",
               "the wait is not in the other language")
        expect(listening(flow.port), "language", "the language ended the wait")
        app.set_language(args.lang)
        shots.settle(app)
        # Another server chosen: the wait for the first one's browser is over.
        actions.connect(app.state, other.url, change=lambda change: change())
        app.state.current = other.url
        app.refresh_checks()
        app.follow_page("online")
        expect(wait_for(lambda: not listening(flow.port), 3), "other-server", "the old server's sign-in still waits")
        expect(app.browser_signin is None, "other-server", "the old server's sign-in is still on show")
        actions.forget(app.state, other.url)
        app.state.current = site.url
        app.refresh_checks()
        # The window closed: nothing listens.
        form(THREE, None)
        press(stub.CLUB)
        flow = app.browser_signin["flow"]
        app.close()
        end = time.time() + 3
        while time.time() < end and listening(flow.port):
            time.sleep(0.05)
        expect(not listening(flow.port), "closed", "something listens after the window closed")
    else:
        close(app)

    # ------------------------------------------------------------------------------------ the guide

    app = launcher(SEVEN, guide_done=False, with_app=False)
    w = app.words
    app.guide.next()
    shots.settle(app)
    wait_for(lambda: not app.guide.checking)
    app.guide.next()
    snap("guide-seven")
    expect(app.sign_in_on_show(), "guide", "SIGN IN is not the step on show")
    press(stub.CLUB)
    snap("guide-waiting")
    expect(not app.guide.next_button.enabled, "guide-waiting", "Next goes on without a sign-in")
    address = app.browser_signin["flow"].address
    site.provider_answer = "rules_refuse"
    threading.Thread(target=lambda: stub.browse(address), daemon=True).start()
    wait_for(lambda: app.browser_signin is None)
    expect(w("error.sso.not_allowed", name="Club ID") in labels(app.root), "guide-refused", "the refusal is not said")
    snap("guide-refused")
    press(stub.CLUB, does="go")
    expect(wait_for(signed_in), "guide-done", "no sign-in came of the browser")
    expect(app.guide.next_button.enabled, "guide-done", "Next does not go on after the sign-in")
    snap("guide-done")
    close(app)
    if not args.short:
        app = launcher([stub.DIRECTORY], guide_done=False, with_app=False)
        app.guide.next()
        wait_for(lambda: not app.guide.checking)
        app.guide.next()
        snap("guide-directory")
        close(app)

    site.stop()
    other.stop()
    with open(os.path.join(args.out, "problems-signin-%s.txt" % tag), "w", encoding="utf-8") as f:
        f.write("\n".join(problems))
    for p in problems:
        print("FAIL", p)
    print("sign-in %s: %d problems" % (tag, len(problems)))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
