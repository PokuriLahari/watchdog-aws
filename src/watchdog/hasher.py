"""Hash text content deterministically."""

import hashlib


def compute_hash(text: str) -> str:
    """Return the lowercase SHA-256 hex digest of *text* encoded as UTF-8."""
    if not isinstance(text, str):
        raise TypeError("text must be str")
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
