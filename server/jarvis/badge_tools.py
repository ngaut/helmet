"""The badge's apps and permissions as Jarvis's tools (badge_app, badge_permissions) and the admin
API's app actions: they act on the badge through scripts.py (the program it runs), apps.py (what
it keeps) and grants.py (what a program may do)."""
import logging
import time

from . import apps, grants
from .scripts import _target, _what, _write, compose, settled, sha, try_on, wanted

log = logging.getLogger("jarvis.badge_tools")


async def app_action(ctx, sess, name, action, admin=False):
    """install / remove / run the app `name` on this badge; a result for the LLM or the API.
    run: the app gets what its app.json declares once granted: admin (the API) grants it; else
    the wearer is asked, and their next words grant it if they are a yes (grants.confirm)."""
    await settled(sess)
    helmet, node = sess.helmet, sess.node
    t0 = time.monotonic()
    current = wanted(ctx, helmet, node)
    if action == "run":
        declared = grants.app_declared(ctx, name)
        missing = declared - set(grants._load(ctx)["apps"].get(name, []))
        if missing and admin:
            grants.grant_app(ctx, name, missing)
            log.info("%s/%s: app %s granted %s (admin)", helmet, node, name, ", ".join(grants.clean(missing)))
            missing = set()
        if missing:
            if grants.wearer_turn():
                grants.ask(ctx, helmet, name, None, missing)
            return {"ok": False, "needs_permission": grants.clean(missing),
                    "error": f"the app {name} asks to use: {', '.join(grants.clean(missing))}. Ask the wearer "
                             "whether it may (name what it wants); a plain yes as their next words grants it"
                             if grants.wearer_turn() else f"the app {name} needs the wearer's permission first"}
    if action == "install":
        why = await apps.install(sess, ctx, name)
    elif action == "remove":
        why = None
        if name in apps.uses(current):                  # the program runs it: the program goes too
            why = await try_on(sess, ctx, "")
            if not why:
                _write(ctx, helmet, node, "", history=True)
        why = why or await apps.remove(sess, ctx, name)
        if not why:
            grants.drop_app(ctx, name)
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
            "run": f"the badge runs the app {name}"}[action]
    out = {"ok": True, "done": done, "seconds": round(time.monotonic() - t0, 1)}
    if action == "run":
        out["permissions"] = grants.clean(grants.app_allowed(ctx, name))
    return out


async def app_tool(hv, args):
    """badge_app: list the apps, or run / remove one on the badge."""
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
    if name not in apps.names(ctx):
        return {"ok": False, "error": f"no app {name!r}; the apps are: {', '.join(apps.names(ctx)) or 'none'}"}
    return await app_action(ctx, sess, name, action)


async def permissions_tool(hv, args):
    """badge_permissions: what the badge's program (or an app) may do; take some back; grant
    (only in a turn the wearer started)."""
    ctx = hv.ctx
    sess = _target(hv)
    action, perms = args.get("action"), set(grants.clean(args.get("permissions")))
    app = str(args.get("app") or "").strip().lower() or None
    code = wanted(ctx, sess.helmet, sess.node) if sess else ""
    app = app or grants.launched_app(code)              # the running program is an app: the app's
    if app and app not in apps.names(ctx):
        return {"ok": False, "error": f"no app {app!r}"}
    if action == "list":
        out = {"ok": True, "permissions": list(grants.PERMS)}
        if app:
            out.update(app=app, declared=grants.clean(grants.app_declared(ctx, app)),
                       granted=grants.clean(grants.app_allowed(ctx, app)))
        else:
            out.update(program=_what(code) or ("a program" if code else "none"), granted=grants.clean(grants.of_code(ctx, code, code)))
        return out
    if not perms:
        return {"ok": False, "error": f"name the permissions: {', '.join(grants.PERMS)}"}
    if action == "revoke":
        if not app and not code:
            return {"ok": False, "error": "the badge runs no program"}
        left = grants.revoke(ctx, code, app, perms)
        return {"ok": True, "done": f"taken back: {', '.join(grants.clean(perms))}", "granted": grants.clean(left)}
    if not grants.wearer_turn():
        return {"ok": False, "error": "only the wearer can grant permissions"}
    if app:
        over = perms - grants.app_declared(ctx, app)
        if over:
            return {"ok": False, "error": f"the app {app} does not ask for {', '.join(grants.clean(over))}"}
    elif not code:
        return {"ok": False, "error": "the badge runs no program"}
    grants.ask(ctx, sess.helmet if sess else hv.sess.helmet, app, None if app else code, perms)
    return {"ok": True, "asked": grants.clean(perms),
            "done": "not granted yet: ask the wearer whether it may (name what); a plain yes as their next "
                    "words grants it"}
