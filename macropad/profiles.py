"""Human-readable JSON profiles (spec §7.5).

Round-trips through :func:`Profile.to_dict` / :func:`Profile.from_dict` without
loss, and is meant to be readable and hand-editable:

```json
{
  "name": "Default",
  "layers": {
    "1": {
      "name": "Main",
      "keys": {
        "KEY1": {"type": "keyboard", "keys": "Ctrl+C"},
        "KNOB_LEFT": {"type": "media", "action": "volume_down"}
      }
    }
  }
}
```
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from .actions import (
    CONSUMER, Action, ConsumerAction, KeyboardAction, LedAction, MouseAction,
    parse_chord,
)
from .model import LAYERS, Control, control_by_name

SCHEMA_VERSION = 1


def action_to_dict(action: Action) -> dict:
    if isinstance(action, KeyboardAction):
        return {"type": "keyboard",
                "keys": " ".join(s.describe() for s in action.steps)}
    if isinstance(action, ConsumerAction):
        for name, usage in CONSUMER.items():
            if usage == action.usage:
                return {"type": "media", "action": name}
        return {"type": "media", "usage": action.usage}
    if isinstance(action, MouseAction):
        out = {"type": "mouse"}
        if action.buttons:
            out["buttons"] = action.buttons
        if action.wheel:
            out["wheel"] = action.wheel
        if action.mods:
            out["mods"] = action.mods
        if action.x:
            out["x"] = action.x
        if action.y:
            out["y"] = action.y
        return out
    if isinstance(action, LedAction):
        return {"type": "led", "mode": action.mode}
    raise TypeError(f"cannot serialise {type(action).__name__}")


def action_from_dict(data: dict) -> Action:
    kind = data.get("type")
    if kind == "keyboard":
        spec = data["keys"]
        steps = tuple(parse_chord(tok) for tok in spec.split() if tok)
        return KeyboardAction(steps)
    if kind == "media":
        if "action" in data:
            return ConsumerAction(CONSUMER[data["action"]])
        return ConsumerAction(int(data["usage"]))
    if kind == "mouse":
        return MouseAction(
            buttons=int(data.get("buttons", 0)),
            x=int(data.get("x", 0)),
            y=int(data.get("y", 0)),
            wheel=int(data.get("wheel", 0)),
            mods=int(data.get("mods", 0)),
        )
    if kind == "led":
        return LedAction(int(data["mode"]))
    raise ValueError(f"unknown action type: {kind!r}")


@dataclass
class Profile:
    name: str = "Default"
    layer_names: dict[int, str] = field(default_factory=dict)
    #: layer -> control -> action
    assignments: dict[int, dict[Control, Action]] = field(default_factory=dict)

    def layer_name(self, layer: int) -> str:
        return self.layer_names.get(layer, f"Layer {layer}")

    def get(self, layer: int, control: Control) -> Action | None:
        return self.assignments.get(layer, {}).get(control)

    def set(self, layer: int, control: Control, action: Action | None) -> None:
        table = self.assignments.setdefault(layer, {})
        if action is None:
            table.pop(control, None)
        else:
            table[control] = action

    def copy_layer(self, src: int, dst: int) -> None:
        """spec §7.4 — copy a layer onto another."""
        self.assignments[dst] = dict(self.assignments.get(src, {}))
        self.layer_names.setdefault(dst, f"{self.layer_name(src)} copy")

    # -- serialisation ---------------------------------------------------
    def to_dict(self) -> dict:
        layers: dict[str, dict] = {}
        for layer in LAYERS:
            keys = self.assignments.get(layer, {})
            if not keys and layer not in self.layer_names:
                continue
            layers[str(layer)] = {
                "name": self.layer_name(layer),
                "keys": {c.name: action_to_dict(a)
                         for c, a in sorted(keys.items(), key=lambda kv: int(kv[0]))},
            }
        return {"version": SCHEMA_VERSION, "name": self.name, "layers": layers}

    @classmethod
    def from_dict(cls, data: dict) -> "Profile":
        prof = cls(name=data.get("name", "Default"))
        for layer_str, block in (data.get("layers") or {}).items():
            layer = int(layer_str)
            if "name" in block:
                prof.layer_names[layer] = block["name"]
            for ctrl_name, adata in (block.get("keys") or {}).items():
                prof.set(layer, control_by_name(ctrl_name), action_from_dict(adata))
        return prof

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), indent=2, ensure_ascii=False)

    @classmethod
    def from_json(cls, text: str) -> "Profile":
        return cls.from_dict(json.loads(text))

    def save(self, path: str | Path) -> None:
        Path(path).write_text(self.to_json() + "\n", encoding="utf-8")

    @classmethod
    def load(cls, path: str | Path) -> "Profile":
        return cls.from_json(Path(path).read_text(encoding="utf-8"))
