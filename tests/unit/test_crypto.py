import pytest

from encstore.client.crypto import decrypt_blob, derive_keys, encrypt_blob, token_for_keyword
from encstore.client.keywords import extract_keywords, token_for_query, tokens_for_text

KEYS = derive_keys("correct horse", b"0123456789abcdef", iterations=1000)


def test_roundtrip():
    blob = encrypt_blob(KEYS.k_enc, b"hello cloud", b"file1")
    assert decrypt_blob(KEYS.k_enc, blob, b"file1") == b"hello cloud"


def test_tamper_detected():
    blob = bytearray(encrypt_blob(KEYS.k_enc, b"hello", b"file1"))
    blob[-1] ^= 1
    with pytest.raises(ValueError):
        decrypt_blob(KEYS.k_enc, bytes(blob), b"file1")


def test_wrong_aad_fails():
    blob = encrypt_blob(KEYS.k_enc, b"hello", b"file1")
    with pytest.raises(ValueError):
        decrypt_blob(KEYS.k_enc, blob, b"file2")


def test_nonce_uniqueness():
    nonces = {encrypt_blob(KEYS.k_enc, b"x", b"f")[1:13] for _ in range(200)}
    assert len(nonces) == 200


def test_key_separation_and_tokens():
    assert len({KEYS.k_enc, KEYS.k_name, KEYS.k_search, KEYS.k_auth}) == 4
    assert token_for_keyword(KEYS.k_search, "cloud") == token_for_keyword(KEYS.k_search, "cloud")
    other = derive_keys("different", b"0123456789abcdef", iterations=1000)
    assert token_for_keyword(other.k_search, "cloud") != token_for_keyword(KEYS.k_search, "cloud")


def test_keywords():
    assert extract_keywords("The Cloud, cloud! storage a an") == ["cloud", "storage"]
    assert tokens_for_text(KEYS.k_search, "cloud storage")[0] == token_for_query(KEYS.k_search, "cloud")
