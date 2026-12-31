# Copyright (C) 2026 Hendrik Reh
# SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

from __future__ import annotations

from pathlib import Path

import pytest

from bundlewalker.errors import UsageError
from bundlewalker.okf.repository import OkfRepository
from bundlewalker.retrieval import LexicalRetriever
from tests.concepts import write_concept


@pytest.fixture
def repository(tmp_path: Path) -> OkfRepository:
    root = tmp_path / "wiki"
    write_concept(
        root,
        "topics/typed-agents",
        title="Typed Agents",
        description="Patterns for checked agent workflows.",
        tags=("agents", "typing"),
    )
    write_concept(
        root,
        "topics/python",
        title="Python",
        description="A programming language.",
        tags=("language",),
        body="# Python\n\nTyped agents share a stable signal.\n",
    )
    write_concept(
        root,
        "topics/nested/tools",
        concept_type="Entity",
        title="Tools",
        description="Useful utilities.",
        body="# Tools\n\nA stable signal supports discovery.\n",
    )
    return OkfRepository(root)


def test_single_word_miss_checks_each_field_only_once() -> None:
    from bundlewalker import retrieval

    checks: list[str] = []

    class Text(str):
        def __contains__(self, value: str, /) -> bool:
            checks.append(value)
            return super().__contains__(value)

    fields = vars(retrieval)["_Fields"]("key", "Topic", "digest", "key.md", (Text(" other "),) * 4)
    rank = vars(retrieval)["_ranked"]
    assert list(rank([fields], "missing", None)) == []
    assert checks == ["missing"] * 4


def test_single_word_preserves_substrings_and_prefers_a_whole_word(tmp_path: Path) -> None:
    root = tmp_path / "wiki"
    write_concept(root, "topics/a", title="Agents", description="Plural")
    write_concept(root, "topics/b", title="Agent", description="Singular")

    results = LexicalRetriever(OkfRepository(root)).search(" AGENT ", concept_type=None, limit=10)

    assert [item.concept_id for item in results] == ["topics/b", "topics/a"]


def test_title_match_outranks_body_match(repository: OkfRepository) -> None:
    retriever = LexicalRetriever(repository)

    results = retriever.search("typed agents", concept_type=None, limit=10)

    assert [item.concept_id for item in results[:2]] == [
        "topics/typed-agents",
        "topics/python",
    ]


def test_equal_scores_use_concept_id_order(repository: OkfRepository) -> None:
    retriever = LexicalRetriever(repository)

    results = retriever.search("stable signal", concept_type=None, limit=10)

    assert [item.concept_id for item in results] == [
        "topics/nested/tools",
        "topics/python",
    ]


def test_search_normalizes_unicode_case_and_whitespace(tmp_path: Path) -> None:
    root = tmp_path / "wiki"
    write_concept(
        root,
        "topics/strasse",
        title="Straße Agents",
        description="Unicode case folding.",
    )
    retriever = LexicalRetriever(OkfRepository(root))

    results = retriever.search("  STRASSE\nAGENTS  ", concept_type=None, limit=10)

    assert [item.concept_id for item in results] == ["topics/strasse"]


def test_exact_phrase_outranks_separated_title_tokens(tmp_path: Path) -> None:
    root = tmp_path / "wiki"
    write_concept(
        root,
        "topics/exact",
        title="Typed Agents",
        description="Exact phrase.",
    )
    write_concept(
        root,
        "topics/tokens",
        title="Typed Reliable Agents",
        description="Separated tokens.",
    )
    retriever = LexicalRetriever(OkfRepository(root))

    results = retriever.search("typed agents", concept_type=None, limit=10)

    assert [item.concept_id for item in results] == [
        "topics/exact",
        "topics/tokens",
    ]


def test_search_filters_type_and_applies_limit(repository: OkfRepository) -> None:
    retriever = LexicalRetriever(repository)

    results = retriever.search("stable signal", concept_type="Topic", limit=1)

    assert [item.concept_id for item in results] == ["topics/python"]


@pytest.mark.parametrize("limit", [0, 11])
def test_search_rejects_limits_outside_supported_range(
    repository: OkfRepository,
    limit: int,
) -> None:
    retriever = LexicalRetriever(repository)

    with pytest.raises(UsageError, match="search limit must be between 1 and 10"):
        retriever.search("agents", concept_type=None, limit=limit)


def test_blank_query_returns_no_results(repository: OkfRepository) -> None:
    retriever = LexicalRetriever(repository)

    assert retriever.search(" \n ", concept_type=None, limit=10) == []


def test_policy_runs_once_in_rank_order_until_enough_hits(repository: OkfRepository) -> None:
    from bundlewalker.retrieval import search_documents

    examined: list[str] = []

    def accept(key: str) -> bool:
        examined.append(key)
        return key != "topics/typed-agents"

    docs = repository.scan().values()
    result = search_documents(docs, "typed agents", None, 1, eligible=accept)
    assert [doc.concept_id for doc in result] == ["topics/python"]
    assert examined == ["topics/typed-agents", "topics/python"]


def test_cache_off_warm_evicted_or_unavailable_return_same_rankings(
    repository: OkfRepository, monkeypatch: pytest.MonkeyPatch
) -> None:
    from bundlewalker.okf import cache
    from bundlewalker.retrieval import search_readable

    def results():
        return [
            search_readable(repository, q, kind, 2)
            for q, kind in [
                ("typed AGENTS", None),
                ("stable signal", None),
                ("tools", "Entity"),
                ("agents", "Topic"),
                ("straße", None),
                ("agent", None),
            ]
        ]

    monkeypatch.setattr(cache, "_shared", cache.BoundedCache[tuple[object, object], object](0))
    direct = results()
    assert cache.derived_bytes() == 0
    for budget in (512, 1 << 20):
        monkeypatch.setattr(
            cache, "_shared", cache.BoundedCache[tuple[object, object], object](budget)
        )
        assert results() == results() == direct
        assert cache.derived_bytes() <= budget
    assert cache.derived_bytes() > 0
    cache.clear_derived()
    assert cache.derived_bytes() == 0

    def unavailable(key: Path) -> str:
        raise MemoryError

    monkeypatch.setattr("bundlewalker.retrieval._INDEXES.get", unavailable)
    assert search_readable(repository, "typed AGENTS", None, 2) == direct[0]
