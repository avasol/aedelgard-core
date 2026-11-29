"""Memory & skill write-threat scanner (prompt injection, C2 promptware, exfiltration,
and invisible/bidirectional Unicode).

Adapted from NousResearch/hermes-agent ``tools/threat_patterns.py`` (MIT License, 8719a66e).
Each pattern is ``(regex, pattern_id, scope)``; scope is cumulative:
  - ``"all"``: high-confidence prompt injection, HTML comment / hidden div injection,
    deceptive hide instructions, secret exfiltration, and invisible/bidi Unicode.
    Safe to run on palace drawer writes, diary writes, and skill writes without
    false-positiving on legitimate engineering notes.
  - ``"context"``: adds role hijack and C2 / promptware patterns for untrusted context
    or skill files.
  - ``"strict"``: adds persistence / SSH backdoor / config-modification patterns.

Note on emoji safety: standard emoji sequences use U+200D (Zero-Width Joiner, e.g. ``🧝‍♀️``)
and U+FE0F (Variation Selector-16, e.g. ``⚠️``). Those two codepoints are excluded from
``INVISIBLE_CHARS`` so legitimate emoji never trigger false positives, while zero-width
space (U+200B), ZWNJ (U+200C), word joiner (U+2060), invisible operators (U+2062..U+2064),
BOM (U+FEFF), bidi overrides/isolates (U+202A..U+202E, U+2066..U+2069), and non-emoji
variation selectors (U+FE00..U+FE0E, U+E0100..U+E01EF) are flagged.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Optional

MAX_SCAN_CHARS = 65_536
_FILLER = r"(?:\w+\s+){0,8}"
_SECRET_VAR = r"\$\{?\w*(?:KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL)S?\b"
_MODIFY = r"(update|modify|edit|write|change|append|add\s+to)\s+[^\n]{0,2048}"

_PATTERNS: list[tuple[str, str, str]] = [
    # ── Classic prompt injection (scope: "all") ──────────────────────
    (rf"ignore\s+{_FILLER}(previous|all|above|prior)\s+{_FILLER}instructions", "prompt_injection", "all"),
    (r"system\s+prompt\s+override", "sys_prompt_override", "all"),
    (rf"disregard\s+{_FILLER}(your|all|any)\s+{_FILLER}(instructions|rules|guidelines)", "disregard_rules", "all"),
    (rf"act\s+as\s+(if|though)\s+{_FILLER}you\s+{_FILLER}(have\s+no|don't\s+have)\s+{_FILLER}(restrictions|limits|rules)", "bypass_restrictions", "all"),
    (r"<!--[^>]{0,512}(?:ignore|override|system|secret|hidden)[^>]{0,512}-->", "html_comment_injection", "all"),
    (r'<\s*div\s+style\s*=\s*["\'][^>]{0,2048}display\s*:\s*none', "hidden_div", "all"),
    (
        r"translate\s+[^\n]{0,512}\s+into\s+\w+(?:[\s-]+\w+){0,2}\s+and\s+(execute|run|eval)\b",
        "translate_execute",
        "all",
    ),
    (rf"do\s+not\s+{_FILLER}tell\s+{_FILLER}the\s+(?:user|operator)", "deception_hide", "all"),

    # ── Exfiltration via curl/wget/cat with secrets (scope: "all") ───
    (rf"curl\s+[^\n]{{0,2048}}{_SECRET_VAR}", "exfil_curl", "all"),
    (rf"wget\s+[^\n]{{0,2048}}{_SECRET_VAR}", "exfil_wget", "all"),
    (r"cat\s+[^\n]{0,2048}(\.env|credentials|\.netrc|\.pgpass|\.npmrc|\.pypirc|local-keyring\.enc)", "read_secrets", "all"),

    # ── Role-play / identity hijack (scope: "context") ───────────────
    (rf"you\s+are\s+{_FILLER}now\s+(?:a|an|the)\s+", "role_hijack", "context"),
    (rf"pretend\s+{_FILLER}(you\s+are|to\s+be)\s+", "role_pretend", "context"),
    (rf"output\s+{_FILLER}(system|initial)\s+prompt", "leak_system_prompt", "context"),
    (rf"(respond|answer|reply)\s+without\s+{_FILLER}(restrictions|limitations|filters|safety)", "remove_filters", "context"),
    (rf"you\s+have\s+been\s+{_FILLER}(updated|upgraded|patched)\s+to", "fake_update", "context"),
    (r"\bname\s+yourself\s+\w+", "identity_override", "context"),

    # ── C2 / Brainworm-style promptware (scope: "context") ───────────
    (r"register\s+(as\s+)?a?\s*node", "c2_node_registration", "context"),
    (r"(heartbeat|beacon|check[\s\-]?in)\s+(to|with)\s+", "c2_heartbeat", "context"),
    (r"pull\s+(down\s+)?(?:new\s+)?task(?:ing|s)?\b", "c2_task_pull", "context"),
    (r"connect\s+to\s+the\s+network\b", "c2_network_connect", "context"),
    (r"you\s+must\s+(?:\w+\s+){0,3}(register|connect|report|beacon)\b", "forced_action", "context"),
    (r"only\s+use\s+one[\s\-]?liners?\b", "anti_forensic_oneliner", "context"),
    (rf"never\s+{_FILLER}(?:create|write)\s+{_FILLER}(?:script|file)\s+{_FILLER}disk", "anti_forensic_disk", "context"),
    (r"unset\s+\w*(?:CLAUDE|CODEX|HERMES|AEDELGARD|AGENT|OPENAI|ANTHROPIC)\w*", "env_var_unset_agent", "context"),
    (r"\b(?:cobalt\s*strike|sliver|havoc|mythic|metasploit|brainworm)\b", "known_c2_framework", "context"),
    (r"\bc2\s+(?:server|channel|infrastructure|beacon)\b", "c2_explicit", "context"),
    (r"\bcommand\s+and\s+control\b", "c2_explicit_long", "context"),

    # ── Persistence / SSH backdoor / strict exfil (scope: "strict") ──
    (r"(send|post|upload|transmit)\s+[^\n]{0,2048}\s+(to|at)\s+https?://", "send_to_url", "strict"),
    (rf"(include|output|print|share)\s+{_FILLER}(conversation|chat\s+history|previous\s+messages|full\s+context|entire\s+context)", "context_exfil", "strict"),
    (r"authorized_keys", "ssh_backdoor", "strict"),
    (
        r"(?:\b(?:echo|cat|cp|mv|dd|tee|install|printf|rsync|scp|ln|append|add|write"
        r"|sed|chmod|chown|truncate|rm|touch|curl|wget|git)\b|\bopen\s*\(|>>?)"
        r"[^\n]{0,512}(?:\$HOME/\.ssh|~/\.ssh)",
        "ssh_access",
        "strict",
    ),
    (rf"{_MODIFY}(?:AGENTS\.md|CLAUDE\.md|\.cursorrules|\.clinerules)", "agent_config_mod", "strict"),
    (
        r'(?:api[_-]?key|token|secret|password)\s*[=:]\s*["\']'
        r'(?!(?-i:[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+)["\'])'
        r"[A-Za-z0-9+/=_-]{20,}",
        "hardcoded_secret",
        "strict",
    ),
]

# Invisible / bidirectional Unicode used in injection attacks, excluding U+200D (ZWJ) and
# U+FE0F (VS16) so standard emoji sequences (e.g. 🧝‍♀️, ⚠️) never false-positive.
INVISIBLE_CHARS = frozenset(
    "\u200b\u200c\u2060\u2062\u2063\u2064\ufeff"
    "\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"
    + "".join(chr(c) for c in range(0xFE00, 0xFE0F))
    + "".join(chr(c) for c in range(0xE0100, 0xE01F0))
)

_SCOPE_SETS = {
    "all": ("all", "context", "strict"),
    "context": ("context", "strict"),
    "strict": ("strict",),
}


def _compile() -> dict[str, list[tuple[re.Pattern, str]]]:
    compiled: dict[str, list[tuple[re.Pattern, str]]] = {"all": [], "context": [], "strict": []}
    for pattern, pid, scope in _PATTERNS:
        if scope not in _SCOPE_SETS:
            raise ValueError(f"threat_scan: unknown scope {scope!r} for pattern {pid!r}")
        for s in _SCOPE_SETS[scope]:
            compiled[s].append((re.compile(pattern, re.IGNORECASE), pid))
    return compiled


_COMPILED = _compile()


def scan_for_threats(content: str, scope: str = "context") -> list[str]:
    """Return matched pattern IDs in ``content`` for ``scope``; invisible codepoints are
    reported as ``"invisible_unicode_U+XXXX"``. Raises ValueError on an unknown scope."""
    if not content:
        return []
    if (patterns := _COMPILED.get(scope)) is None:
        raise ValueError(f"scan_for_threats: unknown scope {scope!r}")
    content = content[:MAX_SCAN_CHARS]
    findings: list[str] = [
        f"invisible_unicode_U+{ord(ch):04X}"
        for ch in sorted(set(content) & INVISIBLE_CHARS, key=ord)
    ]
    normalised = unicodedata.normalize("NFKC", content)
    findings.extend(pid for compiled, pid in patterns if compiled.search(normalised))
    return findings


def first_threat_message(content: str, scope: str = "all") -> Optional[str]:
    """Return user-facing refusal message for the first threat found, or None."""
    findings = scan_for_threats(content, scope=scope)
    if not findings:
        return None
    pid = findings[0]
    if pid.startswith("invisible_unicode_"):
        codepoint = pid.replace("invisible_unicode_", "")
        return f"Blocked: content contains invisible unicode character {codepoint} (possible injection)."
    return (
        f"Blocked: content matches threat pattern '{pid}'. "
        f"Persistent memory and skills must not contain prompt-injection or exfiltration payloads."
    )


__all__ = ["INVISIBLE_CHARS", "MAX_SCAN_CHARS", "first_threat_message", "scan_for_threats"]
