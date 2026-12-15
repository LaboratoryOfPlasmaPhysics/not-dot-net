# UI review — Pages area — 2026-12-15

Scope: the Pages tab, the page editor, the page view at `/pages/<slug>`, and the
page cards on the dashboard. The earlier reviews (2026-10-14, 2026-11-12,
2026-12-14) came before sections, drafts, files and the zip import, so this area
had not been reviewed.

How it was checked: a local copy of the prod data (84 pages, 79 imported drafts),
as admin and as a guest, at 1280 px and 375 px. Screenshots and aria snapshots are in
`/tmp/claude-6516/s/641743018171/scratchpad/review/`. Each finding was checked
against the code. Findings that only show on dev data were left out. For example,
the dashboard cards read "Published page." only because that is the dev content.

## Status

Done on 2026-12-15, locally, not deployed: #1–#13. Tests: `tests/test_pages_review_fixes.py`.

- #1, #3: a logged-in reader opens a page inside the Pages tab: a plain click
  opens it in place, and `/pages/<slug>` redirects there. Back shows the list
  as it was left. Guests keep the standalone page. Managers get Edit, and
  Publish on a draft.
- #12: the "Draft" badge is gone from the Pages tab. Drafts never mix with
  published pages there, since they always sit in the Drafts block.
- #14: the editor has a Files strip: open, copy a Markdown link, remove (asks
  first), and add files (25 MB each). A new page is saved first, since files are
  stored by page id. Attach and remove check `manage_pages` and are audited.
