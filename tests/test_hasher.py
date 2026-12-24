"""Tests for watchdog.hasher.compute_hash."""

import pytest

from watchdog.hasher import compute_hash


def test_empty_string_known_digest():
    assert compute_hash("") == (
        "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    )


def test_abc_known_digest():
    assert compute_hash("abc") == (
        "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    )


def test_digest_length_is_64():
    assert len(compute_hash("anything")) == 64


def test_digest_is_lowercase_hex():
    digest = compute_hash("Mixed CASE input")
    assert digest == digest.lower()
    assert all(char in "0123456789abcdef" for char in digest)


def test_non_ascii_input():
    digest = compute_hash("café €")
    assert len(digest) == 64
    assert digest == compute_hash("café €")


def test_same_input_gives_same_hash():
    assert compute_hash("deterministic") == compute_hash("deterministic")


def test_different_inputs_give_different_hashes():
    assert compute_hash("first") != compute_hash("second")
    assert compute_hash("abc") != compute_hash("abd")


def test_non_string_input_raises_type_error():
    with pytest.raises(TypeError):
        compute_hash(None)
    with pytest.raises(TypeError):
        compute_hash(b"bytes")
    with pytest.raises(TypeError):
        compute_hash(42)
