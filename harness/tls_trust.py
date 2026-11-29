"""THE ANCHORED TRUST ROOT — a frozen body must be able to verify TLS.

Field wound (2026-09-30, the iMac): a freshly-built macOS body fetched its
Mind manifest over HTTPS and died at the verifier —

    urllib error: [SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed:
        unable to get local issuer certificate (_ssl.c:1010)

Root cause, and it is a *build-environment leak*, not a network fault: a
PyInstaller bundle bakes in the OpenSSL "default verify paths" of the machine
that BUILT it (a GitHub macOS runner). On the user's Mac that baked directory
does not exist, no runtime hook sets SSL_CERT_FILE, and the bundled certifi
ships only its `cacert.pem` *data* (no importable module) — so Python's stdlib
`ssl`/`urllib` finds an EMPTY trust store and refuses every HTTPS call.

The blast radius is not one call site: `shell.py` (the Mind updater — a body
that cannot fetch its manifest can never update, including this very fix),
Tower's Aedelsten catalogue, harness Aedelsten, update checks. Twenty `urlopen`
sites, all silent losers on a bundle with an empty store.

This module is the anchor. It sets SSL_CERT_FILE to a bundle-local CA file that
actually EXISTS — but only when the ambient default cannot verify anything, so
a healthy system (Windows' cert store, Linux's /etc/ssl) is left untouched.
Never raises: a body that cannot re-anchor still runs, just without TLS.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

# Both names, because different libraries read different ones. requests/httpx
# honour REQUESTS_CA_BUNDLE; the stdlib reads SSL_CERT_FILE.
_ENV_VARS = ("SSL_CERT_FILE", "REQUESTS_CA_BUNDLE")


def default_store_is_usable() -> bool:
    """True if the ambient default trust store can actually verify a peer.

    A frozen bundle whose baked OpenSSL path is absent reports zero CA certs
    here — exactly the condition this module exists to repair. Failing closed
    (returning True on an exception) would defeat the whole point, so an
    unexpected error is treated as 'not usable' and we anchor.
    """
    try:
        import ssl

        stats = ssl.create_default_context().cert_store_stats()
        return bool(stats.get("x509_ca") or stats.get("x509"))
    except Exception:
        return False


def _candidate_bundles():
    """Yield CA-bundle paths that might exist on THIS machine, best first."""
    # 1. certifi, if it is importable (source runs, Docker, a bundled module).
    try:
        import certifi  # type: ignore

        p = certifi.where()
        if p and Path(p).is_file():
            yield Path(p)
    except Exception:
        pass

    # 2. Walk the likely frozen roots for certifi's cacert.pem. The macOS
    #    BUNDLE splits datas (Contents/Resources) from the executable dir
    #    (Contents/Frameworks is _MEIPASS) — so we must look at BOTH, and at
    #    their parents, or we reproduce the very miss we are fixing.
    roots: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        r = Path(meipass)
        roots += [r, r.parent, r.parent / "Resources", r / "Resources"]
    try:
        exe = Path(sys.executable).resolve()
        roots += [exe.parent, exe.parent.parent,
                  exe.parent.parent / "Resources"]
    except Exception:
        pass
    roots.append(Path(__file__).resolve().parent.parent)  # repo root (source)

    rels = (
        "certifi/cacert.pem",
        "Resources/certifi/cacert.pem",
        "Contents/Resources/certifi/cacert.pem",
    )
    seen: set[str] = set()
    for r in roots:
        for rel in rels:
            p = r / rel
            key = str(p)
            if key not in seen:
                seen.add(key)
                if p.is_file():
                    yield p

    # 3. A system bundle, so a bundle with no certifi at all still anchors.
    for sys_path in ("/etc/ssl/cert.pem", "/etc/ssl/certs/ca-certificates.crt",
                     "/etc/pki/tls/certs/ca-bundle.crt"):
        p = Path(sys_path)
        if p.is_file():
            yield p


def anchor_tls(force: bool = False) -> str | None:
    """Point the process at a CA bundle that exists. Returns the path used, or
    None if the ambient store was already usable (or no bundle was found).

    Idempotent and cheap: safe to call at every process entry point.
    """
    # A caller may have already set a *valid* bundle — respect it.
    for var in _ENV_VARS:
        v = os.environ.get(var)
        if v and Path(v).is_file():
            return v

    if not force and default_store_is_usable():
        return None  # healthy system (Windows cert store, Linux /etc/ssl)

    for cand in _candidate_bundles():
        s = str(cand)
        os.environ["SSL_CERT_FILE"] = s
        os.environ.setdefault("REQUESTS_CA_BUNDLE", s)
        try:
            import ssl

            ssl.set_default_verify_paths()  # pick up the new env immediately
        except Exception:
            pass
        return s
    return None
