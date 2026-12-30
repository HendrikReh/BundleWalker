# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Human changes are narrow operations, never arbitrary frontmatter replacements."""

import re
from dataclasses import KW_ONLY, dataclass
from datetime import datetime
from typing import Literal

import yaml

from bundlewalker.domain import OkfDocument
from bundlewalker.errors import ChangeSetError
from bundlewalker.okf.attribution import read_attribution
from bundlewalker.okf.citations import read_citations
from bundlewalker.okf.editing import authenticated_text, mapping, page_parts, patch_frontmatter
from bundlewalker.okf.fields import items, normalize_fields, parse_okf_instant
from bundlewalker.okf.frontmatter import parse_frontmatter
from bundlewalker.okf.provenance import format_timestamp, generated_record
from bundlewalker.okf.signals import CONTENT_DIGEST, EVIDENCE_DIGEST, content_digest


@dataclass(frozen=True)
class Revision:
    key: str
    action: Literal["edit", "verify", "lifecycle", "version"]
    _: KW_ONLY  # All the others are text, which a caller could mix up.
    actor: str = ""
    status: str = ""
    deadline: str | None = None
    successor: str = ""
    evidence_digest: str | None = None


def _check_evidence(doc: OkfDocument, body: str) -> None:
    old = read_citations(doc.body)
    new = read_citations(body)
    prior = read_attribution(doc)
    updated = read_attribution(doc.model_copy(update={"body": body}))
    if (
        new.references != old.references
        or old.claim_markers() != new.claim_markers()
        or updated != prior
    ):
        raise ChangeSetError("A manual revision must preserve citation bindings.")


def _updated(
    doc: OkfDocument,
    revision: Revision,
    values: dict[str, object],
    title: str,
    body: str,
    now: datetime,
) -> None:
    if revision.action in {"version", "lifecycle"}:
        if revision.status not in {"stable", "draft", "deprecated"}:
            raise ChangeSetError("invalid lifecycle status")
        values["status"] = revision.status
        if revision.successor:
            values["superseded_by"] = "/" + revision.successor + ".md"
        else:
            values.pop("superseded_by", None)
        if revision.deadline is not None:
            if not revision.deadline:
                values.pop("stale_after", None)
            elif parse_okf_instant(revision.deadline):
                values["stale_after"] = revision.deadline
            else:
                raise ChangeSetError("invalid deadline")
        return

    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._@+-]{0,127}", revision.actor):
        raise ChangeSetError("Use a nonempty personal identifier.")
    actor = "human:" + revision.actor
    fields = normalize_fields(values)
    if revision.action == "verify":
        if fields.generated:
            generation = parse_okf_instant(fields.generated.get("at"))
            if generation is None or generation > now:
                raise ChangeSetError("Cannot verify a future or unknown revision.")
        event = generated_record(by=actor, at=now)
        event[CONTENT_DIGEST] = content_digest(doc.concept_id, values, body)
        if revision.evidence_digest is not None:
            event[EVIDENCE_DIGEST] = revision.evidence_digest
        values["verified"] = [*items(values.get("verified")), event]
        return
    if not title.strip() or not body.strip() or "\n" in title or "\r" in title:
        raise ChangeSetError("A title and Markdown body are required.")
    if any((at := parse_okf_instant(e.get("at"))) and at >= now for e in fields.verified):
        raise ChangeSetError("Check the clock before revising a verified page.")
    _check_evidence(doc, body)
    values["title"] = title
    values["generated"] = {**mapping(values.get("generated")), **generated_record(by=actor, at=now)}
    values["timestamp"] = format_timestamp(now)


def revise(doc: OkfDocument, revision: Revision, title: str, body: str, now: datetime) -> str:
    source = authenticated_text(doc)
    page = page_parts(source)
    try:
        existing = parse_frontmatter(page.frontmatter)
        values = dict(existing.mapping)
        content = doc.body
        if revision.action == "edit":
            content = body.replace("\r\n", "\n").replace("\n", page.newline)
            if content == doc.body and title == doc.metadata.title:
                raise ChangeSetError("The page is already current.")
        _updated(doc, revision, values, title, content, now)
        rendered = page.opening + patch_frontmatter(existing, values) + page.closing + content
        if rendered == source:
            raise ChangeSetError("This change has no effect.")
        return rendered
    except (ValueError, TypeError, yaml.YAMLError, RecursionError, OverflowError) as error:
        raise ChangeSetError("Cannot safely revise this page.") from error
