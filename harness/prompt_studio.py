"""Prompt Studio: 11-Layer Component Registry (D1), Request Inspector v1 (D2), Prompt Studio Store (D3).

Implements the SPEC_next_ui_sprint.md contracts for Job 1.
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any

from .atomic_write import write_text_atomic

# ──────────────────────────────────────────────────────────────────────────────
# D1 — PROMPT_LAYERS: Ordered tuple of 11 layer descriptors (order 1..11)
# ──────────────────────────────────────────────────────────────────────────────

PROMPT_LAYERS = (
    {
        "order": 1,
        "id": "constitution",
        "title": "Constitution",
        "required": True,
        "locked": True,
        "cache_block": "stable",
        "source": "harness/constitution.py",
    },
    {
        "order": 2,
        "id": "scars",
        "title": "Scars",
        "required": False,
        "locked": False,
        "cache_block": "stable",
        "source": "config/scars.json",
    },
    {
        "order": 3,
        "id": "soul",
        "title": "Persona",
        "required": False,
        "locked": False,
        "cache_block": "stable",
        "source": "config/SOUL.md",
    },
    {
        "order": 4,
        "id": "extensions",
        "title": "Extensions",
        "required": False,
        "locked": False,
        "cache_block": "stable",
        "source": "extensions/",
    },
    {
        "order": 5,
        "id": "memory",
        "title": "Long-term memory",
        "required": False,
        "locked": False,
        "cache_block": "stable",
        "source": "config/MEMORY.md",
    },
    {
        "order": 6,
        "id": "project_context",
        "title": "Project context",
        "required": False,
        "locked": False,
        "cache_block": "stable",
        "source": "config/visions/ + config/*.md",
    },
    {
        "order": 7,
        "id": "body_truths",
        "title": "Body truths",
        "required": False,
        "locked": False,
        "cache_block": "stable",
        "source": "config/BODY.md",
    },
    {
        "order": 8,
        "id": "skills_index",
        "title": "Skill index",
        "required": False,
        "locked": False,
        "cache_block": "stable",
        "source": "skills/",
    },
    {
        "order": 9,
        "id": "armory_index",
        "title": "The Armoury",
        "required": False,
        "locked": False,
        "cache_block": "stable",
        "source": "commands/",
    },
    {
        "order": 10,
        "id": "core",
        "title": "Core",
        "required": False,
        "locked": False,
        "cache_block": "stable",
        "source": "config/CORE.md",
    },
    {
        "order": 11,
        "id": "daily_context",
        "title": "Daily context",
        "required": False,
        "locked": False,
        "cache_block": "dynamic",
        "source": "memory/",
    },
)

# Build lookup maps for convenience
_LAYER_BY_ID = {layer["id"]: layer for layer in PROMPT_LAYERS}
OPTIONAL_LAYERS = tuple(layer["id"] for layer in PROMPT_LAYERS if not layer["required"])

# ──────────────────────────────────────────────────────────────────────────────
# QUICKSETS — named combinations of the optional layers. The constitution and
# the root line ride in every one of them; tool definitions are not a layer.
# ──────────────────────────────────────────────────────────────────────────────

QUICKSETS = (
    {"id": "raw", "title": "Raw", "layers": (),
     "summary": "The tool definitions, the constitution and the root line. Nothing else."},
    {"id": "persona", "title": "Persona", "layers": ("soul", "core"),
     "summary": "Raw, plus the persona (SOUL.md) and the core."},
    {"id": "working", "title": "Working",
     "layers": ("scars", "soul", "extensions", "body_truths", "skills_index", "armory_index", "core"),
     "summary": "Persona, plus scars, extensions, body truths, skills, commands and the core. No memory, no daily log."},
    {"id": "full", "title": "Full", "layers": OPTIONAL_LAYERS,
     "summary": "Every layer."},
)


def quickset_included(quickset_id: str) -> dict[str, bool]:
    """The included-map a quickset stands for. KeyError for an unknown id."""
    for q in QUICKSETS:
        if q["id"] == quickset_id:
            return {lid: lid in q["layers"] for lid in OPTIONAL_LAYERS}
    raise KeyError(f"Unknown quickset: {quickset_id}")


def match_quickset(included: dict) -> str | None:
    """The quickset this included-map equals, or None for a custom mix."""
    state = {lid: bool(included.get(lid, True)) for lid in OPTIONAL_LAYERS}
    for q in QUICKSETS:
        if state == {lid: lid in q["layers"] for lid in OPTIONAL_LAYERS}:
            return q["id"]
    return None
_LAYER_BY_ORDER = {layer["order"]: layer for layer in PROMPT_LAYERS}


# ──────────────────────────────────────────────────────────────────────────────
# D3 — PromptStudioStore
# ──────────────────────────────────────────────────────────────────────────────

class PromptStudioStore:
    """Persists applied overrides in <data_root>/config/prompt_studio.json."""

    CONFIG_FILENAME = "prompt_studio.json"

    def __init__(self, data_root: str | Path):
        self._data_root = Path(data_root)
        self._config_path = self._data_root / "config" / self.CONFIG_FILENAME
        self._committed: dict[str, bool] = {}
        self._staged: dict[str, bool] | None = None
        self._load_committed()

    def _load_committed(self) -> None:
        """Load committed state from disk."""
        if self._config_path.exists():
            try:
                content = self._config_path.read_text(encoding="utf-8")
                data = json.loads(content)
                self._committed = {
                    k: v for k, v in data.get("included", {}).items() if k in _LAYER_BY_ID
                }
            except Exception:
                self._committed = {}
        else:
            self._committed = {}

    def _save_committed(self) -> None:
        """Save committed state to disk."""
        self._config_path.parent.mkdir(parents=True, exist_ok=True)
        data = {"included": self._committed}
        write_text_atomic(self._config_path, json.dumps(data, indent=2))

    def _get_current_state(self) -> dict[str, bool]:
        """Return the effective state (staged if present, else committed)."""
        if self._staged is not None:
            return self._staged
        self._load_committed()           # another writer (the prompt manager) may have applied
        return self._committed

    def _default_included(self, layer_id: str) -> bool:
        """Return the default included state for a layer (all layers default to True)."""
        layer = _LAYER_BY_ID.get(layer_id)
        if layer is None:
            return True
        return True

    def list_components(self, filter_mode: str = "all") -> list[dict[str, Any]]:
        """Return components filtered by mode: 'all', 'included', 'excluded'."""
        current = self._get_current_state()
        result = []
        for layer in PROMPT_LAYERS:
            layer_id = layer["id"]
            included = current.get(layer_id, self._default_included(layer_id))
            comp = {
                "id": layer_id,
                "title": layer["title"],
                "required": layer["required"],
                "locked": layer["locked"],
                "cache_block": layer["cache_block"],
                "included": included,
            }
            if filter_mode == "included" and not included:
                continue
            if filter_mode == "excluded" and included:
                continue
            result.append(comp)
        return result

    def stage_toggle(self, layer_id: str, included: bool) -> None:
        """Stage a toggle for a layer. Raises ValueError if trying to exclude required layer."""
        if layer_id not in _LAYER_BY_ID:
            raise KeyError(f"Unknown layer: {layer_id}")

        layer = _LAYER_BY_ID[layer_id]
        if layer.get("required", False) and not included:
            raise ValueError("Required layer cannot be excluded")

        if self._staged is None:
            self._staged = dict(self._committed)

        self._staged[layer_id] = included

    def apply_changes(self) -> dict[str, Any]:
        """Commit staged changes to disk and clear staging."""
        if self._staged is None:
            return self.snapshot()

        self._committed = dict(self._staged)
        self._staged = None
        self._save_committed()
        return self.snapshot()

    def discard_changes(self) -> None:
        """Drop staged changes and restore committed state."""
        self._staged = None

    def set_included(self, included: dict[str, bool]) -> None:
        """Apply an included-map at once. KeyError for an unknown layer,
        ValueError when it would switch off a required one."""
        for layer_id, on in included.items():
            if layer_id not in _LAYER_BY_ID:
                raise KeyError(f"Unknown layer: {layer_id}")
            if _LAYER_BY_ID[layer_id]["required"] and not on:
                raise ValueError("Required layer cannot be excluded")
        self._load_committed()
        self._committed.update({k: bool(v) for k, v in included.items()})
        self._staged = None
        self._save_committed()

    def snapshot(self, filter_mode: str = "all") -> dict[str, Any]:
        """Return a full snapshot of the store state."""
        components = self.list_components(filter_mode="all")
        current = self._get_current_state()

        # Build assembled_stack with sequential step numbers for included layers
        assembled_stack = []
        step = 1
        for layer in PROMPT_LAYERS:
            layer_id = layer["id"]
            included = current.get(layer_id, self._default_included(layer_id))
            if included:
                assembled_stack.append(
                    {
                        "step": step,
                        "id": layer_id,
                        "title": layer["title"],
                        "cache_block": layer["cache_block"],
                    }
                )
                step += 1

        has_staged_changes = self._staged is not None
        status_label = "Changes not applied" if has_staged_changes else "Applied"

        # Estimate total tokens (rough approximation)
        total_tokens = sum(100 for _ in assembled_stack)  # placeholder

        return {
            "components": components,
            "assembled_stack": assembled_stack,
            "has_staged_changes": has_staged_changes,
            "status_label": status_label,
            "total_tokens": total_tokens,
            "authority_warning": "Excluding prompt text does not disable underlying tool permissions or harness gates.",
        }


# ──────────────────────────────────────────────────────────────────────────────
# D2 — RequestInspector
# ──────────────────────────────────────────────────────────────────────────────

_SK_PATTERN = re.compile(r"sk-[A-Za-z0-9_-]+")
_AEDK_PATTERN = re.compile(r"(?:aedkp|aedk|aedt|grk)_[A-Za-z0-9_-]+")
_BEARER_PATTERN = re.compile(r"Bearer\s+[A-Za-z0-9._-]+")


def _mask_secrets(obj: Any) -> Any:
    """Recursively mask secrets in dicts, lists, and strings."""
    if isinstance(obj, str):
        s = obj
        s = _SK_PATTERN.sub("[REDACTED]", s)
        s = _AEDK_PATTERN.sub("[REDACTED]", s)
        s = _BEARER_PATTERN.sub("Bearer [REDACTED]", s)
        return s
    if isinstance(obj, dict):
        return {k: _mask_secrets(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_mask_secrets(v) for v in obj]
    return obj


class RequestInspector:
    """Three-level request inspector with secret masking (D2)."""

    CONFIG_FILENAME = "request_inspector.json"

    def __init__(self, data_root: str | Path | None = None):
        self._data_root = Path(data_root) if data_root else None
        self._config_path = self._data_root / "config" / self.CONFIG_FILENAME if self._data_root else None
        self._armed = False
        self._expires_at: float | None = None
        self._capture: dict[str, Any] | None = None
        self._load()

    def _load(self) -> None:
        """Load state from disk."""
        if not self._config_path or not self._config_path.exists():
            return
        try:
            content = self._config_path.read_text(encoding="utf-8")
            data = json.loads(content)
            self._armed = data.get("armed", False)
            self._expires_at = data.get("expires_at")
            self._capture = data.get("capture")
        except Exception:
            # If loading fails, start fresh
            self._armed = False
            self._expires_at = None
            self._capture = None

    def _save(self) -> None:
        """Save state to disk."""
        if not self._config_path:
            return
        self._config_path.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "armed": self._armed,
            "expires_at": self._expires_at,
            "capture": self._capture,
        }
        self._config_path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    def arm_next_turn(self, ttl_seconds: int = 300, now: float | None = None) -> None:
        """Arm a single-turn capture window."""
        if now is None:
            now = time.time()
        self._armed = True
        self._expires_at = now + ttl_seconds
        self._capture = None
        self._save()

    def _check_expiry(self, now: float | None = None) -> bool:
        """Check and auto-disarm if expired. Returns True if armed after check."""
        if not self._armed:
            return False
        if now is None:
            now = time.time()
        if self._expires_at is not None and now > self._expires_at:
            self._armed = False
            self._expires_at = None
            self._capture = None
            self._save()
            return False
        return True

    def record_turn(
        self,
        assembly_trace: dict[str, Any],
        adapter_output: dict[str, Any],
        provider_ack: dict[str, Any],
        now: float | None = None,
    ) -> dict[str, Any]:
        """Record a turn with three evidence levels, mask secrets, and disarm."""
        if not self._check_expiry(now):
            # Not armed or expired
            return {
                "armed": False,
                "capture": None,
            }

        if now is None:
            now = time.time()

        # Mask secrets in all three levels
        masked_trace = _mask_secrets(assembly_trace)
        masked_adapter = _mask_secrets(adapter_output)
        masked_provider = _mask_secrets(provider_ack)

        self._capture = {
            "assembly_trace": masked_trace,
            "adapter_output": masked_adapter,
            "provider_ack": masked_provider,
            "captured_at": now,
        }

        # Disarm after recording
        self._armed = False
        self._expires_at = None
        self._save()

        return {
            "armed": False,
            "capture": self._capture,
        }

    def get_state(self, now: float | None = None) -> dict[str, Any]:
        """Return current state, auto-disarming if expired."""
        self._load()
        self._check_expiry(now)
        return {
            "armed": self._armed,
            "levels": ["assembly_trace", "adapter_output", "provider_ack"],
            "capture": self._capture,
        }