# Web Cockpit Typeface Design

**Date:** 2026-12-16

## Problem

The drafts of the web cockpit use IBM Plex. The cockpit used the fonts of the system, because the
project kept fonts out of packaged assets and a bundled font brings a license of its own. The same
page therefore looked different on macOS, Windows, and Linux, and the serif of the reading text
varied most.

## Decision

The owner chose IBM Plex on 2026-12-16, after a comparison of both in the real cockpit.

- The cockpit uses IBM Plex Sans for its interface, IBM Plex Serif for the text of concepts and
  proposals, and IBM Plex Mono for paths, IDs, and diffs. The fonts of the system remain in each
  stack behind Plex.
- The fonts ship with the package. Nothing is loaded from another host, so the content security
  policy stays as it is.
- Only IBM's own Latin1 subsets are bundled, and only the weights in use: Sans 400, 500, 600, 700;
  Serif 400, 400 italic, 700, 700 italic; Mono 400, 500, 600. Each `@font-face` names the Latin1
  range, so any other character comes from the next font of the stack.
- The files come unchanged from IBM's npm packages `@ibm/plex-sans` 2.0.0, `@ibm/plex-serif` 2.0.0,
  and `@ibm/plex-mono` 2.5.0. They are copied into the repository, not installed as dependencies.
- Weight 650, which a static font does not have, becomes 600.

## License

IBM Plex is licensed under the SIL Open Font License 1.1 with the Reserved Font Name "Plex".

- `LICENSES/OFL-1.1.txt` is IBM's license file, byte for byte, and joins the license files of the
  package. The license expression becomes `GPL-3.0-or-later AND CC0-1.0 AND OFL-1.1`.
- License Scope names the font folder, and the third-party notices name the packages, versions,
  and IBM's copyright line.
- BundleWalker does not subset, convert, or otherwise change the files, since a changed font may
  not keep the reserved name. Vite renames them with a content hash; their bytes stay the same.
- The rule in CONTRIBUTING.md that kept fonts out of packaged assets now keeps remote fonts out,
  and allows only the font files that License Scope lists.

## Cost

The 11 files are 237 KB together. A browser loads only the faces a page uses; the reader and
Review needed about 75 KB in the comparison. Plex Serif is a little wider than Charter, so some
lines wrap earlier.

## Testing

- The fonts in the repository are exactly the pinned IBM files, and License Scope and the
  notices name them.
- The license file is IBM's, pinned by digest, and is declared in the package metadata.
- The wheel contains the font files and no other font.
- The browser checks keep a clean accessibility scan and no sideways scroll.
