"""Device-made Aedelgard keys: the backup the service cannot open.

A key the service minted (``aedk_``) was seen by the service: it returned the
raw key once and is sent it again at every sign-in. Anything sealed under that
key could in principle be opened by whoever runs the service.

A device-made key (``aedkp_``) is minted on this machine and never leaves it.
The service is given only a token derived from it (``aedt_`` + 64 hex),
HKDF-SHA256 with its own salt and info, so the token opens nothing: the sealed
mind and keyring use a different derivation of the key with a fresh random
salt per seal (``mind_sync._derive_key``). One secret for the person to keep;
the service learns nothing that opens the backup.

The cost is plain: the service holds only a hash of the token, so nobody can
recover a lost device-made key and nobody can open a backup sealed under it.
That was already true of a lost ``aedk_`` key (the service stores only its
hash); what changes is that now nobody else can open the backup either.

Stdlib only (hmac/hashlib), so the frozen launcher can use the same rule.
``mind_sync.derive_broker_auth_token`` computes the same 64 hex digits with the
cryptography package; a test keeps the two equal.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets

DEVICE_PREFIX = "aedkp_"
TOKEN_PREFIX = "aedt_"
_AUTH_SALT = b"aedelgard-auth-salt-v1"
_AUTH_INFO = b"aedelgard-broker-auth-v1"


def mint() -> str:
    """A fresh device-made key: 256 bits behind the ``aedkp_`` prefix."""
    return DEVICE_PREFIX + secrets.token_urlsafe(32)


def is_device_key(key: str | None) -> bool:
    return isinstance(key, str) and key.startswith(DEVICE_PREFIX)


def auth_hex(key: str) -> str:
    """HKDF-SHA256(ikm=key, salt=_AUTH_SALT, info=_AUTH_INFO), 32 bytes, hex."""
    if not key:
        raise ValueError("cannot derive a service token without a key")
    prk = hmac.new(_AUTH_SALT, key.encode("utf-8"), hashlib.sha256).digest()
    return hmac.new(prk, _AUTH_INFO + b"\x01", hashlib.sha256).hexdigest()


def service_token(key: str) -> str:
    """What the service is told for a device-made key."""
    return TOKEN_PREFIX + auth_hex(key)


def wire(key: str) -> str:
    """The credential to send the service for `key`.

    A device-made key is never sent: its derived token goes instead. A key the
    service minted (``aedk_``/``grk_``) is sent as it always was, because the
    service only knows that key's hash.
    """
    return service_token(key) if is_device_key(key) else key
