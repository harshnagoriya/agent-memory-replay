"""Pluggable deriver. Scripted mode: a deterministic template function (agent mode swaps in an LLM)."""
from __future__ import annotations


class ScriptedDeriver:
    name = "scripted-template-v1"

    def build(self, spec, world, uid, upstream):
        """Return the unit content, or None when an input is gone (deleted source or missing upstream)."""
        parts = []
        for kind, target, fields in spec.units[uid]["deps"]:
            if kind == "source":
                if target in world.deleted:
                    return None
                parts += [f"{target}.{k}={world.fields[target][k]}" for k in sorted(fields)]
            else:
                c = upstream.get(target)
                if c is None:
                    return None
                parts.append(f"<{target}:{c}>")
        return f"{uid}[{'; '.join(parts) if parts else 'static'}]"


class HashDeriver(ScriptedDeriver):
    """Fixed-size content (a short hash of the inputs). Used for large-scale runs, where the nested
    template strings of ScriptedDeriver would grow with fan-out and depth."""
    name = "scripted-hash-v1"

    def build(self, spec, world, uid, upstream):
        import hashlib
        s = super().build(spec, world, uid, upstream)
        if s is None:
            return None
        return f"{uid}#" + hashlib.sha1(s.encode()).hexdigest()[:12]
