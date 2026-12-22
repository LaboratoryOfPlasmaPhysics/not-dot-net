# UI/UX review: Settings and everyday pages, 2026-12-22

Commit `fde5bfc`, run locally with made-up people. Seen as admin and ordinary staff at 1280 px,
and at 375 px in French. Follows `ux-review-2026-12-22.md`, whose 24 findings are fixed.
**Status, 2026-12-22: S1 to S7, S10, S11 (Vocabularies only), U1 to U4 and U9 fixed**, plus one found on the way: saving the
mail settings twice put back the old password. Still open: S8, S9, S11 (Services), S12 to S14, U5 to U8. "Seen" = reproduced in a browser; "code" = read only.

## Settings

| # | Severity | Principle | What happens | Fix | Proof |
|---|---|---|---|---|---|
| S1 | **High** | H1, H5 | "Reset to defaults" resets the stored values but the form keeps the old ones. The next Save puts them back. | Refill the form after a reset. | Seen: 99 stayed on screen |
| S2 | **High** | H5 | A list (Sites, Employers...) used by request forms can be deleted. The question only says "Delete vocabulary 'sites'?". Afterwards the Visitor form's Site box is empty. | Refuse while a form uses it and name the forms, as field definitions already do. | Seen |
| S3 | **High** | H5, H3 | "Reset to default" on an email template acts at once, with no question. A customised text is lost. | Ask first, as the other sections do. | Seen |
| S4 | Medium | `form.dirtyGuard` | Leaving or reloading with unsaved changes gives no warning. | Reuse the request forms' leave warning; show "Unsaved changes" by Save. | Seen |
| S5 | Medium | H6, H8, proximity | 14 identical closed rows mix everyday lists, server settings and one-off imports. No search, no grouping. | Menu on the left in groups, one section on the right (below). | Seen |
| S6 | Medium | `tab.route` | A section has no address. Reload closes everything; a colleague can't be sent a link. | `/?tab=settings&section=mail`. | Seen |
| S7 | Medium | H1 | The mail outbox table is drawn twice, and its Pending/Failed tabs sit under it. | Draw once, tabs above. | Seen |
| S8 | Medium | H2, H6 | Roles: permission explanations exist only on hover. A new role asks for a "Key". The default role is shown by key. | Explanation under each box; derive the key from the name; show names. | Seen |
| S9 | Medium | H9 | No "Test connection" for the directory, though a wrong value stops AD logins. "Send test email" uses the saved values, not those on screen, and doesn't say so. | Add the test; say "Save first" or test what is on screen. | Code |
| S10 | Medium | H6 | Someone with settings access but not super-user sees Mail, LDAP, Organization and Email templates, and learns only on opening that they are closed. | Lock icon on the row, or hide them. | Code |
| S11 | Low | Label (WCAG 4.1.2) | Delete buttons in Vocabularies and the edit/delete buttons in Services have no name for a screen reader. | Name them ("Delete Sites"). | Code |
| S12 | Low | H1 | Nothing shows whether a mail password is stored, nor which email templates were changed. | "A password is set"; a "Customised" tag. | Code |
| S13 | Low | Proximity, H4 | One-word fields span the page; help sits as far from its own field as from the next. Two field styles. Encryption shows `start_tls`. | Narrower column, help tight under its field, one style, readable choices. | Seen |
| S14 | Low | Translation | Import results are English only ("3 created, 2 updated"). | Translate. | Code |

### Proposed layout

Left menu, one section open on the right, a search box above the menu:

- **Lists and forms**: Workflows, Vocabularies, Field definitions, Services
- **Rules**: Bookings, Dashboard, Files
- **People and access**: Roles
- **Emails**: Email templates, Email server, Outbox
- **System**: Organization, Directory (LDAP), Import / export, Personnel history import

On a phone the menu is the page and a section opens over it.

## Everyday pages

| # | Severity | Principle | What happens | Fix | Proof |
|---|---|---|---|---|---|
| U1 | Medium | H7 | People: "helene moreau" finds nobody, "hélène moreau" does. | Ignore accents. | Seen |
| U2 | Medium | H8, contrast | Dashboard with nothing waiting: the best place says "Nothing pending", the main button comes third. The shortcuts vanish as soon as something waits. | Shortcuts, New request included, in one fixed row on top; hide the empty block. | Seen |
| U3 | Medium | Mapping | Booking: the dates are changed at the top of the page while the form is inside a card further down. | Put the dates in the card's form too. | Seen |
| U4 | Medium | Signifier | Booking: Windows / Ubuntu / Fedora look like text, not a required choice. | Radio buttons or outlined chips. | Seen |
| U5 | Medium | H7 | People, pages, services and requests each have their own search; none covers all. | One search box in the header. | Seen |
| U6 | Low | H7 | People: no team filter; at 375 px, 101 people make a 15 600 px page. | Team filter and count; compact rows on a phone. | Seen |
| U7 | Low | White space | Opening a person or a computer leaves a large hole beside it. | Open details in a side panel. | Seen |
| U8 | Low | Proximity | Approval page: what must be judged is below the history. | Data and buttons first, history after. | Seen |
| U9 | Low | H4 | "Available" badge sits at a different place depending on text length. | Fixed corner. | Seen |

## Heuristics

H1: S1, S7, S12. H2: S8. H3: S3, S4. H4: S13, U9. H5: S1, S2, S3. H6: S5, S8, S10.
H7: U1, U5, U6. H8: S5, U2. H9: S9. H10: no finding; most settings carry a help line.
Sound: none. Respect: no finding.

## What works well

- Settings have plain labels and help in both languages; most resets ask first.
- New request tiles say what each request is for.
- The request list says who each request waits for; open requests stay listed whatever the period.
- No page scrolls sideways at 375 px.

## False positives

- "Requests older than 30 days disappear": no, open ones are always listed.
- Services page empty: my own database edit, hidden by the 30-second settings cache.
- A click on a person that did nothing: once, not reproduced in four timed tries.
- `admin_staff` shown raw: sample data.

## Not covered

Saving in the workflow editor, a real AD or mail server, a real screen reader, the floor plan,
tests with real people.

## Acceptance criteria

1. Given a changed setting, when the section is reset, then the form shows the default values.
2. Given a list used by a form, when Delete is chosen, then it is refused and the forms are named.
3. Given a customised email template, when Reset is chosen, then a question comes first.
4. Given an unsaved setting, when the page is left or reloaded, then the browser asks first.
5. Given a section is open, when the page is reloaded, then the same section is open.
6. The outbox shows each mail once, under its Pending/Failed tabs.
7. Each permission's explanation is readable without a mouse.
8. If the directory test fails, the typed values are kept and the reason is shown.
9. A screen reader announces each delete button with the name of what it deletes.
10. Given "helene moreau", then Hélène Moreau is found.
11. Given requests are waiting, then the dashboard shortcuts are still there.
12. A booking can change its dates without leaving the card.
13. At 375 px, a settings section can be opened, saved and left.
