"""The page the PC's browser ends on after a sign-in through it (browser_signin.py): what came of it, in the launcher's
language and look.

One file with everything in it: the wordmark and the title are the launcher's own drawings (art.py), as pictures inside the
page; the colours and the card's cut corner are theme.py's and the site's. It asks nothing of anyone, runs no script and
closes no tab: the player closes it.
"""

import base64
import hashlib
import html
import io

from opendmtq_client import art, theme

# The card as wide as the site's sign-in, its corner cut as every card's (logical pixels).
WIDTH, CUT = 440, 16
# Every drawing at twice its size on the page, sharp on a screen at 200 %.
SHARP = 2

STYLE = """
:root { color-scheme: dark; }
* { box-sizing: border-box; }
body { margin: 0; min-height: 100vh; display: flex; flex-direction: column; align-items: center; justify-content: center;
  gap: 24px; padding: 32px 16px 12vh; color: %(text)s; background-color: %(field)s;
  background-image: radial-gradient(ellipse 70%% 420px at 50%% -80px, rgba(140, 242, 61, 0.15), transparent 70%%),
    radial-gradient(circle, rgba(255, 255, 255, 0.045) 1px, transparent 1.3px);
  background-size: 100%% 100%%, 6px 6px; background-repeat: no-repeat, repeat;
  font: 15px/1.6 Pretendard, "Segoe UI", "Malgun Gothic", "Apple SD Gothic Neo", "Noto Sans KR", system-ui, sans-serif; }
img { display: block; max-width: 100%%; height: auto; }
.card { width: 100%%; max-width: %(width)dpx; padding: 1px; background: %(hairline)s;
  clip-path: polygon(0 0, calc(100%% - %(cut)dpx) 0, 100%% %(cut)dpx, 100%% 100%%, 0 100%%); }
.face { padding: 24px 24px 26px; background: %(deck)s; box-shadow: inset 0 1px 0 %(rim)s;
  clip-path: polygon(0 0, calc(100%% - %(cut)dpx) 0, 100%% %(cut)dpx, 100%% 100%%, 0 100%%); }
h1 { margin: 0; }
p { margin: 0; overflow-wrap: anywhere; text-wrap: pretty; word-break: keep-all; }
.said { display: flex; gap: 10px; margin-top: 14px; }
.said i { flex: none; width: 9px; height: 9px; margin-top: 8px; border-radius: 50%%; background: %(ok)s; }
.said i.bad { background: %(bad)s; }
.said i.warn { background: none; border: 2px solid %(warn)s; }
.then { margin-top: 8px; padding-left: 19px; color: %(muted)s; font-size: 14px; }
""" % {"text": theme.TEXT, "field": theme.BG, "deck": theme.PANEL, "hairline": theme.HAIRLINE, "rim": theme.RIM,
       "ok": theme.OK, "bad": theme.BAD, "warn": theme.WARN, "muted": theme.MUTED, "width": WIDTH, "cut": CUT}

# The page may use its own style and its own pictures and nothing else at all: no script, no form, no frame round it.
POLICY = ("default-src 'none'; style-src 'sha256-%s'; img-src data:; base-uri 'none'; form-action 'none'; "
          "frame-ancestors 'none'" % base64.b64encode(hashlib.sha256(STYLE.encode("utf-8")).digest()).decode("ascii"))


def _picture(image, alt):
    """A drawing as a picture of the page, at half its pixels (SHARP), with the words it stands for."""
    data = io.BytesIO()
    image.save(data, "PNG", optimize=True)
    return '<img src="data:image/png;base64,%s" width="%d" height="%d" alt="%s">' % (
        base64.b64encode(data.getvalue()).decode("ascii"), round(image.width / SHARP), round(image.height / SHARP),
        html.escape(alt, quote=True))


def page(words, tone, line):
    """The whole page: signed in (`tone` "ok") or not ("warn", "bad": sso.tone), the line that says more, with the lamp of
    its tone as the PC client shows it, and the way back, in the language of `words` (an i18n.Words)."""
    title = words("signin.page.title.ok" if tone == "ok" else "signin.page.title.no")
    # Into the green where the player is signed in, else white to its foot.
    drawn, _baseline = art.page_title(title, SHARP, 34, theme.OK if tone == "ok" else theme.TEXT)
    icon = io.BytesIO()
    art.mark(32).save(icon, "PNG")
    return ("""<!DOCTYPE html>
<html lang="%(lang)s">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>%(title)s · OpenDMTQ</title>
<link rel="icon" href="data:image/png;base64,%(icon)s">
<style>%(style)s</style>
</head>
<body>
%(brand)s
<main class="card"><div class="face">
<h1>%(heading)s</h1>
<p class="said"><i class="%(tone)s"></i><span>%(line)s</span></p>
<p class="then">%(then)s</p>
</div></main>
</body>
</html>
""" % {"lang": words.language, "title": html.escape(title), "icon": base64.b64encode(icon.getvalue()).decode("ascii"),
       "style": STYLE, "brand": _picture(art.brand(SHARP, "", 30), "OpenDMTQ"), "heading": _picture(drawn, title),
       "tone": tone, "line": html.escape(str(line)), "then": html.escape(words("signin.page.then"))})
