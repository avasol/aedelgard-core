"""Workspace Evidence Harness (Tracks F3-F4, G3-G6, A10-A11).

Unified Evidence Index, Living Inheritance Store, Activity Lease Registry (I-020),
Skin Tokens & Validation, and Workspace Posture (Sediment, Index-Zero, Quick Pills).
"""

from __future__ import annotations

import hashlib
import json
import os
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


# ---------------------------------------------------------------------------
# F3: Unified Evidence Index
# ---------------------------------------------------------------------------

def collect_evidence_index(data_root: str | Path) -> list[dict[str, Any]]:
    """Return the evidence records this body holds:
    ``<data_root>/config/evidence/*.json``. A body with none returns [].
    """
    data_root = Path(data_root)
    records: list[dict[str, Any]] = []

    # Scan for custom evidence records in data_root/config/evidence/*.json
    evidence_dir = data_root / "config" / "evidence"
    if evidence_dir.exists():
        for ev_file in evidence_dir.glob("*.json"):
            try:
                with open(ev_file, encoding="utf-8") as f:
                    custom = json.load(f)
                if isinstance(custom, list):
                    records.extend(custom)
                elif isinstance(custom, dict):
                    records.append(custom)
            except Exception:
                pass

    return records


# ---------------------------------------------------------------------------
# F4: Living Inheritance Store
# ---------------------------------------------------------------------------

class LivingInheritanceStore:
    """Persists <data_root>/config/living_inheritance.json with CRUD for items."""

    def __init__(self, data_root: str | Path) -> None:
        self.data_root = Path(data_root)
        self.store_path = self.data_root / "config" / "living_inheritance.json"
        self.store_path.parent.mkdir(parents=True, exist_ok=True)
        if not self.store_path.exists():
            self._save({"items": []})

    def _load(self) -> dict[str, Any]:
        try:
            with open(self.store_path, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {"items": []}

    def _save(self, data: dict[str, Any]) -> None:
        with open(self.store_path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)

    def add_item(
        self,
        title: str,
        kind: str = "open_request",
        corridor: str = "next_ui",
        evidence_ref: str = "",
        status: str = "proposed",
    ) -> dict[str, Any]:
        data = self._load()
        item = {
            "id": f"inh-{uuid.uuid4().hex[:8]}",
            "title": title,
            "kind": kind,
            "corridor": corridor,
            "evidence_ref": evidence_ref,
            "status": status,
            "ts": time.time(),
        }
        data.setdefault("items", []).append(item)
        self._save(data)
        return item

    def verify_item(self, item_id: str) -> dict[str, Any]:
        data = self._load()
        for item in data.get("items", []):
            if item["id"] == item_id:
                item["status"] = "verified"
                item["verified_ts"] = time.time()
                self._save(data)
                return item
        raise KeyError(f"Item not found: {item_id}")

    def dismiss_item(self, item_id: str) -> None:
        data = self._load()
        data["items"] = [it for it in data.get("items", []) if it["id"] != item_id]
        self._save(data)

    def list_items(self, corridor: str | None = None) -> list[dict[str, Any]]:
        data = self._load()
        items = data.get("items", [])
        if corridor is not None:
            items = [it for it in items if it.get("corridor") == corridor]
        return items


# ---------------------------------------------------------------------------
# G4: Activity Lease Registry (closes I-020)
# ---------------------------------------------------------------------------

@dataclass
class _Lease:
    channel: str
    turn_id: str
    expires_at: float
    seq: int = 1


class ActivityLeaseRegistry:
    """Lease-based busy/whose-move tracker with auto-expiry on snapshot."""

    def __init__(self) -> None:
        self._leases: dict[str, _Lease] = {}  # key: f"{channel}:{turn_id}"

    def acquire(self, channel: str, turn_id: str, ttl_sec: float = 60, now: float | None = None) -> None:
        now = now if now is not None else time.time()
        key = f"{channel}:{turn_id}"
        self._leases[key] = _Lease(channel=channel, turn_id=turn_id, expires_at=now + ttl_sec, seq=1)

    def heartbeat(self, channel: str, turn_id: str, seq: int, ttl_sec: float = 60, now: float | None = None) -> None:
        now = now if now is not None else time.time()
        key = f"{channel}:{turn_id}"
        lease = self._leases.get(key)
        if lease:
            lease.expires_at = now + ttl_sec
            lease.seq = seq

    def release(self, channel: str, turn_id: str) -> None:
        key = f"{channel}:{turn_id}"
        self._leases.pop(key, None)

    def snapshot(self, now: float | None = None) -> dict[str, Any]:
        now = now if now is not None else time.time()
        # Prune expired leases
        expired_keys = [k for k, v in self._leases.items() if v.expires_at <= now]
        for k in expired_keys:
            del self._leases[k]

        active = [
            {"channel": v.channel, "turn_id": v.turn_id, "expires_at": v.expires_at, "seq": v.seq}
            for v in self._leases.values()
        ]

        busy = len(active) > 0
        whose_move = "mind" if busy else "user"

        # Discord presence
        discord_channel = any(v.channel == "discord" for v in self._leases.values())
        discord = {
            "reaction": "⏳" if discord_channel else "✅",
            "typing": discord_channel,
            "chip": "busy" if discord_channel else "idle",
        }

        return {
            "busy": busy,
            "whose_move": whose_move,
            "active_leases": active,
            "discord": discord,
        }


# ---------------------------------------------------------------------------
# G3: Skin Tokens & Validation
# ---------------------------------------------------------------------------

def default_skin_tokens() -> dict[str, Any]:
    """Return Tower CSS custom properties (skin manifest tokens)."""
    return {
        "tokens": {
            "--col-max": "720px",
            "--card-gap": "16px",
            "--radius": "12px",
            "--shadow": "0 4px 24px rgba(0,0,0,0.08)",
            "--font-sans": "system-ui, -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif",
            "--font-mono": "ui-monospace, 'SF Mono', 'Fira Code', Menlo, Consolas, monospace",
            "--fg": "#111",
            "--muted": "#666",
            "--bg": "#fff",
            "--card-bg": "#fafafa",
            "--border": "#e0e0e0",
            "--accent": "#0066cc",
            "--accent-soft": "#e8f0fa",
            "--danger": "#cc0033",
            "--ok": "#007733",
        },
        "version": 1,
    }


def validate_skin_manifest(manifest: dict[str, Any]) -> dict[str, Any]:
    """Validate contrast ratio (>= 4.5) and return sha256 digest."""
    tokens = manifest.get("tokens", {})
    fg = tokens.get("--fg", "#111")
    bg = tokens.get("--bg", "#fff")

    # Simple luminance contrast calculation (WCAG 2.1)
    def hex_to_rgb(h: str) -> tuple[float, float, float]:
        h = h.lstrip("#")
        if len(h) == 3:
            h = "".join(c * 2 for c in h)
        return tuple(int(h[i : i + 2], 16) / 255 for i in (0, 2, 4))

    def luminance(rgb: tuple[float, float, float]) -> float:
        r, g, b = rgb
        def lin(c: float) -> float:
            return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
        return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)

    fg_lum = luminance(hex_to_rgb(fg))
    bg_lum = luminance(hex_to_rgb(bg))
    lighter, darker = (fg_lum, bg_lum) if fg_lum > bg_lum else (bg_lum, fg_lum)
    contrast = (lighter + 0.05) / (darker + 0.05)

    # SHA256 of canonical JSON
    canonical = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode("utf-8")
    sha256 = hashlib.sha256(canonical).hexdigest()

    return {
        "valid": contrast >= 4.5,
        "contrast_ratio": round(contrast, 2),
        "sha256": sha256,
    }


