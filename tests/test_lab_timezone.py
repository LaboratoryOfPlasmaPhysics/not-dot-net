""""Today" and job times are lab time (review 2026-12-14, OPS-11).

The container ran in UTC: for one or two hours each night "today" was yesterday
in Paris, and the 08:00 reminders went out at 09:00 or 10:00. The process
timezone moves every date.today() and cron trigger at once; stored timestamps
stay UTC because the backend never takes a naive local time."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_the_image_runs_in_lab_time():
    assert re.search(r"^(ENV)?\s*TZ=Europe/Paris\b", (ROOT / "Dockerfile").read_text(), re.M)


def test_the_backend_never_takes_a_naive_local_timestamp():
    """With TZ set, a naive datetime.now() would store Paris time as UTC."""
    pattern = re.compile(r"datetime\.now\(\)|datetime\.today\(|\.fromtimestamp\(|time\.localtime\(")
    offenders = [
        f"{path.relative_to(ROOT)}:{n}"
        for path in (ROOT / "not_dot_net").rglob("*.py")
        for n, line in enumerate(path.read_text().splitlines(), 1)
        if pattern.search(line)
    ]
    assert offenders == []
