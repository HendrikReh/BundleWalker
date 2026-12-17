# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Backups of a workspace: one ZIP archive that holds its files and a manifest of them.

An archive that is to be restored is trusted in nothing: whatever it says is checked before
anything is written. Other programs may work on the same files at any time, and the process
may end at any moment: the requested path then holds what it held before or the complete
result. A program that runs under the same account to do harm is not kept out, since it could
change the files just as well after the command. ``docs/workspace-compatibility.md`` has the
whole list.

- ``manifest``: what an archive says about itself.
- ``zip_directory`` and ``archive``: opening an archive and checking everything in it.
- ``create``: writing one.
- ``restore``: putting a workspace back.
"""

from bundlewalker.backups.archive import verify_backup_archive
from bundlewalker.backups.create import create_quiescent_backup, create_workspace_backup
from bundlewalker.backups.manifest import (
    ARCHIVE_FORMAT,
    ARCHIVE_SCHEMA_VERSION,
    MANIFEST_NAME,
    MAX_BACKUP_ENTRIES,
    MAX_MANIFEST_BYTES,
    PAYLOAD_PREFIX,
    BackupFileRecord,
    BackupManifest,
    VerifiedBackup,
)
from bundlewalker.backups.restore import RestoredWorkspace, restore_workspace_backup

__all__ = [
    "ARCHIVE_FORMAT",
    "ARCHIVE_SCHEMA_VERSION",
    "MANIFEST_NAME",
    "MAX_BACKUP_ENTRIES",
    "MAX_MANIFEST_BYTES",
    "PAYLOAD_PREFIX",
    "BackupFileRecord",
    "BackupManifest",
    "RestoredWorkspace",
    "VerifiedBackup",
    "create_quiescent_backup",
    "create_workspace_backup",
    "restore_workspace_backup",
    "verify_backup_archive",
]
