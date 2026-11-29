"""THE MODEL PREFLIGHT — pure logic (docs/SPEC_model_preflight.md, 2026-10-27).

Field wound: a text-only brain (NVIDIA Nemotron-3-Nano-30B-A3B on Nebius) was
switched in while screenshots were waiting; every such turn died at the vision
guard, and the surface blamed "the way to the provider". The switch must refuse
such a pick BEFORE it commits, and the refusal must be honest.

This file covers the pure decisions and the one-truth vision rule; the wiring
through the switch path is in test_model_preflight_wiring.py.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


# ── the pure decision ───────────────────────────────────────────────────────

def test_no_images_means_a_text_only_brain_is_allowed():
    from harness import model_preflight as mp
    assert mp.check(target_label="Nemotron", target_id="nvidia/x",
                    supports_vision=False, has_images=False) is None


def test_vision_capable_target_is_allowed_even_with_images():
    from harness import model_preflight as mp
    assert mp.check(target_label="DeepSeek", target_id="deepseek-ai/x",
                    supports_vision=True, has_images=True) is None


def test_text_only_target_with_images_is_refused():
    from harness import model_preflight as mp
    d = mp.check(target_label="NVIDIA Nemotron 3 Nano 30B A3B",
                 target_id="nvidia/NVIDIA-Nemotron-3-Nano-30B-A3B",
                 supports_vision=False, has_images=True,
                 alternatives=["deepseek-ai/DeepSeek-V4.1-Flash"])
    assert d is not None
    assert d["ok"] is False
    assert d["reason"] == "vision"
    # names the model, says text-only, and names the fix — no vendor-blame
    assert "Nemotron" in d["error"]
    assert "text-only" in d["error"].lower()
    assert "on the way to the provider" not in d["error"]
    assert d["alternatives"] == ["deepseek-ai/DeepSeek-V4.1-Flash"]


def test_alternatives_capped_at_five():
    from harness import model_preflight as mp
    d = mp.check(target_label="X", target_id="x", supports_vision=False,
                 has_images=True, alternatives=[f"m{i}" for i in range(9)])
    assert d is not None and len(d["alternatives"]) == 5


# ── images waiting: the scanner that feeds `has_images` ─────────────────────

def test_vision_required_detects_a_pasted_screenshot():
    from harness import model_preflight as mp
    convs = {"discord": [
        {"role": "user", "content": [
            {"type": "text", "text": "look at this"},
            {"type": "image", "source": {"type": "base64", "data": "x"}},
        ]},
    ]}
    assert mp.vision_required(convs) is True


def test_vision_required_false_when_only_text():
    from harness import model_preflight as mp
    convs = {"tower": [{"role": "user", "content": "hello, no images here"}]}
    assert mp.vision_required(convs) is False


def test_vision_required_never_raises_on_junk():
    from harness import model_preflight as mp
    assert mp.vision_required(None) is False
    assert mp.vision_required({"c": None}) is False


# ── ONE TRUTH: the preflight's verdict == the runtime guard's verdict ───────

def test_nebius_vision_rule_is_the_runtime_truth():
    """The picker and the runtime must agree. This pins NebiusProvider's own
    per-model rule — the exact method the switch and the guard both call."""
    from harness import providers as P
    p = P.NebiusProvider(api_key="dummy")
    assert p._supports_vision_for("nvidia/NVIDIA-Nemotron-3-Nano-30B-A3B") is False
    assert p._supports_vision_for("nvidia/Nemotron-3-Ultra-550b-a55b") is False
    assert p._supports_vision_for("zai-org/GLM-5.3-Flash") is False
    assert p._supports_vision_for("deepseek-ai/DeepSeek-V4.1-Flash") is True


# ── the notice stops lying ──────────────────────────────────────────────────

def test_failure_notice_names_text_only_not_the_provider():
    from harness.providers import ProviderVisionError
    from harness.channel_owners import failure_notice
    exc = ProviderVisionError(
        "nebius: nvidia/NVIDIA-Nemotron-3-Nano-30B-A3B is text-only and "
        "cannot see images. Switch to a vision-capable brain to use "
        "screenshots and look().")
    msg = failure_notice(exc)
    assert "on the way to the provider" not in msg
    low = msg.lower()
    assert "text-only" in low or "cannot see" in low
    # and it names the way forward
    assert "switch" in low or "vision" in low


def test_failure_notice_unchanged_for_a_generic_error():
    from harness.channel_owners import failure_notice
    msg = failure_notice(RuntimeError("kaboom"))
    assert "on the way to the provider" in msg  # the honest-generic fallback
