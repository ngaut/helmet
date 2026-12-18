"""The badge's apps as Jarvis's tool (badge_app) and the admin API's app actions: they act on the
badge through scripts.py (the program it runs) and apps.py (what it keeps)."""
import logging
import time

from . import apps
from .scripts import _target, _write, compose, settled, sha, try_on, wanted

log = logging.getLogger("jarvis.badge_tools")


async def app_action(ctx, sess, name, action):
    """install / remove / run the app `name` on this badge, or stop the program it runs; a result
    for the LLM or the API."""
    await settled(sess)
    helmet, node = sess.helmet, sess.node
    t0 = time.monotonic()
    current = wanted(ctx, helmet, node)
    if action == "install":
        why = await apps.install(sess, ctx, name)
    elif action == "stop":
        why = await try_on(sess, ctx, "") if current else None
        if not why and current:
            _write(ctx, helmet, node, "", history=True)
    elif action == "remove":
        why = None
        if name in apps.uses(current):                  # the program runs it: the program goes too
            why = await try_on(sess, ctx, "")
            if not why:
                _write(ctx, helmet, node, "", history=True)
        why = why or await apps.remove(sess, ctx, name)
    else:
        code = f'app "{name}"\n'
        why = await try_on(sess, ctx, code, settle=1.0)
        if not why:
            _write(ctx, helmet, node, code, history=True)
        elif current != code and wanted(ctx, helmet, node) == current \
                and sess.script_hash != sha(compose(ctx, sess, current)):
            await try_on(sess, ctx, current)             # it failed after the badge left it: back to it
    if why:
        return {"ok": False, "error": why}
    done = {"install": f"the app {name} is on the badge", "remove": f"the app {name} is gone from the badge",
            "run": f"the badge runs the app {name}", "stop": "the badge is back to its normal screen"}[action]
    return {"ok": True, "done": done, "seconds": round(time.monotonic() - t0, 1)}


async def app_tool(hv, args):
    """badge_app: list the apps, run / remove one on the badge, or stop the program it runs."""
    ctx = hv.ctx
    sess = _target(hv)
    action, name = args.get("action"), str(args.get("name") or "").strip().lower()
    if action == "list":
        here = apps.names(ctx)
        on = sorted(sess.apps) if sess is not None and sess.apps is not None else []
        return {"ok": True, "apps": here, "on_the_badge": on,
                "running": apps.uses(wanted(ctx, sess.helmet, sess.node)) if sess else []}
    if sess is None or sess.apps is None:
        return {"ok": False, "error": "no badge that takes apps is online"}
    if action == "stop":
        return await app_action(ctx, sess, "", "stop")
    if name not in apps.names(ctx):
        return {"ok": False, "error": f"no app {name!r}; the apps are: {', '.join(apps.names(ctx)) or 'none'}"}
    return await app_action(ctx, sess, name, action)
