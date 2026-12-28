"""Tests for the key and the payloads, with the test vector of the Mise apps."""

from __future__ import annotations

import pytest

from custom_components.mise.encryption import (
    AccountKey,
    InvalidCodeError,
    UnreadableError,
)

from .conftest import CODE

ACCOUNT = "acc-1"
KEY = "d573640d9ec5e2e48fbcdb0c8e4d3ce32095817ae899cc99cae65e1a0513f7aa"
MILK = "v1.AAECAwQFBgcICQoLloVqGB/3s1KYvcVjMrtgrAz/kpeKu8GZm7A61yyjtYU="
CHECK = "v1.AAECAwQFBgcICQoLgM5tFNijgClmuWQPkVYLV9iJ2og="


@pytest.mark.parametrize(
    "code", [CODE, CODE.lower().replace("-", " "), CODE.replace("0", "O")]
)
def test_the_code_gives_the_key_of_the_apps(code: str) -> None:
    """Case, spaces, dashes and look-alike letters don't matter."""
    key = AccountKey.from_code(ACCOUNT, code)
    assert key.hex() == KEY
    assert key.matches(CHECK)
    assert key.open("task", "t1", MILK) == {"title": "Melk"}


@pytest.mark.parametrize("code", ["", "000G", CODE + "0", CODE[:-1] + "U"])
def test_other_text_is_not_a_code(code: str) -> None:
    """A code has 32 letters and digits, without U."""
    with pytest.raises(InvalidCodeError):
        AccountKey.from_code(ACCOUNT, code)


@pytest.mark.parametrize(
    ("record_id", "payload"),
    [("t2", MILK), ("t1", MILK[:-3] + "AA="), ("t1", "v2.AAAA"), ("t1", "v1.x")],
)
def test_changed_or_moved_payloads_are_refused(record_id: str, payload: str) -> None:
    """The server can't put a payload in the place of another record."""
    with pytest.raises(UnreadableError):
        AccountKey.from_hex(KEY).open("task", record_id, payload)


def test_sealing_uses_a_new_nonce_every_time() -> None:
    """The same task never looks the same."""
    key = AccountKey.from_hex(KEY)
    first, second = (key.seal("task", "t1", {"title": "Café"}) for _ in range(2))
    assert first != second
    assert key.open("task", "t1", first) == {"title": "Café"}
    assert not AccountKey.from_code("acc-2", CODE).matches(CHECK)
