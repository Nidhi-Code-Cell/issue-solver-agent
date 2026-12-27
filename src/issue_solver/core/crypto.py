"""Encryption of stored GitHub tokens, and the random values used for sign-in.

Tokens are encrypted with Fernet (AES-128-CBC with an HMAC), so a copy of the database is not enough
to use anyone's GitHub account: the key lives only in the server's environment. Nothing here ever
puts a secret into an error message.
"""

import base64
import binascii
import hashlib
import secrets

from cryptography.fernet import Fernet, InvalidToken

from issue_solver.core.exceptions import AuthError


def generate_key() -> str:
    """A new random encryption key, ready to put in ``TOKEN_ENCRYPTION_KEY``."""
    return Fernet.generate_key().decode("ascii")


# A random 32-byte key has about 30 different byte values. A key with fewer than this is not random:
# it is a placeholder such as "AAAA...=" that would "protect" real tokens with a guessable secret.
MIN_DISTINCT_KEY_BYTES = 16


def is_valid_key(key: str) -> bool:
    """True if ``key`` is a well-formed Fernet key that also looks random."""
    try:
        Fernet(key.encode("ascii"))
        raw = base64.urlsafe_b64decode(key.encode("ascii"))
    except (ValueError, TypeError, UnicodeEncodeError, binascii.Error):
        return False
    return len(set(raw)) >= MIN_DISTINCT_KEY_BYTES


class TokenCipher:
    """Encrypts and decrypts short secrets such as a GitHub access token."""

    def __init__(self, key: str) -> None:
        if not is_valid_key(key):
            raise AuthError(
                "TOKEN_ENCRYPTION_KEY is not a valid key. Generate one with generate_key()."
            )
        self._fernet = Fernet(key.encode("ascii"))

    def encrypt(self, plaintext: str) -> str:
        return self._fernet.encrypt(plaintext.encode("utf-8")).decode("ascii")

    def decrypt(self, ciphertext: str) -> str:
        """The original text. Raises ``AuthError`` for a wrong key or damaged data."""
        try:
            return self._fernet.decrypt(ciphertext.encode("ascii")).decode("utf-8")
        except (InvalidToken, ValueError, UnicodeError) as exc:
            raise AuthError(
                "The stored GitHub token cannot be read (the encryption key changed or the data "
                "is damaged). Sign in again."
            ) from exc


def new_secret() -> str:
    """A random 256-bit value, url-safe: session ids and OAuth ``state`` values."""
    return secrets.token_urlsafe(32)


def hash_secret(value: str) -> str:
    """SHA-256 of a session id. Only the hash is stored, so a database copy holds no session."""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def same_secret(a: str, b: str) -> bool:
    """Constant-time comparison, so response timing reveals nothing about the value."""
    return secrets.compare_digest(a.encode("utf-8"), b.encode("utf-8"))
