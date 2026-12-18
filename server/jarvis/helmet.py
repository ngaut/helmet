"""The helmet as one thing, made of the nodes connected now.

Each node (the left ear badge and the crown turret, which has its own computer and Wi-Fi; in the
web simulator, both as their firmware) has its own connection, caps and state. A turn runs on the node the wearer
spoke to, but may use any part of the helmet: the tools offered are the union of every node's
caps, and each command goes to the node that has the part (the speaking node first). Status reads
every node's state, the speaking node's own fields last.

Which nodes make one helmet comes from their device keys (auth.DeviceStore.helmet_for): paired
badges and the shared key are the wearer's helmet ("main"), the web simulator is its own ("sim").
A node name is unique within a helmet: a newer connection of the same node replaces the older
one (gateway.py), so two simulator tabs or a stale connection never split the helmet's commands.
"""
from . import tools

# Commands that are not LLM tools, and the part each needs.
COMMAND_CAPS = {"camera_snap": "camera"}


class Helmet:
    def __init__(self, ctx, sess):
        self.ctx = ctx
        self.sess = sess

    def nodes(self):
        mine = getattr(self.sess, "helmet", None)
        others = [s for s in (self.ctx.get("sessions") or {}).values()
                  if s is not self.sess and not getattr(s.ws, "closed", False) and getattr(s, "helmet", None) == mine]
        others.sort(key=lambda s: s.connected_at, reverse=True)       # the newest first
        return [self.sess] + others

    @property
    def caps(self):
        out = set()
        for s in self.nodes():
            out |= s.caps
            if getattr(s, "script_hash", None) is not None:
                out.add("script")                  # it runs Lua programs (scripts.program)
        return out

    @property
    def state(self):
        out = {}
        for s in reversed(self.nodes()):          # the speaking node's own fields win
            out.update(s.state)
        return out

    def node_for(self, cap):
        if not cap:
            return self.sess
        return next((s for s in self.nodes() if cap in s.caps), None)

    async def call(self, name, args, timeout=6.0):
        spec = tools.SPECS.get(name)
        cap = spec["cap"] if spec else COMMAND_CAPS.get(name)
        node = self.node_for(cap)
        if node is None:
            return {"ok": False, "error": "this part is not installed on the helmet"}
        return await node.call(name, args, timeout=timeout)
