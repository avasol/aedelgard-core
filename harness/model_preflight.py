"""THE MODEL PREFLIGHT — pure decisions (docs/SPEC_model_preflight.md, 2026-10-27).

A model must not become this body's brain without a check that it can do what
the body needs. The one requirement that can be met or missed at switch time is
vision: if images are already waiting in a live conversation (a pasted
screenshot, or ``look()``/``generate_image`` output riding in history), a
text-only target is refused BEFORE the pick is persisted or activated. If no
images are waiting, a text-only brain is a legitimate choice and is allowed.

This module is pure stdlib and holds no vision table of its own: the caller
supplies ``supports_vision``, which must come from the same truth the runtime
guard uses (``LLMProvider._supports_vision_for``), so the picker and the runtime
can never disagree about who can see.
"""
from typing import Any, Dict, Iterable, List, Optional

# At most this many ready, vision-capable alternatives are offered on a refusal
# — enough for one-tap next-pick, short enough to stay a notice, not a menu.
_MAX_ALTERNATIVES = 5


def check(*, target_label: str, target_id: str, supports_vision: bool,
          has_images: bool, alternatives: Optional[Iterable[str]] = None) -> Optional[Dict[str, Any]]:
    """Preflight a brain pick against what this body currently needs.

    Returns ``None`` when the pick is allowed. When the target is text-only
    (``supports_vision`` is False) and images are waiting (``has_images`` is
    True), returns a refusal payload: ``ok:false``, machine ``reason:"vision"``,
    an honest ``error`` naming the model and the fix, and up to five ready,
    vision-capable ``alternatives``.
    """
    if supports_vision or not has_images:
        return None
    label = target_label or target_id or "This model"
    alts: List[str] = list(alternatives or [])[:_MAX_ALTERNATIVES]
    return {
        "ok": False,
        "reason": "vision",
        "error": (
            "%s is text-only and cannot see the images waiting in this "
            "conversation. Switch to a vision-capable brain, or clear the "
            "images first." % label
        ),
        "alternatives": alts,
    }


def vision_required(conversations) -> bool:
    """True iff any user-role message in any conversation carries an image.

    An image counts when it appears as a top-level ``image`` block or inside a
    ``tool_result`` block's content list (how ``look()``/``generate_image()``
    ride in history). Junk — None, missing keys, wrong types — reads as no
    image; this never raises.
    """
    try:
        for conv in _conversations(conversations):
            for message in _messages(conv):
                if not isinstance(message, dict) or message.get("role") != "user":
                    continue
                if _content_has_image(message.get("content")):
                    return True
    except Exception:
        return False
    return False


def _conversations(conversations):
    """The per-conversation message lists inside a conversations container."""
    if isinstance(conversations, dict):
        return [v for v in conversations.values()]
    if isinstance(conversations, (list, tuple)):
        return list(conversations)
    return []


def _messages(conv):
    if isinstance(conv, (list, tuple)):
        return conv
    return []


def _content_has_image(content) -> bool:
    """An image block at the top level, or inside a tool_result's content."""
    if not isinstance(content, list):
        return False
    for block in content:
        if not isinstance(block, dict):
            continue
        if block.get("type") == "image":
            return True
        if block.get("type") == "tool_result" and _content_has_image(block.get("content")):
            return True
    return False
