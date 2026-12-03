"""The launcher's tools that change or delete what OpenDMTQ keeps on this PC: Repair, Clear game data, Start over and
Uninstall on the Help page, and the launcher's own update on the Launcher page.

Each waits while the files it changes are in use (app.files_in_use) and asks before it removes anything; the slow
part (counting, deleting, comparing, downloading) runs on a worker thread under a dialog that says what is under way,
and the window cannot be closed until it is done. The command line has the same tools (main.py), the deleting itself
is removal.py's and actions.py's.
"""

import logging
import threading

from opendmtq_client import actions, dialogs, i18n, updates

log = logging.getLogger("opendmtq_client")


# The line under a dialog at work, by its title's words: what comes of the work (a count has none). The UI checks draw
# these dialogs from it as well.
WORKING_DETAIL = {"help.repair.working": "help.repair.working.detail",
                  "help.uninstall.working": "help.uninstall.working.detail"}


def _in_background(app, message, job, then, detail=None):
    """Run job() on a worker thread under a dialog that says what is under way (and, with `detail`, what comes of it),
    then then(result, error) on the window's thread with the dialog gone. The window is not closed meanwhile: the work
    would stop half done."""
    app.dialog = dialogs.Dialog(app.root, app.ui, "info", message, message, detail=detail, progress=True)
    app.keep_open = True

    def work():
        try:
            result, error = job(), None
        except Exception as e:  # noqa: BLE001  (shown in a dialog, never swallowed)
            log.exception("%s failed", job.__name__)
            result, error = None, e
        app.post(lambda: finished(result, error))

    def finished(result, error):
        app.keep_open = False
        if app.dialog is not None:
            app.dialog.close(None)
            app.dialog = None
        # A step of its own, out of the task pump: a question then() asks (after a count) waits for its answer, and the
        # pump would hand the window nothing from the other worker threads meanwhile.
        app.root.after(0, lambda: then(result, error))

    threading.Thread(target=work, daemon=True, name=job.__name__).start()


def save_report(app):
    """Save a report: the zip made on a worker thread under a dialog that says so (the player may take a few seconds to
    list the sound devices), then Explorer with the zip chosen in its folder, and a dialog that names it and says what
    was left out. Nothing it reads is changed, so it never waits for a game or a download."""
    import os
    from opendmtq_client import report
    w = app.words
    # The sound devices the Sound page listed already, when it did: the player is not asked again.
    devices = app.devices

    def make_report():
        return report.make(app.state, devices=devices)

    def done(result, error):
        if error is not None:
            dialogs.tell(app, "error", w("help.report"), w("help.report.failed"), w.error(error))
            return
        path, left = result
        # In its folder, chosen, as Help's logs open: the file a person attaches next.
        actions.show_file(path)
        dialogs.tell(app, "info", w("help.report"), w("help.report.done", name=os.path.basename(path)),
                     w("help.report.done.detail", folder=os.path.dirname(path), left=report.left_words(w, left)))

    _in_background(app, w("help.report.working"), make_report, done)


def _not_now(app):
    """True, said on the status line, while the files these tools change are in use (app.files_in_use): the game runs,
    from this window or the command line, or PLAY or a download is under way."""
    if app.files_in_use():
        app.set_status(i18n.Said("help.reset.busy"), "warn")
        return True
    return False


def start_over(app):
    """Start over: after a question, every server's app goes and the launcher is as at a first start, the guide next
    in the language it speaks now (actions.reset)."""
    w = app.words
    if _not_now(app):
        return
    if not dialogs.ask(app, "danger", w("help.reset.title"), w("help.reset.ask"), w("help.reset.detail"),
                       w("help.reset.confirm")):
        return
    # A sign-in waiting for the browser goes with the server it was for.
    app.cancel_sign_in()
    actions.reset(app.state)
    app.state.save()
    app.devices = None
    # No server is known any more: the guide's address field starts empty, whatever was typed before.
    app.address_draft = None
    app.page = "play"
    app.show()


def repair_program(app):
    """Repair: the program's files compared with the installed package, what is missing or changed put back."""
    from opendmtq_client import repair
    w = app.words
    if _not_now(app):
        return

    def done(result, error):
        if error is not None:
            dialogs.tell(app, "error", w("help.repair"), w("help.repair.failed"), w.error(error))
        elif result.failed:
            dialogs.tell(app, "warn", w("help.repair"), w("help.repair.partly"),
                         w("help.repair.partly.detail", n=result.restored, failed=len(result.failed)))
        elif result.restored:
            # The running launcher goes on with the files it loaded; its next start reads the ones put back. One file put
            # back is said as one (before: "Files put back: 1. Some are the launcher's own").
            detail = ("help.repair.done.restart.one" if result.restored == 1 else "help.repair.done.restart") \
                if result.needs_restart else "help.repair.done.detail"
            dialogs.tell(app, "info", w("help.repair"), w("help.repair.done"), w(detail, n=result.restored))
        else:
            dialogs.tell(app, "info", w("help.repair"), w("help.repair.fine"),
                         w("help.repair.fine.detail", n=result.checked))
        # The player may be back.
        app.refresh_checks()

    # What the check puts back, said under it while it works.
    _in_background(app, w("help.repair.working"), repair.run, done, detail=w(WORKING_DETAIL["help.repair.working"]))


