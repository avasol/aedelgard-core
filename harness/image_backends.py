"""Which keys make images, and in what order `generate_image` tries them.

Aedelsten decides capability: a provider counts when the catalogue
(`<data>/aedelsten-catalogue.json`) lists an image model for it. The person
decides precedence: the order is kept in `<data>/config/image_backends.json`.

Aedelsten also names the model: of the image models the catalogue lists for
the provider, the one it marks good for image generation (else the first
listed) is tried first, then the Body's built-in default for that backend. An
OpenAI model whose listed endpoints lack the one the Body calls is passed over.
The person's own IMAGE_MODEL_OPENAI / IMAGE_MODEL_GEMINI still wins outright.

Only the backends the Body can call (`SUPPORTED`) can be ordered or used. With
no catalogue and no saved order the old rule stands: OpenAI first, Gemini
first when Gemini is the brain. Nothing here raises on a missing or damaged
file — unknown is treated as unknown, never as "no images".
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

SUPPORTED = ("openai", "gemini")
DEFAULT_MODEL = {"openai": "gpt-image-2", "gemini": "gemini-2.5-flash-image"}
MODEL_VAR = {"openai": "IMAGE_MODEL_OPENAI", "gemini": "IMAGE_MODEL_GEMINI"}
_ORDER_FILE = "image_backends.json"
_CATALOGUE = "aedelsten-catalogue.json"
_ALIASES = {"google": "gemini"}
# The call the Body makes, as Aedelsten names endpoints. Gemini rows list
# OpenAI-compatible names, not the native call the Body uses, so only OpenAI
# is checked.
_ENDPOINT = {"openai": "/v1/images/generations"}


def _order_path(data_root) -> Path:
    return Path(data_root) / "config" / _ORDER_FILE


def _image_rows(data_root) -> dict:
    """``{provider: [image model rows, in catalogue order]}``; empty when unknown."""
    try:
        raw = json.loads((Path(data_root) / _CATALOGUE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    models = raw.get("models") if isinstance(raw, dict) else None
    found = {}
    for row in models if isinstance(models, list) else ():
        if not isinstance(row, dict) or not isinstance(row.get("provider"), str):
            continue
        features = row.get("features")
        if row.get("purpose") == "image" or (
                isinstance(features, list) and "image_generation" in features):
            rows = found.setdefault(_ALIASES.get(row["provider"], row["provider"]), [])
            if isinstance(row.get("id"), str) and row["id"]:
                rows.append(row)
    return found


def _usable(backend: str, row: dict) -> bool:
    """False when the row lists its endpoints and the Body's call is not among them."""
    modality = row.get("modality")
    endpoints = modality.get("endpoints") if isinstance(modality, dict) else None
    need = _ENDPOINT.get(backend)
    return not (need and isinstance(endpoints, list) and endpoints and need not in endpoints)


def _for_generation(row: dict) -> bool:
    good_for = row.get("good_for")
    return isinstance(good_for, list) and "image_generation" in good_for


def capable(data_root) -> set:
    """Providers Aedelsten lists an image model for; empty when unknown."""
    return set(_image_rows(data_root))


def models_for(data_root, backend: str, env) -> list:
    """The models to try for one SUPPORTED backend, in order.

    The person's own setting alone when set; otherwise the catalogue's image
    model for the provider — the one marked good for image generation, else the
    first listed — then the built-in default (so a catalogue id the Body's call
    cannot use does not take image generation down with it).
    """
    own = env.get(MODEL_VAR[backend])
    if own:
        return [own]
    rows = [r for r in _image_rows(data_root).get(backend) or [] if _usable(backend, r)]
    rows.sort(key=lambda r: not _for_generation(r))      # stable: listing order otherwise
    return list(dict.fromkeys([r["id"] for r in rows[:1]] + [DEFAULT_MODEL[backend]]))


def load_order(data_root) -> list:
    """The person's saved order; ``[]`` when none is saved or it is unreadable."""
    try:
        raw = json.loads(_order_path(data_root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    order = raw.get("order") if isinstance(raw, dict) else None
    return [s for s in order if s in SUPPORTED] if isinstance(order, list) else []


def save_order(data_root, order) -> list:
    """Persist the order (atomically). Raises ValueError on anything not in SUPPORTED."""
    if not isinstance(order, list):
        raise ValueError("The order must be a list of backends.")
    clean = []
    for item in order:
        slot = str(item).strip().lower()
        if slot not in SUPPORTED:
            raise ValueError(f"{item} cannot be ordered: the Body can call "
                             f"{' and '.join(SUPPORTED)} for images.")
        if slot not in clean:
            clean.append(slot)
    path = _order_path(data_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"order": clean}, indent=2))
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return clean


def _ranked(data_root, held, env) -> list:
    """The held SUPPORTED backends in the order to try them."""
    default = list(SUPPORTED)
    if (env.get("AGENT_PROVIDER") or "").lower() == "gemini":
        default = ["gemini", "openai"]
    mine = [s for s in default if s in held]
    known = capable(data_root)
    if known & set(mine):
        mine = [s for s in mine if s in known]
    saved = [s for s in load_order(data_root) if s in mine]
    return saved + [s for s in mine if s not in saved]


def resolve(data_root, env) -> list:
    """Backend names for `generate_image` to try, in order, from the keys in `env`."""
    held = set()
    if env.get("OPENAI_API_KEY"):
        held.add("openai")
    if env.get("GEMINI_API_KEY") or env.get("GOOGLE_API_KEY"):
        held.add("gemini")
    return _ranked(data_root, held, env)


def state(data_root, labels: dict, env) -> dict:
    """What the Keys screen shows. `labels` maps each held key's slot to its label."""
    known = capable(data_root)
    order = _ranked(data_root, set(labels), env)
    others = sorted(s for s in labels if s in known and s not in SUPPORTED)
    return {"catalogue": bool(known),
            "backends": [{"slot": s, "label": labels[s], "supported": s in SUPPORTED,
                          "model": models_for(data_root, s, env)[0] if s in SUPPORTED else None}
                         for s in order + others]}
