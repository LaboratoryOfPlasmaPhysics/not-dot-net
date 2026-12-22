"""Comparing text the way people type it."""

import unicodedata


def plain(text: str) -> str:
    """Lower case, without accents: "Hélène" is found by typing "helene"."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).lower()