def clear_game_data(app):
    """Clear game data: the games' folders emptied but for the id this PC plays by, after a question that says how
    much goes."""
    from opendmtq_client import removal
    w = app.words
    if _not_now(app):
        return

    def counted(size, error):
        if error is not None:
            dialogs.tell(app, "error", w("help.clear"), w("failed.message"), w.error(error))
            return
        if not size:
            app.set_status(i18n.Said("help.clear.none"), "normal", transient=True)
            return
        said = removal.megabytes(size)
        if not dialogs.ask(app, "danger", w("help.clear"), w("help.clear.ask"), w("help.clear.detail", size=said),
                           w("help.clear.confirm")):
            return

        def done(failed, error):
            if error is not None:
                dialogs.tell(app, "error", w("help.clear"), w("help.clear.partly"), w.error(error))
            elif failed:
                dialogs.tell(app, "warn", w("help.clear"), w("help.clear.partly"),
                             w("help.clear.partly.detail", n=len(failed), path=failed[0]))
            # The player's log went with the rest: its row comes back once the game has run.
            if app.page == "help":
                app.go("help")
            if error is None and not failed:
                # Said after the page is drawn again, whose ready check would otherwise take the line at once.
                app.set_status(i18n.Said("help.clear.done", size=said), "ok", sticky=True)

        _in_background(app, w("help.clear.working"), removal.clear_game_data, done)

    # Counted at the press, as the game adds to its data each time it runs; on a worker thread, as a game's thousands
    # of files take a while on a disk that has not read them lately, and the window would stop answering meanwhile.
    _in_background(app, w("help.counting"), removal.game_data_size, counted)


def uninstall_program(app):
    """Uninstall: a question with two ways, the data kept or deleted with the program; then Velopack's uninstaller
    starts and the window closes for it."""
    from opendmtq_client import removal
    w = app.words
    if _not_now(app):
        return

    def start(delete_all=False):
        try:
            # After Delete all, Velopack's log of the uninstall goes with the program too (removal.uninstall).
            removal.uninstall(delete_all=delete_all)
        except Exception as e:  # noqa: BLE001  (Update.exe that did not start: said, and the window stays)
            log.exception("the uninstaller did not start")
            dialogs.tell(app, "error", w("help.uninstall"), w("help.uninstall.failed"),
                         w("help.uninstall.failed.detail", error=w.error(e)))
            return
        app.leave()

    def deleted(failed, error):
        # From here on the window writes nothing, whatever the player does next (closing it during a dialog below too):
        # its copy of the settings, sign-ins and all, would bring the deleted folder back.
        app.state.discarded = True
        if error is not None:
            # Nothing is uninstalled after a deletion that stopped half way: the player can choose again.
            dialogs.tell(app, "error", w("help.uninstall"), w("help.uninstall.failed"), w.error(error))
            return
        if failed:
            dialogs.tell(app, "warn", w("help.uninstall"), w("help.uninstall.left"),
                         w("help.uninstall.left.detail", n=len(failed), folder=removal.data_root()))
        start(delete_all=True)

    def counted(total, error):
        if error is not None:
            dialogs.tell(app, "error", w("help.uninstall"), w("failed.message"), w.error(error))
            return
        # Cancel first and the ring on it: Enter alone removes nothing.
        choice = dialogs.choose(app, "danger", w("help.uninstall"), w("help.uninstall.ask"),
                                w("help.uninstall.detail", size=removal.megabytes(total)),
                                # Keep data the plain metal beside the red of deleting everything for good: the one
                                # coloured button is the one that removes (before, Keep data was filled yellow).
                                [(w("help.uninstall.keep"), "keep", "neutral"),
                                 (w("help.uninstall.all"), "all", "danger")])
        if choice == "keep":
            # Written before the uninstaller starts: it closes what runs from the program's folder, this window too.
            app.state.save()
            start()
        elif choice == "all":
            # What follows the deleting: the launcher closes and the uninstaller takes the program.
            _in_background(app, w("help.uninstall.working"), removal.delete_everything, deleted,
                           detail=w(WORKING_DETAIL["help.uninstall.working"]))

    # What Delete all would free, counted on a worker thread first (the games' folders may hold thousands of files).
    _in_background(app, w("help.counting"), removal.everything_size, counted)


def update_launcher(app, result):
    """The Launcher page's Update to vX: the update downloads under the launcher's own dialog, then the launcher closes
    and Velopack puts it in without a window of its own and starts the new launcher. False, and nothing started, while
    a game runs (from this window or the command line): the update replaces the player's files under it."""
    w = app.words
    if app.files_in_use():
        return False
    app.dialog = dialogs.Dialog(app.root, app.ui, "info", w("about.updating.title"),
                                w("about.updating.message", v=result.version), w("about.updating.detail"),
                                progress=True)
    # The window stays until the update is in Velopack's hands: closing it now would end the download.
    app.keep_open = True

    def work():
        try:
            updates.apply(result)
        except Exception as e:  # noqa: BLE001  (shown, never swallowed)
            # Velopack's own words, with where they came from, go to the log; the dialog says the failure by its kind.
            log.exception("the update failed")
            app.post(lambda error=e: failed(error))
            return
        log.info("closing for the update to %s", result.version)
        app.post(done)

    def done():
        app.keep_open = False
        app.close()

    def failed(error):
        app.keep_open = False
        if app.dialog is not None:
            app.dialog.close(None)
            app.dialog = None
        if isinstance(error, updates.UpdateError):
            # Refused or not downloaded (updates.py): its own words, and why when a download failed by a kind of its own.
            detail = i18n.sentences(w.error(error), w.fault(error.__cause__) if error.__cause__ is not None else "")
        else:
            # What failed, and under it why when its kind is known (i18n Words.fault): nothing of Velopack's own words.
            detail = w.fault(str(error)) or None
        dialogs.tell(app, "error", w("about.update_failed.title"), w("about.apply_failed"), detail)

    threading.Thread(target=work, daemon=True, name="update").start()
    return True
