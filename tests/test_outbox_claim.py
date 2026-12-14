"""Two pods draining the outbox never send the same mail (review 2026-12-14,
OPS-10): a rolling deploy runs the old and new pod side by side."""

import uuid

from sqlalchemy.dialects import postgresql

from not_dot_net.backend.mail_outbox import _claim_statement


def test_a_row_being_sent_is_locked_and_skipped_by_the_other_pod():
    sql = str(_claim_statement(uuid.uuid4()).compile(dialect=postgresql.dialect()))
    assert "FOR UPDATE SKIP LOCKED" in sql
