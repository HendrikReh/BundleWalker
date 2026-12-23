# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""What the cockpit tells about the running program."""

import platform
import re
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from bundlewalker import __version__
from bundlewalker.application import about
from bundlewalker.build import Commit
from bundlewalker.interfaces.web.app import create_web_app
from bundlewalker.interfaces.web.security import BrowserSessionStore
from tests.interfaces.web.conftest import BOOTSTRAP_SECRET, EXPECTED_HOST, AuthenticatedWebClient

ABOUT = "/api/v1/about"
COMMIT = "0123456789abcdef0123456789abcdef01234567"


def test_about_names_the_program_and_its_surroundings(
    authenticated_client: AuthenticatedWebClient,
) -> None:
    response = authenticated_client.get(ABOUT)

    assert response.status_code == 200
    facts = response.json()
    assert set(facts) == {
        "version",
        "commit",
        "modified",
        "python_version",
        "platform",
        "okf_version",
        "workspace_format",
    }
    assert facts["version"] == __version__
    assert facts["commit"] is None or re.fullmatch(r"[0-9a-f]{40}", facts["commit"])
    assert facts["python_version"] == platform.python_version()
    assert facts["okf_version"] == "0.3"
    assert facts["workspace_format"] == 1


def test_about_is_the_same_in_the_manager_and_in_a_cockpit_that_it_opened(tmp_path: Path) -> None:
    sessions = BrowserSessionStore(BOOTSTRAP_SECRET)
    app = create_web_app(None, expected_host=EXPECTED_HOST, sessions=sessions)
    with TestClient(app, base_url=f"http://{EXPECTED_HOST}") as raw:
        client = AuthenticatedWebClient(raw, sessions, BOOTSTRAP_SECRET)
        manager = client.get(ABOUT)
        assert manager.status_code == 200
        created = client.post_json(
            "/api/v1/bookmarks/create",
            {
                "parent": str(tmp_path),
                "name": "Notes",
                "conventions_style": "default",
                "favorite": False,
            },
        )
        opened = client.post_json("/api/v1/bookmarks/open", created.json())

        cockpit = client.get(f"/w/{opened.json()['key']}{ABOUT}")

    assert cockpit.status_code == 200
    assert cockpit.json() == manager.json()


def test_about_needs_a_browser_session() -> None:
    app = create_web_app(
        None, expected_host=EXPECTED_HOST, sessions=BrowserSessionStore(BOOTSTRAP_SECRET)
    )
    with TestClient(app, base_url=f"http://{EXPECTED_HOST}") as client:
        assert client.get(ABOUT).status_code == 403


def test_the_dialog_names_the_copyright_and_license_of_the_license_file() -> None:
    project = Path(__file__).parents[3]
    title, _, copyright_line = (project / "LICENSE").read_text(encoding="utf-8").splitlines()[:3]
    dialog = (project / "frontend/src/features/about/About.tsx").read_text(encoding="utf-8")

    assert copyright_line.startswith("Copyright ©")
    assert f"<p>{copyright_line}</p>" in dialog
    assert title in dialog


def test_unknown_version_and_commit_are_told_as_such() -> None:
    facts = about.describe(version="", commit=None)

    assert facts.version is None
    assert facts.commit is None
    assert facts.modified is False


def test_a_changed_checkout_is_told() -> None:
    facts = about.describe(version="1.2.3", commit=Commit(COMMIT, True))

    assert (facts.version, facts.commit, facts.modified) == ("1.2.3", COMMIT, True)


@pytest.mark.parametrize(
    ("system", "release", "expected"),
    [
        ("Darwin", {}, "macOS 27.3 (arm64)"),
        ("Linux", {"PRETTY_NAME": "Ubuntu 24.04.3 LTS"}, "Ubuntu 24.04.3 LTS (arm64)"),
        ("Linux", None, "Linux (arm64)"),
    ],
)
def test_the_platform_is_named_without_the_computer(
    monkeypatch: pytest.MonkeyPatch,
    system: str,
    release: dict[str, str] | None,
    expected: str,
) -> None:
    def os_release() -> dict[str, str]:
        if release is None:
            raise OSError
        return release

    monkeypatch.setattr(platform, "system", lambda: system)
    monkeypatch.setattr(platform, "machine", lambda: "arm64")
    monkeypatch.setattr(platform, "mac_ver", lambda: ("27.3", ("", "", ""), "arm64"))
    monkeypatch.setattr(platform, "freedesktop_os_release", os_release)

    assert about.describe(version="1", commit=None).platform == expected
