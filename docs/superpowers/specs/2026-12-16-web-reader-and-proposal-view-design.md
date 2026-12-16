# Web Reader and Proposal View Design

**Date:** 2026-12-16

## Problem

Two pages of the web cockpit carry most of the work, and both ask more of the reader than they
have to.

- **Browse** shows either the list or one concept. Going from one concept to the next means going
  back to the list, which then has lost the search. What a claim rests on stands at the end of the
  page as `[1] [Agents](/topics/agents.md)`, away from the claim.
- **Review** shows a proposal only as a diff of source text. Of the 33 lines that one small
  ingestion adds, 21 are metadata and 5 are index and log entries. The 7 lines that a person has
  to judge stand between them, with Markdown syntax, in a fixed-width font.

The design of 2026-07-25 shows a proposal as plain text on purpose: what the model proposes is
untrusted, and a formatted view can hide a part of it. This record decides how a formatted view
can exist without giving that up.

## Decision

The owner chose both parts on 2026-12-16 from six drafts.

### Reader

Browse and a concept become one view of two panes: the list on the left, the concept on the
right, and what belongs to the concept in a margin beside its text.

- The list stays while concepts are opened, and so does a search. It groups concepts by type.
  Search results are not grouped, because they come in the order of their rank; each names its
  type.
- The margin has the citations of the page, the links in its text, its tags, its concept ID, and
  its metadata as the file has it.
- A marker such as `[1]` is a link to its citation in the margin, and the citation is highlighted.
- The section `# Citations` moves from the text to the margin only when every line below the
  heading is a citation of the form that BundleWalker writes. Otherwise it stays in the text as it
  is. Reading is permissive: nothing that a page says is left out.
- On a narrow screen either the list or the concept is shown.

### Proposal view

Review shows one page of the proposal at a time, formatted, with its changes marked in the text.
The exact diff of that page is one step away, and so is the diff of the whole proposal.

The formatted view is an aid. The persisted diff stays the authority, and these rules keep the
view honest:

1. **It is made from the diff.** A new page is the added lines of its diff. A changed page is the
   current page with its diff applied, and every context line and every removed line has to match.
   If the diff cannot be read, or does not fit the current page, there is no formatted view, the
   page says so, and the exact diff is shown.
2. **It names what it leaves out.** The only lines of a page that it does not show are metadata.
   It states how many of them change and links to the exact diff.
3. **What has no look of its own is shown as text.** Every link and every image names its address
   and its title, and a code block names what stands behind its fence. Link definitions and
   footnotes appear as they are written. Raw HTML stays text.
4. **Nothing in it acts.** Links are not links, and images are not loaded.
5. **What changes is found in the source, not in the look.** A paragraph counts as unchanged only
   if its source is the same. A change that has no visible effect, such as another heading level,
   is labelled "Markup changed".
6. **Marks do not depend on colour.** Each changed part has a label in words: "Reworded" for a
   paragraph, "Changed" for a list, "Added", "Removed", "Markup changed". Added and removed words
   are underlined and struck through, and screen readers hear where they start and end.

Files that BundleWalker writes itself, `index.md` and `log.md`, are listed apart and shown only as
a diff.

Apply and Discard stay as they are: they act on the whole proposal, ask for confirmation, and send
the exact review ID. The page counts which pages of the proposal were opened. The count is a
reminder, not a condition.

### Shell

The navigation moves from a sidebar to the top, because both views need the width. Review says
"1 waiting" while a proposal waits. The sentence about the waiting proposal appears on the pages
whose work it blocks: Ask, New ingestion, and Prepare refresh.

## What does not change

- The routes, the API, the response schemas, and the generated contracts. The comment in
  `contracts.py` that says the browser renders a diff as plain text is corrected.
- The Markdown rules of the 2026-07-25 design: no raw HTML, no executable URL schemes, external
  links marked, no resource from another origin.
- The confirmation, conflict, and reconciliation rules of Review.
- The dependencies. The Markdown tree comes from the parser that the cockpit already ships.

## Limits

- Tables and code blocks that change are shown as the old one and the new one, without marks
  inside.
- The cockpit has no list of the pages that link to a concept, because the API has none.
- The drafts use the IBM Plex typefaces. The cockpit uses the fonts of the system, because bundled
  fonts would be a new asset with a licence of its own. That is a separate decision.

## Testing

Write the tests first and observe each fail for the expected reason:

- diff: files are split by the counts of their hunks, so a removed line that looks like a file
  header is not one; the parts put together are the diff; a truncated or foreign text is refused;
  a missing newline at the end of a file survives;
- rebuilding: a changed page is restored exactly; a context line that does not match is refused;
- changes: added, removed, and reworded paragraphs, list items, a changed link address, a changed
  definition, a changed heading level;
- proposal view: the count of metadata lines, the address of links and images, no anchors and no
  images in the document, the fallback to the exact diff;
- citations: a complete section moves to the margin, a section with any other line stays, a
  heading in a code block is no heading, a marker without a citation stays text;
- reader: the list and the search stay when a concept opens; the open concept is marked;
- review: the rules for confirmation, conflict, and reconciliation as before;
- browser: no page scrolls sideways at 390 pixels, and the accessibility scan stays clean.

## Acceptance criteria

1. The diff of each file and of the whole proposal can be read in full from the Review page.
2. For every page of a proposal, the number of changed metadata lines that the formatted view does
   not show is stated, and it is right.
3. A proposal whose diff does not fit the current page is shown as its exact diff only.
4. No element of the formatted view navigates or loads anything.
5. Every sentence of a concept page is visible in the reader, in the text or in the margin.
6. The web response schemas and `frontend/src/api/contracts.ts` are unchanged.
