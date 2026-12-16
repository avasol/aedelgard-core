"""THE LIVERIES — whole-Tower colour sets the person can switch between.

A livery is a complete set of CSS custom properties. The Tower's stylesheets
read these tokens; choosing a livery re-declares them on the document root, so
every page — the chat, the sub-pages, the palace — changes together.

Obsidian Gold is the default and its values ARE the stylesheet's own defaults,
so a body that never chooses looks exactly as before. The choice is kept in
`<data_root>/config/livery.json`.
"""
import hashlib
import json
from pathlib import Path

DEFAULT_SKIN = "obsidian-gold"

# Every livery declares every one of these, so no token is ever left over from
# the livery that was worn before.
TOKEN_KEYS = (
    "--bg", "--panel", "--surface-1", "--surface-2", "--surface-3",
    "--ink", "--ink-strong", "--ink-bright", "--ink-dim", "--muted", "--faint",
    "--amber", "--amber-rgb", "--on-amber",
    # semantic status: the whole app speaks of ok / warn / bad in these, so a
    # status colour can never again escape the livery it was painted on.
    "--ok", "--ok-rgb", "--warn", "--warn-rgb", "--bad", "--bad-rgb",
    "--ink-rgb", "--line", "--col-max",
)


def _hex_to_rgb(hex_color: str):
    hex_color = hex_color.lstrip("#")
    return tuple(int(hex_color[i : i + 2], 16) / 255.0 for i in (0, 2, 4))


def _luminance(rgb):
    def chan(c):
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (chan(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast_ratio(color1: str, color2: str) -> float:
    l1 = _luminance(_hex_to_rgb(color1))
    l2 = _luminance(_hex_to_rgb(color2))
    lighter, darker = (l1, l2) if l1 > l2 else (l2, l1)
    return (lighter + 0.05) / (darker + 0.05)


class LiveryPickerStore:
    _NAMES = {
        "obsidian-gold": "Obsidian Gold",
        "starlight-silver": "Starlight Silver",
        "forest-moss": "Forest Moss",
    }
    _BUILTIN = {
        # warm near-black, parchment ink, one gold accent — the house livery
        "obsidian-gold": {
            "--bg": "#0a0908", "--panel": "#100e0b",
            "--surface-1": "#0d0c0a", "--surface-2": "#161310", "--surface-3": "#14110d",
            "--ink": "#cdc4b5", "--ink-strong": "#f1ece2", "--ink-bright": "#e4ddd0",
            "--ink-dim": "#b5ab9b", "--muted": "#8a8170", "--faint": "#857c6d",
            "--amber": "#e8b878", "--amber-rgb": "232,184,120", "--on-amber": "#211c14",
            "--ok": "#9fd29a", "--ok-rgb": "159,210,154",
            "--warn": "#e8c987", "--warn-rgb": "232,201,135",
            "--bad": "#d98a8a", "--bad-rgb": "217,138,138",
            "--ink-rgb": "245,235,220", "--line": "rgba(245,235,220,.08)",
            "--col-max": "1160px",
        },
        # cool night sky, pale ink, a lavender-silver accent
        "starlight-silver": {
            "--bg": "#0d0d0f", "--panel": "#121217",
            "--surface-1": "#101014", "--surface-2": "#18181f", "--surface-3": "#15151b",
            "--ink": "#c6c4d2", "--ink-strong": "#e8e6f0", "--ink-bright": "#dad8e6",
            "--ink-dim": "#a9a7b8", "--muted": "#8a8899", "--faint": "#858396",
            "--amber": "#b8b0d8", "--amber-rgb": "184,176,216", "--on-amber": "#17152a",
            "--ok": "#9ecfc8", "--ok-rgb": "158,207,200",
            "--warn": "#c8c4f0", "--warn-rgb": "200,196,240",
            "--bad": "#e09ab0", "--bad-rgb": "224,154,176",
            "--ink-rgb": "232,230,245", "--line": "rgba(232,230,245,.09)",
            "--col-max": "1160px",
        },
        # deep woodland, soft green ink, a moss accent
        "forest-moss": {
            "--bg": "#0a0f0a", "--panel": "#0f150f",
            "--surface-1": "#0c120c", "--surface-2": "#151c15", "--surface-3": "#121912",
            "--ink": "#c3cdc0", "--ink-strong": "#e8f0e8", "--ink-bright": "#d7e2d4",
            "--ink-dim": "#a6b3a3", "--muted": "#84917f", "--faint": "#7b8a78",
            "--amber": "#a8d8a8", "--amber-rgb": "168,216,168", "--on-amber": "#10200f",
            "--ok": "#a8d8a8", "--ok-rgb": "168,216,168",
            "--warn": "#d4cf92", "--warn-rgb": "212,207,146",
            "--bad": "#df9a8e", "--bad-rgb": "223,154,142",
            "--ink-rgb": "225,240,225", "--line": "rgba(225,240,225,.09)",
            "--col-max": "1160px",
        },
    }

    def __init__(self, data_root):
        self.data_root = Path(data_root)

    def _path(self) -> Path:
        return self.data_root / "config" / "livery.json"

    def list_skins(self):
        return [{"id": k, "name": self._NAMES.get(k, k), **v} for k, v in self._BUILTIN.items()]

    def active(self) -> str:
        """The chosen livery, or the default. Never raises: a missing, unreadable
        or unknown choice is the default."""
        try:
            skin = json.loads(self._path().read_text(encoding="utf-8")).get("active_skin")
        except (OSError, ValueError, AttributeError):
            return DEFAULT_SKIN
        return skin if skin in self._BUILTIN else DEFAULT_SKIN

    def tokens(self, skin_id=None) -> dict:
        return dict(self._BUILTIN[skin_id or self.active()])

    def select_skin(self, skin_id):
        tokens = self._BUILTIN.get(skin_id)
        if not tokens:
            raise ValueError(f"Unknown skin: {skin_id}")
        try:
            self._path().parent.mkdir(parents=True, exist_ok=True)
            self._path().write_text(json.dumps({"active_skin": skin_id}), encoding="utf-8")
        except OSError:
            pass  # the choice still applies to this page; it just is not kept
        css_lines = [":root {"]
        for k, v in tokens.items():
            css_lines.append(f"  {k}: {v};")
        css_lines.append("}")
        return {
            "active_skin": skin_id,
            "tokens": dict(tokens),
            "css_text": "\n".join(css_lines),
        }

    def import_communal_skin(self, manifest):
        bg = manifest["tokens"].get("--bg")
        ink = manifest["tokens"].get("--ink")
        if not bg or not ink:
            raise ValueError("Missing --bg or --ink")
        ratio = _contrast_ratio(bg, ink)
        if ratio < 4.5:
            raise ValueError("Insufficient contrast ratio")
        content = json.dumps(manifest, sort_keys=True).encode()
        sha = hashlib.sha256(content).hexdigest()
        return {
            "id": manifest["id"],
            "sha256": sha,
            "contrast_ratio": ratio,
            "valid": True,
        }
