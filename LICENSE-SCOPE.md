# BundleWalker License Scope

BundleWalker is an open-source distribution with a path-based license map: most project-owned
material uses GPL-3.0-or-later, while the five convention preset resources use CC0-1.0. This page
is the authoritative scope map; read the exact [GNU GPL text](LICENSE) and [CC0 legal
code](LICENSES/CC0-1.0.txt) for the license terms. The web UI also ships IBM's Plex fonts under
their own license, the SIL Open Font License 1.1. Start with the [README](README.md) for the
product overview, and see [Contributing](CONTRIBUTING.md) for the inbound terms that apply to each
contribution path.

## GPL-3.0-or-later

All other project-owned files are licensed under GPL-3.0-or-later. This includes BundleWalker's
application code, tests, documentation, internal agent prompts, and repository configuration.

See the complete [GNU General Public License version 3](LICENSE). BundleWalker grants the option
to use GPL version 3 or any later version.

Copyright (C) 2026 Hendrik Reh

## CC0-1.0 convention presets

Exactly these convention preset resources are dedicated under CC0-1.0:

- `src/bundlewalker/convention_presets/agent-context.md`
- `src/bundlewalker/convention_presets/default.md`
- `src/bundlewalker/convention_presets/personal-workbook.md`
- `src/bundlewalker/convention_presets/research-agent.md`
- `src/bundlewalker/convention_presets/software-agent.md`

The CC0 dedication applies to the source resources and to their preset content copied into a
generated `conventions.md`. See the complete [CC0 1.0 Universal legal
code](LICENSES/CC0-1.0.txt).

## User content and generated workspaces

BundleWalker does not claim copyright in user-provided sources, user-authored knowledge, or
model-generated content merely because BundleWalker processed it. The CC0 convention scaffolding
does not restrict the terms users choose for their generated workspaces. Users remain responsible
for rights in their inputs and any third-party material.

## SIL Open Font License 1.1: IBM Plex fonts

The files in `frontend/src/assets/fonts/ibm-plex/` are IBM Plex Sans, IBM Plex Serif, and IBM
Plex Mono, Copyright © 2017 IBM Corp. with Reserved Font Name "Plex". They are not project-owned
and not licensed under GPL-3.0-or-later. The build copies them, under content-hashed names, to
`src/bundlewalker/interfaces/web/static/assets/`, and the packages carry them from there.

They are IBM's own Latin1 subsets from the npm packages listed in
[Third-Party Notices](THIRD_PARTY_NOTICES.md), byte for byte. Because the license reserves the
name "Plex", BundleWalker does not change them. See the complete
[SIL Open Font License 1.1](LICENSES/OFL-1.1.txt) with IBM's copyright notice.

## Third-party software

BundleWalker's dependencies retain their own copyrights and licenses. They are not relicensed by
this repository.
