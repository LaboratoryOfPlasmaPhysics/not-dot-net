"""Errors in the reader's language (review 2026-12-14, UX-4).

Backend messages reached French users in English, e.g. "Bookings must start
at least 7 days from today".
"""

import ast
from pathlib import Path

import pytest

from not_dot_net.backend.booking_service import BookingValidationError
from not_dot_net.backend.user_errors import user_error
from not_dot_net.frontend.error_translations import ERROR_TRANSLATIONS
from not_dot_net.frontend.errors import translated_message

BACKEND = Path(__file__).resolve().parent.parent / "not_dot_net" / "backend"
ALWAYS_TRANSLATED = {"BookingValidationError", "BookingConflictError", "OfficeAvailabilityError"}


def _raised_templates() -> dict[str, str]:
    """template -> where, for every message raised as a literal or via user_error."""
    found = {}
    for path in BACKEND.glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if not (isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call)):
                continue
            call = node.exc
            name = getattr(call.func, "id", None)
            args = call.args[1:] if name == "user_error" else call.args
            if name == "user_error":
                name = getattr(call.args[0], "id", None)
            if args and isinstance(args[0], ast.Constant) and isinstance(args[0].value, str):
                found[args[0].value] = f"{path.name}:{node.lineno}:{name}"
            elif name in ALWAYS_TRANSLATED:
                found[f"<not a template> {path.name}:{node.lineno}"] = f"{path.name}:{node.lineno}:{name}"
    return found


def test_the_english_stays_the_message():
    exc = user_error(BookingValidationError, "Booking cannot exceed {days} days", days=30)
    assert str(exc) == "Booking cannot exceed 30 days"


def test_a_french_reader_gets_french_with_the_values_filled_in():
    exc = user_error(BookingValidationError, "Booking cannot exceed {days} days", days=30)
    assert translated_message(exc, "fr") == "Une réservation ne peut pas dépasser 30 jours"


def test_a_message_without_values_needs_no_template():
    assert translated_message(ValueError("Tenure periods cannot overlap"), "fr") \
        == "Les périodes d'emploi ne peuvent pas se chevaucher"


def test_an_untranslated_message_is_shown_as_written():
    assert translated_message(ValueError("Something new"), "fr") == "Something new"
    assert translated_message(ValueError("Tenure periods cannot overlap"), "en") == "Tenure periods cannot overlap"


def test_every_booking_error_is_translated():
    raised = _raised_templates()
    missing = [f"{where}: {tpl}" for tpl, where in raised.items()
               if where.rsplit(":", 1)[1] in ALWAYS_TRANSLATED and tpl not in ERROR_TRANSLATIONS["fr"]]
    assert missing == []


def test_no_translation_is_left_behind_by_a_reworded_message():
    raised = _raised_templates()
    stale = [tpl for tpl in ERROR_TRANSLATIONS["fr"] if tpl not in raised]
    assert stale == []


@pytest.mark.parametrize("template, french", list(ERROR_TRANSLATIONS["fr"].items()))
def test_french_uses_the_same_values(template, french):
    import string
    fields = lambda s: {f for _, f, _, _ in string.Formatter().parse(s) if f}
    assert fields(french) == fields(template)