- #15: the import builder (git-ignored) strips dot leaders. A leader at the end of a
  cell or line goes, with its page number; a run inside a line (a form's blank)
  becomes "…". The v3 bundle was patched from v2 without rerunning Docling
  (10 pages change).

## Who uses it

- **Page managers.** Today that is the admin. Their job right now is to read the
  79 imported drafts one by one, fix them or delete them, and publish the good ones.
  That is the core task, and it is costly.
- **Readers.** Everyone in the lab, plus guests for published pages. They open a
  page from the dashboard or the Pages tab and read it, sometimes on a phone.

## Newcomer's first look

- The page titles look like links and behave like links. The pencil and the bin
  are clear. The "Drafts (79)" row looks like it can be opened, and it opens.
- After a click on a title, the whole app frame goes away. The tab bar is
  replaced by a different blue header with a back arrow. The arrow goes to `/`.
  The Pages tab comes back with the search cleared and the drafts closed again.
- On a draft, a manager sees the orange banner, but there is no way to edit
  or publish the page from where they are reading it.

## Containers and their states

| Container | loading | empty | ready | error | warning |
|---|---|---|---|---|---|
| Pages tab | brief blank (timer render), acceptable | "No pages yet" ✓; "No page matches this search" ✓ | ✓ | none of its own; generic error handling | — |
| Page editor (form) | — | new page starts empty ✓ | ✓ | required title → toast that names no field (#5) | no warning when changing the slug of a published page (#8) |
| Delete dialog | — | — | ✓ names the page and says links break | — | does not say the page's files are deleted too (#10) |
| Page view | server-rendered | "Page not found" ✓ (also for a draft seen by a guest, on purpose) | ✓ | — | draft banner ✓ |

## Findings

| # | Sev | Behave / principle | Place | Finding | Fix |
|---|---|---|---|---|---|
| 1 | High | H7 Efficiency; Gulf of execution | Page view, as a manager | To review a draft, the manager reads it at `/pages/<slug>`. To change it, they go back, type the search again, open Drafts, and click the pencil. With 79 drafts, they do this 79 times. | Put **Edit** (and **Publish** on a draft) next to the draft banner for managers. Edit opens the same editor. |
| 2 | Medium | `form.dirtyGuard`; H3 | Editor → Cancel | The unsaved-changes check only compares the title and the text. If you change the section, the published switch, the slug or the sort order and press Cancel, the change is dropped without a question. *(code: `_is_dirty` gets `(title, content)` only)* | Compare all six fields. |
| 3 | Medium | Stable frame (H4); H3 | Page view, logged in | Opening a page swaps the app header (tabs, Admin, account) for the guest header. The back arrow goes to `/`, so the search and the opened drafts are lost. | For a logged-in user, keep the normal header. Make the arrow go back in history (`history.back()` when there is a referrer from the app, `/` otherwise). |
| 4 | Medium | Responsive; readability | Page view at 375 px | Narrow table columns break inside words: "Fil / e", and "PDF" one letter per line. Cause: `.page-content { overflow-wrap: anywhere }` also lets table cells shrink below a word's width, even though the table scrolls sideways. | `.page-content th, .page-content td { overflow-wrap: normal; }`. The table already scrolls. |
| 5 | Medium | `field.invalid`; H9 | Editor → Save with no title | A red toast at the bottom reads "This field is required". It doesn't say which field, and the field itself is not marked. | Mark the Title field as invalid, with the message under it, and put focus on it. |
| 6 | Medium | Accessibility (name, role) | Pages tab search | The search box has no label, only a placeholder. Its accessible name comes out as "Clear", from the clear button. | Give it a label or `aria-label` ("Search pages by title"). |
| 7 | Medium | H6 Recognition | Pages tab search | The search only matches titles. Many imported titles are file names ("20132911-cnrs-charte-ssi-fr"). Someone looking for "VPN" or "mission" cannot find a page that has the word only in its text. | Also match the page text. Show title hits first. |
| 8 | Low | H5 Error prevention | Editor → Slug | Changing the slug of a published page breaks every link to it. Nothing warns about that. | Under the field, when the slug differs from the saved one on a published page: "Old links to this page will stop working". |
| 9 | Low | H2 Users' words | Editor | "Slug" is developer jargon (the French "Identifiant URL" is better). "Sort order" shows 1000 for imported pages, and nothing says whether low or high comes first. | "Web address" + the full URL as a hint; "Order (lower first)". |
| 10 | Low | `confirm.destructive` | Delete dialog | The text always says "Published links to it will break", even for a draft. It doesn't say that the attached files are deleted too, which they are (`delete_page_files`). | Draft: "Delete the draft "X" and its N files?" Published: add the files. |
| 11 | Low | H10 Help | Editor | Markdown with tables, but no hint about the syntax. | A "Formatting help" link above the text, opening a short cheat sheet (headings, lists, links, tables). |
| 12 | Low | No stuttering (H8) | Pages tab | "Pages" heading / "New page" / "Search pages by title" / "No page matches this search": "page" four times in a few lines. Inside "Drafts (5)", every row also has a "Draft" badge. | "New" / "Search by title" / "No match". Drop the badge inside the Drafts block, and keep it only where drafts and published pages are mixed. |
| 13 | Low | Accessibility | Pages tab, editor | Each row's buttons are named just "Edit" and "Delete". A screen reader hears "Edit, Delete, Edit, Delete…". The editor dialog has no name, and the text editor has no label. | `aria-label="Edit <title>"`. Name the dialog "Edit page <title>" / "New page". Label the text editor "Content (Markdown)", which is already in i18n as `page_content`. |
| 14 | Low | Gap (files) | Editor | Pages carry files, but the editor neither lists nor accepts them. A manager can't attach a PDF to a new page, or see what an imported page holds. | A "Files" strip under the toolbar: the names (copy the link), plus upload and remove. Only needed when the first hand-written page needs a file. |
| 15 | Low | Content | Imported PDFs | Tables of contents carry the dot leaders ("SCOPE……… 4"), which take whole lines in the rendered table. | Strip runs of 5 or more dots in the builder's tidy step. Do it at the next re-import, not by hand. |

Outside the scope, but seen: the dashboard shows **New request** twice, once in
the quick-action row and once next to "All requests" (stutter, H8).

## The ten heuristics

| # | Heuristic | Answer |
|---|---|---|
| H1 | System status | Good: the Draft badge, the draft banner, the count in "Drafts (79)". No finding. |
| H2 | Users' words | #9. |
| H3 | Control and freedom | #2, #3. The editor is persistent, so Escape doesn't drop text (checked). |
| H4 | Consistency | #3, the frame changes on the page view. |
| H5 | Error prevention | #8, #10. |
| H6 | Recognition | #7. The section picker offers the existing sections, which is good. |
| H7 | Efficiency | #1. |
| H8 | Minimal design | #12. |
| H9 | Error recovery | #5. |
| H10 | Help | #11. |

Other groups:
- **Interaction (Norman):** #1 is a gulf of execution, and #3 is a mapping issue (where the arrow takes you).
- **Perception:** each single-line page gets its own shadowed card. A plain list with dividers would group better under each section heading. Low, cosmetic, so not listed above.
- **Language:** #9, #12.
- **Sound:** no finding.
- **Respect:** no finding.

## What already works well

- Drafts are hidden from guests completely: no title, and the files return 404.
  Managers get a clear orange banner instead.
- Drafts sit in one closed block, so they don't bury the five real pages. A search
  opens the block when it has hits.
- The editor is persistent, and it asks before throwing away title or text edits.
- The delete confirmation names the page and the effect, and its button reads
  "Delete", not "OK".
- At 1280 px, page content is readable: real headings, tables with borders, and
  the original document linked at the top with its size.
- The section picker allows a new section and suggests the existing ones.

## Acceptance criteria

1. Given I manage pages and open a draft at `/pages/<slug>`, when I click **Edit** in the draft banner, then the editor opens on that page. After I save, I am back on the same page view, showing the new content.
2. Given I manage pages and view a draft, when I click **Publish**, then the banner disappears and a guest can open the page.
3. Given I changed only the section (or the published switch, slug or order) in the editor, when I press Cancel, then I am asked before the change is discarded.
4. Given I am logged in and open a page from the Pages tab, then the normal app header with its tabs is still shown. When I click back, then I return to the Pages tab with my search and the open Drafts block as I left them.
5. At 375 px, the welcome-day table shows "File" and "PDF" on one line each. The table scrolls sideways instead of breaking words.
6. Given the title is empty, when I press Save, then the Title field shows "Required" under it and has the focus. Nothing is saved.
7. A screen reader announces the search box as "Search pages by title", and the row buttons as "Edit <page title>" and "Delete <page title>".
8. Given a draft whose text contains "VPN" but whose title doesn't, when I type "vpn" in the search, then that draft is listed.
9. Given a published page, when I change its slug in the editor, then a warning under the field says old links will stop working, before I save.
10. Given a draft with 3 files, when I click Delete, then the dialog says the draft and its 3 files will be deleted. It does not mention published links.
11. In the Drafts block, rows show no "Draft" badge. In search results that mix both kinds, drafts keep the badge.

## Next step

The most costly task here is reviewing and publishing the 79 drafts. A cognitive
walkthrough of that task (`/ui-ux-behaves:walkthrough`) would test #1–#3 before
building them.
