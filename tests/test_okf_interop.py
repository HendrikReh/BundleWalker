# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import subprocess
from pathlib import Path

import pytest

from scripts.check_okf_interop import check_interop, check_sample


def test_wrong_pin_stops_before_execution(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    file = tmp_path / "skills/okf-generate/scripts/validate.py"
    file.parent.mkdir(parents=True)
    flag = tmp_path / "executed"
    file.write_text(f"open({str(flag)!r},'w').close()")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=test",
            "-c",
            "user.email=test@example.org",
            "commit",
            "-qm",
            "test",
        ],
        cwd=tmp_path,
        check=True,
    )
    with pytest.raises(ValueError, match="pin"):
        check_interop(tmp_path, milestone=1)
    assert not flag.exists()


def test_missing_acme_target_is_detected(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="Acme"):
        check_sample(tmp_path)
