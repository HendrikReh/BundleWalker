# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Offline comparison with reviewed upstream OKF objects in a disposable directory."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory

from bundlewalker.application.explorer import explore
from bundlewalker.domain import ConceptType, ReviewKind
from bundlewalker.okf.lint import has_errors, lint_bundle
from bundlewalker.okf.repository import OkfRepository
from bundlewalker.transactions import PreparedTransaction, apply_pending_review, prepare_transaction
from bundlewalker.workflows.ask import (
    AnsweredQuestion,
    AnsweredSynthesisRefresh,
    prepare_synthesis,
    prepare_synthesis_refresh,
)

PIN = "dfef2d1572aba0f9a1b7d305f6cf02836b62cce1"
VALIDATOR = "skills/okf-generate/scripts/validate.py"
SAMPLE = "bundles/acme_retail"
OBJECTS = {
    "SPEC.md": "0dc3f7aa0fc710e588ba918eb115935d41eb2943",
    VALIDATOR: "22be8fd1626a73475a87cacda7e3fa280deaa2fe",
    SAMPLE: "e1914864fdc3e880fd4ec60f40ed63e25a4c60b3",
}


def check_sample(root: Path) -> None:
    repo = OkfRepository(root)
    bundle = repo.scan_readable()
    if (
        len(repo.scan()) != 9
        or bundle.skipped
        or "policies/margin-standard" not in bundle.documents
    ):
        raise ValueError("incomplete Acme bundle")
    view = explore(root)
    pages = {page.id: page for page in view.pages}
    if (
        view.version != "0.3"
        or pages.keys() != bundle.documents.keys()
        or not any(
            link.field == "superseded_by" and link.target == "metrics/gross-margin"
            for link in pages["metrics/gross-margin-legacy"].links
        )
        or not any(
            link.field == "citation" and link.label == "margin-standard"
            for link in pages["metrics/gross-margin"].links
        )
    ):
        raise ValueError("incomplete explorer view")
    findings = lint_bundle(root, profile="okf")
    if has_errors(findings):
        raise ValueError(findings)


def compare(script: Path, root: Path, *, broken: bool = False) -> None:
    result = subprocess.run(
        [
            sys.executable,
            "-I",
            str(script),
            str(root),
            "--strict",
            "--json",
            "--now",
            "2026-12-16T12:00:00Z",
        ],
        cwd=script.parent,
        env={},
        capture_output=True,
        timeout=30,
    )
    if not result.stdout:
        raise ValueError(result.stderr[:600])
    report = json.loads(result.stdout)
    print(
        root.name,
        report["errors"],
        "errors",
        report["warnings"],
        "warnings",
        report["info"],
        "info",
    )
    if broken:
        if result.returncode != 1 or not any("missing.md" in str(f) for f in report["findings"]):
            raise ValueError(report["findings"])
    elif result.returncode or report["errors"] or report["warnings"]:
        raise ValueError(report["findings"])


def check_signals(acme: Path) -> None:
    from bundlewalker.okf.bundle import read_bundle_info
    from bundlewalker.okf.computations import computation_state
    from bundlewalker.okf.current import current_target
    from bundlewalker.okf.fields import normalize_fields
    from bundlewalker.okf.references import Inventory
    from bundlewalker.okf.signals import evaluate
    from tests.test_changes import NOW

    docs = OkfRepository(acme).scan()
    inventory = Inventory.scan(acme, (d + ".md" for d in docs))
    info = read_bundle_info(acme)
    key = current_target(
        "metrics/gross-margin-legacy", documents=docs, bundle=info, inventory=inventory
    )
    if key != "metrics/gross-margin":
        raise ValueError("unresolved successor")
    if (
        evaluate(normalize_fields(docs[key].metadata.model_extra or {}), now=NOW).trust
        != "human-reviewed"
    ):
        raise ValueError("missing current verification")
    for document in docs.values():
        if document.metadata.type == "Attested Computation" and (
            computation_state(document, bundle=info, inventory=inventory).state != "not-evaluated"
        ):
            raise ValueError("computation state")


def check_attribution(acme: Path) -> None:
    from bundlewalker.okf.attribution import read_attribution
    from bundlewalker.okf.bundle import read_bundle_info
    from bundlewalker.okf.graph import edges_for
    from bundlewalker.okf.references import Inventory

    docs = OkfRepository(acme).scan()
    info = read_bundle_info(acme)
    inventory = Inventory.scan(acme, (d + ".md" for d in docs))
    targets = {
        edge.target
        for doc in docs.values()
        for edge in edges_for(doc, bundle=info, inventory=inventory)
        if edge.field != "body"
    }
    if (
        not {"policies/revenue-recognition", "policies/margin-standard", "skills/run-on-bq"}
        <= targets
    ):
        raise ValueError("missing Acme relationships")
    if any(
        f.code == "ORPHAN001" and f.path in {target + ".md" for target in targets}
        for f in lint_bundle(acme, profile="okf")
    ):
        raise ValueError("false orphan")
    doc = docs["metrics/gross-margin"]
    expected = ["/policies/revenue-recognition.md", "/policies/margin-standard.md"]
    actual = read_attribution(doc)
    if [b.resource for b in actual.bindings][:2] != expected or actual.issues:
        raise ValueError("incorrect Acme attribution")
    body = (
        doc.body.replace("[^revenue-policy]", "[^swap]")
        .replace("[^margin-standard]", "[^revenue-policy]")
        .replace("[^swap]", "[^margin-standard]")
    )
    swapped = read_attribution(doc.model_copy(update={"body": body}))
    if [b.resource for b in swapped.bindings][:2] == expected or set(actual.labels) != set(
        swapped.labels
    ):
        raise ValueError("attribution swap went undetected")


