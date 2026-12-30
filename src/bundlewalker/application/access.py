# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

"""Launch-time grants. Only the owner process supplies these values."""

import re
from dataclasses import dataclass
from typing import Literal

from bundlewalker.application.errors import ApplicationError, ApplicationErrorCode

type Role = Literal["legacy", "reader", "prepare", "full"]
_MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,254}")


@dataclass(frozen=True, slots=True)
class ProviderGrants:
    configured: str | None = None
    models: frozenset[str] = frozenset()
    source: bool = False
    semantic: bool = False

    def __post_init__(self) -> None:
        if any(not _MODEL.fullmatch(name) for name in self.models) or (
            self.configured is not None and not _MODEL.fullmatch(self.configured)
        ):
            raise ValueError("Provide a valid model identifier.")
        if (self.source or self.semantic) and not self.enabled:
            raise ValueError("Source or semantic access requires an approved model.")

    @property
    def enabled(self) -> bool:
        return bool(self.models or self.configured)

    def select(self, requested: str | None, *, source: bool, semantic: bool) -> str:
        # Never pass None to the workflow: it would inherit an unapproved environment value.
        selected = self.configured if requested is None else requested
        if (
            not selected
            or (requested is not None and requested not in self.models)
            or (source and not self.source)
            or (semantic and not self.semantic)
        ):
            raise ApplicationError(
                ApplicationErrorCode.CONFIGURATION_ERROR,
                "This model or disclosure is not approved for this session.",
            )
        return selected


@dataclass(frozen=True, slots=True)
class Access:
    role: Role
    grants: ProviderGrants = ProviderGrants()

    @property
    def pending(self) -> bool:
        return self.role in {"legacy", "full"}

    def permits(self, name: str) -> bool:
        if self.role == "legacy":
            return name != "request_review_decision"
        if self.role == "reader":
            return name in {"search_concepts", "read_concept", "concept_evidence"}
        if name in {"workspace_status", "get_pending_review", "request_review_decision"}:
            return self.pending
        if name in {"ask", "prepare_synthesis", "prepare_refresh"}:
            return self.grants.enabled
        if name == "prepare_ingestion":
            return self.grants.source and self.grants.enabled
        return name in {"search_concepts", "concept_evidence", "lint"}