# ---------------------------------------------------------------------------
# G6, A10, A11: Workspace Posture (Sediment, Index-Zero, Quick Pills)
# ---------------------------------------------------------------------------

def workspace_posture(data_root: str | Path, minds_count: int = 1) -> dict[str, Any]:
    """Compute workspace posture: sediment, index-zero, mind selector, quiet logs, quick pills."""
    data_root = Path(data_root)

    # Temporal index zero: True when newborn/empty
    memory_dir = data_root / "memory"
    temporal_index_zero = not memory_dir.exists() or not any(memory_dir.iterdir())

    # Sediment computation
    drawers = 0
    kg_facts = 0
    days_accrued = 0

    if memory_dir.exists():
        # Count memory files as drawers proxy
        for f in memory_dir.glob("*.md"):
            drawers += 1
            try:
                content = f.read_text(encoding="utf-8")
                kg_facts += content.count("\n") + 1
            except Exception:
                pass

        # Days accrued from file mtimes
        try:
            mtimes = [f.stat().st_mtime for f in memory_dir.glob("*.md") if f.is_file()]
            if mtimes:
                days_accrued = max(1, int((time.time() - min(mtimes)) / 86400))
        except Exception:
            days_accrued = 1 if drawers > 0 else 0

    # Show mind selector when multiple minds
    show_mind_selector = minds_count > 1

    # Quick pills (3 honest items)
    quick_pills = [
        {"id": "reload", "title": "Reload readiness", "summary": "Re-read Constitution, Root Line, Scars, and active mission."},
        {"id": "estimate", "title": "Estimate context & cost", "summary": "Project token budget and model routing for the next turn."},
        {"id": "inspect", "title": "Inspect active mission", "summary": "Open the Mission contract and review decision state."},
    ]

    return {
        "temporal_index_zero": temporal_index_zero,
        "sediment": {
            "drawers": drawers,
            "kg_facts": kg_facts,
            "days_accrued": days_accrued,
        },
        "show_mind_selector": show_mind_selector,
        "quiet_routine_logs": True,
        "quick_pills": quick_pills,
    }