def controls(acme: Path, tmp: Path, script: Path, milestone: int) -> None:
    compare(script, acme)
    for problem in ("path", "nested", "duplicate"):
        if problem == "duplicate" and milestone < 2:
            continue
        tree = copytree(acme, tmp / problem)
        page = tree / "metrics/gross-margin.md"
        if problem == "path":
            page.write_text(page.read_text().replace("/policies/margin-standard.md", "/missing.md"))
            compare(script, tree, broken=True)
        else:
            if problem == "nested":
                (tree / "metrics/index.md").write_text("---\ntype: Index\n---\n")
            else:
                page.write_text(
                    page.read_text().replace("type: Metric", "type: Metric\ntype: Metric")
                )
            if not has_errors(lint_bundle(tree, profile="okf")):
                raise ValueError(problem)


def exercise(tmp: Path, script: Path, milestone: int) -> None:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from tests.test_changes import (
        NOW,
        _draft,  # pyright: ignore[reportPrivateUsage]
        _ingest_context,  # pyright: ignore[reportPrivateUsage]
        _valid_ingest,  # pyright: ignore[reportPrivateUsage]
    )
    from tests.workflows.test_ask import (
        _answer,  # pyright: ignore[reportPrivateUsage]
        _refreshed_answer,  # pyright: ignore[reportPrivateUsage]
    )

    acme = tmp / SAMPLE
    check_sample(acme)
    if milestone >= 3:
        check_signals(acme)
    if milestone >= 4:
        check_attribution(acme)
    controls(acme, tmp, script, milestone)
    for sample in (False, True):
        folder = tmp / str(sample)
        folder.mkdir()
        ws, source, ctx = _ingest_context(folder)
        root = ws.wiki_dir
        preserved: dict[Path, bytes] = {}
        if sample:
            copytree(acme, root, dirs_exist_ok=True)
            preserved = {
                p.relative_to(acme): p.read_bytes()
                for p in acme.rglob("*")
                if p.is_file() and p.name != "log.md"
            }
            if sum(p.name == "index.md" for p in preserved) != 7:
                raise ValueError("Acme indexes")
        else:
            compare(script, root)
        tx = prepare_transaction(
            ws,
            _valid_ingest(source, _draft(), _draft(type=ConceptType.ENTITY, path="entities/test")),
            ctx,
            source,
            NOW,
            kind=ReviewKind.INGESTION,
        )
        apply_pending_review(ws, tx.transaction_id)
        if sample:
            for path, content in preserved.items():
                if (root / path).read_bytes() != content:
                    raise ValueError(path)
            continue
        compare(script, root)
        ids = frozenset({"topics/agents"})
        tx = prepare_synthesis(ws, AnsweredQuestion(_answer(), ids), occurred_at=NOW)
        apply_pending_review(ws, tx.transaction_id)
        compare(script, root)
        saved = OkfRepository(root).get("syntheses/resume-of-agent-design")
        note = ""
        if milestone >= 2:
            note = "verified: {by: 'human:editor', at: 2026-07-14T08:30:00Z, x-ticket: keep}\n"
            note += "stale_after: 2027-01-01\n"
            saved.path.write_text(saved.path.read_text().replace("---\n", "---\n" + note, 1))
            saved = OkfRepository(root).get(saved.concept_id)
        revised = prepare_synthesis_refresh(
            ws, AnsweredSynthesisRefresh(_refreshed_answer(), ids, saved), occurred_at=NOW
        )
        if not isinstance(revised, PreparedTransaction):
            raise ValueError("missing refresh")
        apply_pending_review(ws, revised.transaction_id)
        if milestone >= 2 and note not in saved.path.read_text():
            raise ValueError("lost verification metadata")
        compare(script, root)


def check_interop(upstream: Path, *, milestone: int) -> int:
    def git(*args: str) -> bytes:
        return subprocess.check_output(["git", "--no-replace-objects", "-C", str(upstream), *args])

    for name, pin in {
        "HEAD": PIN,
        **{"HEAD:" + path: value for path, value in OBJECTS.items()},
    }.items():
        if git("rev-parse", name).decode().strip() != pin:
            raise ValueError(f"incorrect upstream pin for {name}")
    with TemporaryDirectory() as work:
        tmp = Path(work)
        for name in [
            VALIDATOR,
            *git("ls-tree", "-r", "--name-only", PIN, SAMPLE).decode().splitlines(),
        ]:
            target = tmp / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(git("show", f"{PIN}:{name}"))
        exercise(tmp, tmp / VALIDATOR, milestone)
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream", type=Path, required=True)
    parser.add_argument("--milestone", type=int, choices=range(1, 5), required=True)
    args = parser.parse_args()
    raise SystemExit(check_interop(args.upstream, milestone=args.milestone))
