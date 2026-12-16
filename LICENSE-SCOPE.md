# BundleWalker License Scope

## BundleWalker Noncommercial License 1.0

The five convention preset files, bundled fonts and third-party material
listed below retain their own terms.

All other project-owned files are licensed under LicenseRef-BundleWalker-NC-1.0.
The [full license](LICENSE) covers the application, web interface, tests,
documentation, internal agent prompts and repository configuration.

You may use, modify and share this version for noncommercial purposes.
Commercial deployments and paid services require separate permission.
Copies previously released under GPL-3.0-or-later retain those permissions.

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
Plex Mono, Copyright © 2017 IBM Corp. with Reserved Font Name "Plex". They retain their own
license. The build copies them, under content-hashed names, to
`src/bundlewalker/interfaces/web/static/assets/`, and the packages carry them from there.

They are IBM's own Latin1 subsets from the npm packages listed in
[Third-Party Notices](THIRD_PARTY_NOTICES.md), byte for byte. Because the license reserves the
name "Plex", BundleWalker does not change them. See the complete
[SIL Open Font License 1.1](LICENSES/OFL-1.1.txt) with IBM's copyright notice.

## Third-party software

BundleWalker's dependencies retain their own copyrights and licenses. They are not relicensed by
this repository.
