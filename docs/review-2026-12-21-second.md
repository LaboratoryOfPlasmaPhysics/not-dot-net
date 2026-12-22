# Second review 2026-12-21 (Claude, at 1c7da0b)

Read in full: workflow, booking, tenure, AD, login, token page, storage, retention,
mail, imports, people edit. Skimmed or skipped: workflow editor, floor plan UI,
settings UI, email templates, statistics, audit log UI, CLI, migrations.
Suite before any change: 1907 passed. "Reproduced" means a throwaway test failed on it.
Still-open items of `review-2026-12-21.md` are not repeated.

## Status

All fixed 2026-12-22 except N7 (how long form data is kept), left as is by decision.
Tests: `tests/test_review_2026_12_21_second.py`, `tests/test_people_suggestions.py`.

- N2 also: a request without a start date no longer uses today; it records nothing.
  Refused contracts are listed in Operations until someone marks them as done.
- N3 is the documented procedure only. The real backup still has to be checked.
- N4 adds two columns to bookings (migration 0030): actual pickup and return days.
- N1 does not merge accounts that are already duplicated.

## Findings

| # | Severity | Finding | Where | Evidence |
|---|---|---|---|---|
| N1 | High | Login finds the account by email only. If AD's mail differs from the local email, login creates a second account with the same AD username. Happens when the AD step links a returning person's account kept under a personal address, or when a mail changes in AD, and the person logs in before the next AD sync. Afterwards the AD sync fails on the duplicate email and drops its batch, and the change-password page, when used without being logged in, crashes after changing the password, before ending sessions. Fix: look up by `ldap_username` first, as the sync does. | `frontend/login.py:233`, `backend/auth/ldap.py:916`, `frontend/change_password.py:85` | Reproduced (3 tests) |
| N2 | High | Completing an onboarding shortens the person's current contract, then adds the new one. If the add is refused (a later contract already exists), the old contract stays shortened, its original end date is recorded nowhere, and the new one is missing. Fix: do both in one transaction. | `backend/workflow_service.py:337` | Reproduced |
| N3 | High | The backup procedure copies only `encrypted` and `uploads`. `/data` also holds `page_files` (the old intranet's documents) and `floorplans`. | `docs/backup.md`, `backend/page_files.py:17`, `backend/floorplan_service.py:22` | Read |
| N4 | Medium | Resource mails can go to the wrong person. Late return: the next booker is thanked for returning it. Early return: "ready for pickup" goes to the person who already returned it. | `backend/booking_service.py:217` | Reproduced (2 tests) |
| N5 | Medium | A startup error leaves the app serving without mail worker or daily jobs, and `/healthz` stays green because "never started" counts as running. One trigger: a stored vocabularies setting that no longer fits its schema. | `backend/mail_outbox.py:201`, `app.py:104` | Both halves reproduced; NiceGUI's handling read |
| N6 | Medium | Adding or editing an overlapping employment period fails with no message: the dialogs do not catch the refusal. | `frontend/directory.py:1048`, `:1109` | Read |
| N7 | Medium, decision | Retention covers files only. Address, phones and emergency contact stay forever in the request and in each history event, even for rejected or cancelled requests. | `backend/retention.py`, `backend/workflow_service.py:436` | Read |
| N8 | Low, latent | "Suggest lab members" can be switched on for a field of the newcomer step. Nothing was exposed: it needed an admin to do that, and a valid link and email code to see it. The page would then have sent every member's name or email, ex-staff included. None of the 4 fields enabled in production is recorded as being on that step. | `frontend/workflow_step.py:299` | Reproduced (function level) |
| N9 | Low, latent | If a step is sent back to the requester and they correct the target email, the request keeps the old address. No default workflow does this. | `backend/workflow_service.py:431` | Reproduced |
| N10 | Low, dev only | Dev seeding stops at the newcomer step: it submits with the stored hash instead of the link, since 0d75112. Onboardings now reach the IT step; finishing one needs a real AD. | `backend/seeding.py` | Reproduced |

## Project

- The local suite runs on Python 3.14; the image ships 3.15.
- `docs/security-review-2026-11-19.md` is still uncommitted.
