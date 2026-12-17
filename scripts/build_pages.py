# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Render the static site from GitHub's latest release JSON on stdin."""

import json
import re
import shutil
import sys
from pathlib import Path


def main() -> None:
    destination = Path(sys.argv[1])
    release = json.load(sys.stdin)
    tag = release["tag_name"]
    if (
        release["draft"]
        or release["prerelease"]
        or not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", tag)
    ):
        raise SystemExit("Pages requires a published vX.Y.Z release.")

    version = tag[1:]
    expected = {f"bundlewalker-{version}-py3-none-any.whl", f"bundlewalker-{version}.tar.gz"}
    uploaded = {asset["name"] for asset in release["assets"] if asset["state"] == "uploaded"}
    if not expected <= uploaded:
        raise SystemExit(f"Missing release files for {tag}: {sorted(expected - uploaded)}")

    source = Path("pages")
    # The upload action follows symlinks, which could include files outside pages/.
    if source.is_symlink() or any(path.is_symlink() for path in source.rglob("*")):
        raise SystemExit("The Pages source must not contain symlinks.")
    template = (source / "index.html").read_text(encoding="utf-8")
    if "{{VERSION}}" not in template:
        raise SystemExit("Missing {{VERSION}} in pages/index.html.")
    shutil.copytree(source, destination)
    (destination / "index.html").write_text(
        template.replace("{{VERSION}}", version), encoding="utf-8"
    )
    print(tag)


if __name__ == "__main__":
    main()
