"""The key of an account with end-to-end encryption, and what it opens and seals."""

from __future__ import annotations

import base64
import binascii
import json
import os
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
SECRET_BYTES = 20
CODE_LENGTH = 32
KEY_BYTES = 32
NONCE_BYTES = 12
PREFIX = "v1."


class InvalidCodeError(ValueError):
    """The text is not a recovery code."""


class UnreadableError(ValueError):
    """The payload was not made with this key, or was changed."""


def _read_code(text: str) -> bytes:
    """Read Crockford's base32, in any case, with or without dashes and spaces."""
    code = "".join(text.upper().replace("-", "").split())
    code = code.translate(str.maketrans("OIL", "011"))
    if len(code) != CODE_LENGTH or any(letter not in ALPHABET for letter in code):
        raise InvalidCodeError
    value = 0
    for letter in code:
        value = value << 5 | ALPHABET.index(letter)
    return value.to_bytes(SECRET_BYTES)


class AccountKey:
    """Opens and seals the records of one account."""

    def __init__(self, key: bytes) -> None:
        """Use a key that was derived before."""
        self._key = key
        self._cipher = AESGCM(key)

    @classmethod
    def from_code(cls, account_id: str, code: str) -> AccountKey:
        """Derive the key from the recovery code."""
        derivation = HKDF(SHA256(), KEY_BYTES, account_id.encode(), b"mise/e2ee/v1")
        return cls(derivation.derive(_read_code(code)))

    @classmethod
    def from_hex(cls, text: str) -> AccountKey:
        """Load a stored key."""
        return cls(bytes.fromhex(text))

    def hex(self) -> str:
        """Return the key to store."""
        return self._key.hex()

    def matches(self, check: str) -> bool:
        """Whether this is the key that turned on encryption."""
        try:
            return self._open("check", check) == b"mise"
        except UnreadableError:
            return False

    def open(self, kind: str, record_id: str, payload: str) -> dict[str, Any]:
        """Return the object in a payload."""
        data: dict[str, Any] = json.loads(self._open(f"{kind}:{record_id}", payload))
        return data

    def seal(self, kind: str, record_id: str, data: dict[str, Any]) -> str:
        """Return the payload for an object."""
        nonce = os.urandom(NONCE_BYTES)
        text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
        sealed = self._cipher.encrypt(
            nonce, text.encode(), f"{kind}:{record_id}".encode()
        )
        return PREFIX + base64.b64encode(nonce + sealed).decode()

    def _open(self, context: str, payload: str) -> bytes:
        if not payload.startswith(PREFIX):
            raise UnreadableError
        try:
            sealed = base64.b64decode(payload.removeprefix(PREFIX), validate=True)
            return self._cipher.decrypt(
                sealed[:NONCE_BYTES], sealed[NONCE_BYTES:], context.encode()
            )
        except (binascii.Error, InvalidTag, ValueError) as err:
            raise UnreadableError from err
