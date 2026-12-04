"""The API's routes for the command line on the server PC (cli/opendmtq_cli/game.py): called in this program by their names, with no
HTTP, no token and the server not running, and answering as they do there: the same checks, the same words, and the same line in the log
of changes, by the command that made it."""

from flask import g

from . import api, api_routes, core


def call(name, who, parts=None, body=None):
    """One route: name as the route table has it (api_routes), parts the path's own, body what it takes, in its query where it has no body. who:
    how the log of changes names the one who asked. {"ok": True, "answer"}, or {"ok": False, "code", "says"} where it was refused."""
    route = api_routes.by_name()[name]
    sent = {} if body is None else {"json": body} if route.body else {"query_string": body}
    with core.app.test_request_context(core.API_V1 + route.path.replace("{", "").replace("}", ""), method=route.method, **sent):
        # api_here: what is asked comes from this program and not over the network, with no token to pass.
        g.api_who, g.api_here = who, True
        # The response as the app sends it: the changes are noted at its end (core.note_changes).
        response = core.app.process_response(core.app.make_response(api.dispatch(route, **(parts or {}))))
        answer = response.get_json()
        if response.status_code >= 400:
            return {"ok": False, "code": answer["error"]["code"], "says": answer["error"]["message"]}
        return {"ok": True, "answer": answer}
