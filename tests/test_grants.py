"""Permissions for badge programs and apps (server/jarvis/grants.py), without a badge: the rules
that decide what a program may do. The full runs through a badge are in test_badge_client.py.
    python tests/test_grants.py"""
import asyncio
import json
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))
sys.path.insert(0, str(ROOT / "tests"))

from test_e2e import check, results       # noqa: E402
from jarvis import grants                 # noqa: E402


def setup():
    d = Path(tempfile.mkdtemp())
    (d / "s" / "main").mkdir(parents=True)
    (d / "a" / "net").mkdir(parents=True)
    (d / "a" / "net" / "main.lua").write_text("x = 1\n")
    (d / "a" / "net" / "app.json").write_text('{"permissions": ["internet", "speak"]}')
    return d, {"cfg": {"server": {"grants_file": str(d / "grants.json"), "scripts_dir": str(d / "s"),
                                  "apps_dir": str(d / "a")}}, "sessions": {}}


class Sess:
    def __init__(self, code, runs=None):
        self.helmet, self.node = "main", "left-badge"
        self.programs = {"h": code}
        self.script_hash = "h" if runs is None else runs


def main():
    d, ctx = setup()
    # which programs only launch an app
    forms = {'app "net"': "net", "app('net')": "net", "-- the game\napp 'net' -- go": "net",
             'app "net" say("x")': None, 'use "home"; app "net"': None, "x = 1": None}
    check("a program that only launches an app is that app; anything more is a program of its own",
          all(grants.launched_app(c) == w for c, w in forms.items()),
          {c: grants.launched_app(c) for c in forms})

    # the owner's file, a record, an unknown program
    owner = "say('hi')\n"
    (d / "s" / "main" / "left-badge.lua").write_text(owner)
    check("the program file on the Mac with no record is the owner's: everything; one Jarvis does not "
          "know: nothing", grants.running(ctx, Sess(owner)) == set(grants.PERMS)
          and grants.running(ctx, Sess("other()")) == set() and grants.running(ctx, Sess(owner, runs="x")) == set())
    grants.set_program(ctx, owner, ["speak"], "main/left-badge")
    check("a record wins over the owner's rule (a program Jarvis wrote, or one the wearer narrowed)",
          grants.running(ctx, Sess(owner)) == {"speak"})

    # an app: declared and granted; a program replacing it does not inherit its grants
    grants.grant_app(ctx, "net", ["internet", "camera"])
    check("an app gets what it declares and was granted, never more (camera not declared)",
          grants.of_code(ctx, 'app "net"') == {"internet"})
    check("a program replacing an app does not inherit the app's grants",
          grants.recorded(ctx, 'app "net"', apps=False) is None)
    grants.drop_app(ctx, "net")
    check("an app removed loses its grants", grants.of_code(ctx, 'app "net"') == set())

    # the spoken yes
    yes = ["yes", "可以", "好的", "Yes, go ahead", "嗯", "可以吧", "好的贾维斯", "OK."]
    no = ["不行", "不可以", "可以但是先别", "yes but only internet", "open the visor", "", "好像不对"]
    check("a plain yes, in English or Chinese, and nothing else", all(grants.YES.fullmatch(t) for t in yes)
          and not any(grants.YES.fullmatch(t) for t in no), [t for t in no if grants.YES.fullmatch(t)])
    grants.ask(ctx, "main", "net", None, ["internet"])
    note = grants.confirm(ctx, "main", "不行")
    check("a no: nothing granted, and the model is told", "did not grant" in (note or "")
          and grants.app_allowed(ctx, "net") == set() and grants.confirm(ctx, "main", "yes") is None, note)
    grants.ask(ctx, "main", "net", None, ["internet", "camera"])
    note = grants.confirm(ctx, "main", "可以")
    check("a yes grants what was asked and declared (not camera)", "may now use" in (note or "")
          and grants.app_allowed(ctx, "net") == {"internet"}, (note, grants.app_allowed(ctx, "net")))
    grants.ask(ctx, "main", None, owner, ["camera"])
    ctx["pending_grants"]["main"]["t"] -= grants.CONFIRM_S + 1
    check("a question left too long is forgotten", grants.confirm(ctx, "main", "yes") is None
          and grants.running(ctx, Sess(owner)) == {"speak"})

    # the origin of the turn: who may grant
    async def as_origin(who):
        grants.origin.set((who, frozenset()))
        return grants.wearer_turn()

    async def origins():
        return [await asyncio.create_task(as_origin(w)) for w in ("wearer", "standing", "program")]
    check("only a turn the wearer started is the wearer's", asyncio.run(origins()) == [True, False, False])

    # what each call needs
    needs = [("say", {}, "speak"), ("turn", {}, "converse"), ("fetch", {}, "internet"), ("commands", {"list": [{"name": "x"}]}, "commands"), ("commands", {"list": []}, None),
             ("picture", {"source": "camera"}, "camera"), ("picture", {"source": "https://x/y.png"}, "internet"),
             ("tool", {"name": "look"}, "camera"), ("tool", {"name": "visor_set"}, "move"),
             ("tool", {"name": "badge_face"}, None), ("ask", {}, None), ("remember", {}, None), ("clock", {}, None)]
    check("each program call needs its permission; ask, remember, clock, the face and an empty command list need none",
          all(grants.needed(op, a) == w for op, a, w in needs))
    check("a conversation a program starts: its tools follow its permissions, never the admin ones",
          all(grants.tool_ok(t, {"move"}) for t in ("visor_set", "turret_aim", "badge_show"))
          and not grants.tool_ok("look", {"move"}) and not grants.tool_ok("cmd_ping", {"move"})
          and grants.tool_ok("cmd_ping", {"commands"})
          and not any(grants.tool_ok(t, set(grants.PERMS)) for t in grants.ADMIN_TOOLS))

    # a grants file that cannot be read: nobody gets anything, and it is not overwritten
    d2, ctx2 = setup()
    (d2 / "grants.json").write_text("{not json")
    (d2 / "s" / "main" / "left-badge.lua").write_text(owner)
    check("an unreadable grants.json: no program gets anything (not even the owner's file), and it is "
          "left as it was", grants.running(ctx2, Sess(owner)) == set()
          and (grants.set_program(ctx2, "y", ["camera"]) or True) and (d2 / "grants.json").read_text() == "{not json")

    # records: kept for the programs the badges have, the oldest others go
    for i in range(80):
        grants.set_program(ctx, f"x = {i}", [], "main/left-badge")
    g = json.loads((d / "grants.json").read_text())
    check("old records go (64 kept), never that of a program a badge has now",
          len(g["programs"]) == grants.KEEP_PROGRAMS + 1 and grants.running(ctx, Sess(owner)) == {"speak"},
          len(g["programs"]))
    passed = sum(ok for _, ok in results)
    print(f"\n{passed}/{len(results)} passed")
    return passed == len(results)


if __name__ == "__main__":
    t0 = time.monotonic()
    ok = main()
    sys.exit(0 if ok else 1)
