"""Token encryption and the random values behind sign-in."""

import base64
import secrets

import pytest
from cryptography.fernet import Fernet

from issue_solver.core.crypto import (
    TokenCipher,
    generate_key,
    hash_secret,
    is_valid_key,
    new_secret,
    same_secret,
)
from issue_solver.core.exceptions import AuthError

TOKEN = "gho_16C7e42F292c6912E7710c838347Ae178B4a"


class TestKeys:
    def test_a_generated_key_is_valid_and_different_every_time(self) -> None:
        first, second = generate_key(), generate_key()
        assert is_valid_key(first) and is_valid_key(second)
        assert first != second

    @pytest.mark.parametrize(
        "bad",
        ["", "short", "not base64 !!!", "é" * 44, Fernet.generate_key().decode()[:-2]],
    )
    def test_things_that_are_not_keys_are_refused(self, bad: str) -> None:
        assert is_valid_key(bad) is False

    @pytest.mark.parametrize(
        "placeholder",
        [
            "a" * 43 + "=",
            "A" * 43 + "=",
            "0" * 43 + "=",
            "AAAAAAAABBBBBBBBCCCCCCCCDDDDDDDDEEEEEEEEFFF=",
            base64.urlsafe_b64encode(bytes(32)).decode(),
            base64.urlsafe_b64encode(b"abcd" * 8).decode(),
        ],
    )
    def test_a_well_formed_but_obviously_fake_key_is_refused(self, placeholder: str) -> None:
        assert is_valid_key(placeholder) is False

    def test_a_key_with_just_enough_variety_is_accepted(self) -> None:
        assert is_valid_key(base64.urlsafe_b64encode(bytes(range(16)) * 2).decode()) is True
        almost = bytes(range(15)) + b"\x00" * 17  # 15 different byte values: one short
        assert is_valid_key(base64.urlsafe_b64encode(almost).decode()) is False

    def test_a_cipher_cannot_be_made_from_a_bad_key(self) -> None:
        with pytest.raises(AuthError, match="TOKEN_ENCRYPTION_KEY"):
            TokenCipher("nope")


class TestEncryption:
    def test_a_token_survives_a_round_trip(self) -> None:
        cipher = TokenCipher(generate_key())
        assert cipher.decrypt(cipher.encrypt(TOKEN)) == TOKEN

    def test_the_stored_text_does_not_contain_the_token(self) -> None:
        stored = TokenCipher(generate_key()).encrypt(TOKEN)
        assert TOKEN not in stored
        assert "gho_" not in stored

    def test_the_same_token_encrypts_differently_each_time(self) -> None:
        cipher = TokenCipher(generate_key())
        assert cipher.encrypt(TOKEN) != cipher.encrypt(TOKEN)

    def test_unicode_and_empty_text_round_trip(self) -> None:
        cipher = TokenCipher(generate_key())
        for text in ("", "ünïcödé ✓", "a" * 5000):
            assert cipher.decrypt(cipher.encrypt(text)) == text

    def test_a_different_key_cannot_read_it(self) -> None:
        stored = TokenCipher(generate_key()).encrypt(TOKEN)
        with pytest.raises(AuthError, match="Sign in again"):
            TokenCipher(generate_key()).decrypt(stored)

    def test_damaged_or_foreign_data_cannot_be_read(self) -> None:
        cipher = TokenCipher(generate_key())
        stored = cipher.encrypt(TOKEN)
        tampered = stored[:-4] + ("AAAA" if not stored.endswith("AAAA") else "BBBB")
        for bad in (tampered, "", "not encrypted at all", "é", TOKEN):
            with pytest.raises(AuthError, match="Sign in again"):
                cipher.decrypt(bad)

    def test_errors_never_contain_the_token_or_the_stored_text(self) -> None:
        cipher = TokenCipher(generate_key())
        stored = cipher.encrypt(TOKEN)
        with pytest.raises(AuthError) as caught:
            TokenCipher(generate_key()).decrypt(stored)
        assert TOKEN not in str(caught.value)
        assert stored not in str(caught.value)


class TestSecrets:
    def test_new_secrets_are_long_random_and_url_safe(self) -> None:
        values = {new_secret() for _ in range(50)}
        assert len(values) == 50
        assert all(len(value) >= 43 for value in values)  # 256 bits
        assert all(value.replace("-", "").replace("_", "").isalnum() for value in values)

    def test_a_hash_is_stable_hex_and_does_not_reveal_the_value(self) -> None:
        digest = hash_secret("abc")
        assert digest == hash_secret("abc")
        assert len(digest) == 64 and int(digest, 16) >= 0
        assert "abc" not in digest
        assert hash_secret("abd") != digest

    def test_secrets_compare_equal_only_when_identical(self) -> None:
        assert same_secret("abc", "abc")
        assert not same_secret("abc", "abd")
        assert not same_secret("abc", "abcd")
        assert not same_secret("", "x")
        assert same_secret("é", "é")

    def test_secrets_are_compared_with_the_constant_time_primitive(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # `a == b` gives the same answers but leaks timing, so the answer alone cannot catch it.
        calls: list[tuple[bytes, bytes]] = []
        real = secrets.compare_digest

        def spy(a: bytes, b: bytes) -> bool:
            calls.append((a, b))
            return real(a, b)

        monkeypatch.setattr(secrets, "compare_digest", spy)
        assert same_secret("abc", "abc")
        assert calls == [(b"abc", b"abc")]
