"""Sealing what the robot keeps of the notification channels (docs/onboard.md).

The channels' secrets (webhook URLs, bot tokens) reach the robot sealed with AES-256-GCM under a key that only the
cockpit keeps on disk. The robot stores the sealed channels, and gets the key with each lease, kept in memory only:
files copied off the robot open nothing. The key travels sealed in turn, under one made from the link's token, so
that it is not readable on the network either.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os

NONCE = 12


def _aes():
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM  # here: the cockpit runs without it until used
    return AESGCM


def new_key() -> bytes:
    return os.urandom(32)


def seal(key: bytes, data: bytes, label: bytes = b"") -> str:
    """`data` sealed under `key`, as text; `label` must be the same to open it (what the sealed thing is)."""
    nonce = os.urandom(NONCE)
    return base64.b64encode(nonce + _aes()(key).encrypt(nonce, data, label)).decode()


def open_sealed(key: bytes, sealed: str, label: bytes = b"") -> bytes:
    """What seal() sealed; ValueError when the key or the label is wrong, or the text was changed."""
    raw = base64.b64decode(sealed)
    from cryptography.exceptions import InvalidTag
    try:
        return _aes()(key).decrypt(raw[:NONCE], raw[NONCE:], label)
    except InvalidTag:
        raise ValueError("not sealed with this key") from None


def link_key(token: str) -> bytes:
    """The key the channels' key travels under: from the link's token, which both ends have."""
    return hmac.new(token.encode(), b"amr-cockpit onboard link", hashlib.sha256).digest()


def available() -> bool:
    try:
        _aes()
        return True
    except ImportError:
        return False
