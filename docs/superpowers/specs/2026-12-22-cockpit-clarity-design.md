# Cockpit Clarity Design

**Date:** 2026-12-22

## Problem

A review of every screen in a running cockpit, with a workspace of 18 pages, found these causes of
confusion.

- **Two readers for the same pages.** Browse and Explore both list and show the wiki. Whether a page
  was checked, whether its review is overdue, and the actions Edit, Verify, Lifecycle and Update
  source exist only in Explore. A reader in Browse sees none of it.
- **Two places for problems.** Lint and Explore > Health overlap. Lint shows nothing until it is run,
  although its deterministic part costs nothing. It then repeats the severity three times for each
  finding, puts the rule code first, and does not link to the page. Five pages with one problem are
  five blocks.
- **A menu of internal names.** Browse, Explore, Ask, Lint, Review and New ingestion say what the
  code calls the work. The entry that starts the work stands last, and alone on a second line of a
  phone.
- **Options before the question.** Ask opens with a checkbox about source replacements. The search of
  Browse takes 300 pixels before the first page, and its type filter works only together with words.
- **Search that hides its limit.** The server returns the ten best pages. The list calls them
  "10 matches", also when there are more.
- **Decisions without an end.** Apply and Discard ask in a dialog of the browser that names no
  consequence. Afterwards the list of pages appears and nothing says what happened.
- **An empty first screen.** The larger part of Browse says "Choose a concept from the list".

## Decision

The owner chose the scope on 2026-12-22: one reader and five tasks, with old addresses redirected and
without a change to the API, the workspace format, or the rules of review.

### Navigation and words

Library, Ask, Health and Review are the menu. **Add source** is a button beside it. The name in the
header leads to the Library.

| Before | Now |
| --- | --- |
| Browse, Explore | Library |
| Lint, Explore > Health | Health |
| New ingestion | Add source |
| Concept | Page |
| Prepare ingestion, Prepare refresh, Prepare review | Prepare proposal |
| Prepare synthesis | Ask and draft a page |
| Verify concept, Lifecycle, Update source | Verify, Status and review date, Add new version |
| unverified, unknown, stale | Not checked yet, No review date, Review overdue |

The names of the four page types stay, and so do "proposal", "Apply" and "Discard". The words of the
CLI, the MCP server and the OKF files do not change.

`/browse` and `/browse/<page>` stay the addresses of the Library, so links in answers and bookmarks
keep working. `/health` is new. `/lint` leads to it, and `/explore?concept=<page>` to that page.

### Library

- The list has one search field and a type filter that also works without words. **More filters**
  narrows by check, review date and status.
- A search first shows the ten best pages in the order of their rank. If ten come back, the list says
  that these are the best ten and offers every match.
- With no page open, the space beside the list says what the workspace holds and what to do next. An
  empty workspace gets the three steps from a source to an answer.
- A page says in words whether a person checked it, when its next review is due, and whether it is a
  draft or replaced. Its actions stand below that line.
- **Read**, **Connections** and **Evidence** are three views of one page, each with an address of its
  own.

The list, the text and the state of a page come from the small requests that Browse used. The snapshot
of the whole bundle, which can be 64 MiB, is read only for filters by state, Connections, Evidence, an
action, or Health.

A folder that is no workspace keeps its own reader in the workspace manager. It uses the same words and
views.

### Health

The deterministic checks run when the page opens. Findings are grouped by severity and then by problem.
Each problem has a sentence, its rule code, and the pages it concerns as links. Counts of checked,
overdue, draft and unlinked pages lead to the Library with that filter. The check by a model stays a
separate, explicit step, because it can cost money.

### Forms

- The question, the text or the instruction comes first. The model and "Use current sources only" stand
  in **Options**, whose heading says which model is used. Options opens by itself if the server needs a
  model name.
- Add source has three ways in one place: paste, files, and PDF or web page. Limits stand beside the
  field that they limit.
- Ask has the actions **Ask** and **Ask and draft a page**, and says what each one does.

### Review decision

The confirmation is a dialog of the cockpit. It names the number of pages, what Apply or Discard does,
and that the decision covers the whole proposal. Afterwards the Library says which decision was made and
links to the pages that changed.

## What does not change

- The API, its schemas, the generated contracts, the workspace format, and the produced OKF.
- Review shows one page at a time, states how many metadata lines the formatted view leaves out, and
  keeps the exact diff one step away.
- Apply and Discard act on the whole proposal, need a confirmation, and send the exact review ID.
- The Markdown rules: no raw HTML, no executable addresses, external links marked.
- Dependencies, and the rule that nothing loads from another host.

## Limits

- The API has no list of the pages that link to a page, so this list stands in Connections and not
  beside the text.
- "Ask and draft a page" asks the model itself. Its answer can differ from one that Ask gave before.

## Testing

Write the tests first and observe each fail for the expected reason:

- the menu, the redirects of `/lint` and `/explore`, and `/health` as a page that the server delivers;
- a type filter without words, the notice about ten results, a filter by state, a filter that Health
  hands over;
- the state of a page in words, and no state for another revision;
- Health runs its checks once on opening, groups by problem, links to pages, and never calls a model by
  itself;
- Options opens when the server asks for a model;
- the decision dialog: nothing is sent on Cancel, exactly one request on confirmation;
- browser: no sideways scroll at 360 pixels and a clean accessibility scan of each page.

## Acceptance criteria

1. Every action of Browse, Explore and Lint can be reached from the Library or Health.
2. Every address of the released cockpit leads to a page.
3. Opening the Library or a page does not request the bundle snapshot.
4. No page calls a model without a click that says so.
5. `frontend/src/api/contracts.ts` is unchanged.
