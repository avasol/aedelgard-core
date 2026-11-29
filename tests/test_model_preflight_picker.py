"""THE MODEL PREFLIGHT — the picker marks vision (docs/SPEC_model_preflight.md).

The /model command rows must carry the same `vision` verdict the switch uses,
so a surface can show it BEFORE the pick — the operator should not have to
learn a brain is blind by having a screenshot refused.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from harness import commands as cm  # noqa: E402


class FakeCtx:
    def __init__(self):
        self._cat = [
            {"id": "nb:vision", "provider": "nebius", "label": "Sees", "tier": "fast",
             "status": "active", "vision": True},
            {"id": "nb:blind", "provider": "nebius", "label": "Blind", "tier": "fast",
             "status": "active", "vision": False},
        ]

    def held_providers(self): return ["nebius"]
    def catalogue(self): return list(self._cat)
    def current_model(self): return ("nebius", "nb:vision")
    def switch_model(self, provider, mid): return None


def test_command_rows_carry_the_vision_flag():
    r = cm.run("model", "nebius", FakeCtx())
    rows = {o["value"]: o for o in r["options"]}
    assert rows["model nebius nb:vision"]["vision"] is True
    assert rows["model nebius nb:blind"]["vision"] is False


def test_command_row_without_a_vision_key_defaults_to_none():
    # A catalogue row that says nothing about vision must not be claimed to
    # see (None), never silently True.
    class Ctx(FakeCtx):
        def catalogue(self):
            return [{"id": "x:m", "provider": "nebius", "label": "M", "tier": "fast",
                     "status": "active"}]
    r = cm.run("model", "nebius", Ctx())
    assert r["options"][0]["vision"] is None
