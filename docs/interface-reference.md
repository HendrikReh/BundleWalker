# Interface reference

Generated from this checkout by `python -m scripts.check_reference --write`.
For released behavior consult the matching tag and [user guide](user-guide.md).

## Installed commands

Every command also accepts `--help`.

| Command | Arguments and options |
| --- | --- |
| `bundlewalker` | `--version`, `--debug` |
| `bundlewalker ask` | `QUESTION`, `--model`, `--save`, `--current-only`, `--show-evidence`, `--refresh` |
| `bundlewalker audit` | — |
| `bundlewalker audit clear` | — |
| `bundlewalker audit show` | — |
| `bundlewalker doctor` | `PATH`, `--report` |
| `bundlewalker ingest` | `FILE`, `--model` |
| `bundlewalker init` | `PATH`, `--conventions-style` |
| `bundlewalker lint` | `--semantic`, `--okf`, `--model` |
| `bundlewalker review` | — |
| `bundlewalker review apply` | `REVIEW_ID` |
| `bundlewalker review discard` | `REVIEW_ID` |
| `bundlewalker review show` | — |
| `bundlewalker workspace` | — |
| `bundlewalker workspace add` | `PATH`, `--name`, `--favorite` |
| `bundlewalker workspace backup` | `OUTPUT`, `--workspace` |
| `bundlewalker workspace list` | — |
| `bundlewalker workspace open` | `NAME`, `--no-browser` |
| `bundlewalker workspace remove` | `NAME` |
| `bundlewalker workspace repair` | `PATH` |
| `bundlewalker workspace restore` | `ARCHIVE`, `TARGET` |
| `bundlewalker workspace status` | `PATH` |
| `bundlewalker workspace upgrade` | `PATH`, `--backup-dir` |
| `bundlewalker-mcp` | `--allow-configured-model`, `--allow-model`, `--allow-semantic`, `--allow-source`, `--full-access`, `--prepare`, `--read-only`, `--trusted`, `--version`, `--workspace` |
| `bundlewalker-web` | `--no-browser`, `--version`, `--workspace` |

## MCP discovery

These rows use the live tool schemas. A question mark marks an optional field.
The granted examples allow one named test model, source transmission and semantic lint.
No example calls a model. A workspace policy can further restrict discovery.

Release A retains legacy discovery for an unconfigured workspace. Release B is pending.
Its intended default is exercised here through the explicit offline reader.

| Launch | Tool | Inputs | Read only | Destructive | Idempotent | Open world |
| --- | --- | --- | --- | --- | --- | --- |
| Default | `apply_review` | `review_id` | No | Yes | No | No |
| Default | `ask` | `current_only?`, `question`, `model?` | Yes | No | No | Yes |
| Default | `concept_evidence` | `concept_ids` | Yes | No | Yes | No |
| Default | `discard_review` | `review_id` | No | Yes | No | No |
| Default | `get_pending_review` | — | Yes | No | Yes | No |
| Default | `lint` | `semantic?`, `model?` | Yes | No | No | Yes |
| Default | `prepare_ingestion` | `source_name`, `content`, `model?` | No | No | No | Yes |
| Default | `prepare_refresh` | `current_only?`, `instruction`, `concept_id`, `model?` | No | No | No | Yes |
| Default | `prepare_synthesis` | `current_only?`, `question`, `model?` | No | No | No | Yes |
| Default | `search_concepts` | `current_only?`, `query`, `concept_type?`, `limit?` | Yes | No | Yes | No |
| Default | `workspace_status` | — | Yes | No | Yes | No |
| `--read-only` | `concept_evidence` | `concept_ids` | Yes | No | Yes | No |
| `--read-only` | `read_concept` | `concept_id` | Yes | No | Yes | No |
| `--read-only` | `search_concepts` | `current_only?`, `query`, `concept_type?`, `limit?`, `verified_only?` | Yes | No | Yes | No |
| `--trusted` | `concept_evidence` | `concept_ids` | Yes | No | Yes | No |
| `--trusted` | `read_concept` | `concept_id` | Yes | No | Yes | No |
| `--trusted` | `search_concepts` | `current_only?`, `query`, `concept_type?`, `limit?`, `verified_only?` | Yes | No | Yes | No |
| `--prepare` | `concept_evidence` | `concept_ids` | Yes | No | Yes | No |
| `--prepare` | `lint` | — | Yes | No | Yes | No |
| `--prepare` | `search_concepts` | `current_only?`, `query`, `concept_type?`, `limit?` | Yes | No | Yes | No |
| `--prepare` + grants | `ask` | `current_only?`, `question`, `model` | Yes | No | No | Yes |
| `--prepare` + grants | `concept_evidence` | `concept_ids` | Yes | No | Yes | No |
| `--prepare` + grants | `lint` | `semantic?`, `model?` | Yes | No | No | Yes |
| `--prepare` + grants | `prepare_ingestion` | `source_name`, `content`, `model` | No | No | No | Yes |
| `--prepare` + grants | `prepare_refresh` | `current_only?`, `instruction`, `concept_id`, `model` | No | No | No | Yes |
| `--prepare` + grants | `prepare_synthesis` | `current_only?`, `question`, `model` | No | No | No | Yes |
| `--prepare` + grants | `search_concepts` | `current_only?`, `query`, `concept_type?`, `limit?` | Yes | No | Yes | No |
| `--full-access` | `concept_evidence` | `concept_ids` | Yes | No | Yes | No |
| `--full-access` | `get_pending_review` | — | Yes | No | Yes | No |
| `--full-access` | `lint` | — | Yes | No | Yes | No |
| `--full-access` | `request_review_decision` | `review_id`, `action` | Yes | No | Yes | No |
| `--full-access` | `search_concepts` | `current_only?`, `query`, `concept_type?`, `limit?` | Yes | No | Yes | No |
| `--full-access` | `workspace_status` | — | Yes | No | Yes | No |
| `--full-access` + grants | `ask` | `current_only?`, `question`, `model` | Yes | No | No | Yes |
| `--full-access` + grants | `concept_evidence` | `concept_ids` | Yes | No | Yes | No |
| `--full-access` + grants | `get_pending_review` | — | Yes | No | Yes | No |
| `--full-access` + grants | `lint` | `semantic?`, `model?` | Yes | No | No | Yes |
| `--full-access` + grants | `prepare_ingestion` | `source_name`, `content`, `model` | No | No | No | Yes |
| `--full-access` + grants | `prepare_refresh` | `current_only?`, `instruction`, `concept_id`, `model` | No | No | No | Yes |
| `--full-access` + grants | `prepare_synthesis` | `current_only?`, `question`, `model` | No | No | No | Yes |
| `--full-access` + grants | `request_review_decision` | `review_id`, `action` | Yes | No | Yes | No |
| `--full-access` + grants | `search_concepts` | `current_only?`, `query`, `concept_type?`, `limit?` | Yes | No | Yes | No |
| `--full-access` + grants | `workspace_status` | — | Yes | No | Yes | No |

Discovery schema SHA-256 `e610ff7cb82d481e4ba03a67ab58a8205e99672d4d8eb4c94b2e0ca34e6b59c6`

## Local web API

Use the authenticated loopback cockpit. POST requires a session CSRF token.
The managed ZIP endpoint returns binary content.

| Method | Route |
| --- | --- |
| GET | `/api/v1/about` |
| POST | `/api/v1/ask` |
| GET | `/api/v1/bookmarks` |
| POST | `/api/v1/bookmarks` |
| POST | `/api/v1/bookmarks/copy` |
| POST | `/api/v1/bookmarks/copy-preview` |
| POST | `/api/v1/bookmarks/create` |
| POST | `/api/v1/bookmarks/edit` |
| POST | `/api/v1/bookmarks/explore` |
| POST | `/api/v1/bookmarks/open` |
| POST | `/api/v1/bookmarks/pick-directory` |
| POST | `/api/v1/bookmarks/remove` |
| POST | `/api/v1/bookmarks/search` |
| POST | `/api/v1/capture` |
| GET | `/api/v1/concepts` |
| GET | `/api/v1/concepts/search` |
| GET | `/api/v1/concepts/{concept_id:path}` |
| POST | `/api/v1/evidence` |
| GET | `/api/v1/explorer` |
| POST | `/api/v1/explorer/compare` |
| POST | `/api/v1/explorer/edits` |
| POST | `/api/v1/explorer/export` |
| POST | `/api/v1/explorer/passage` |
| POST | `/api/v1/export` |
| GET | `/api/v1/health` |
| POST | `/api/v1/ingestions` |
| GET | `/api/v1/library` |
| POST | `/api/v1/lint` |
| POST | `/api/v1/neighborhood` |
| POST | `/api/v1/refreshes` |
| GET | `/api/v1/relationships/{concept_id:path}` |
| GET | `/api/v1/review` |
| POST | `/api/v1/reviews/{review_id}/apply` |
| POST | `/api/v1/reviews/{review_id}/discard` |
| POST | `/api/v1/syntheses` |
| GET | `/api/v1/workspace` |

### JSON fields

A question mark marks an optional field.

| Contract | Fields |
| --- | --- |
| `WebAboutResponse` | `version`, `commit`, `modified`, `python_version`, `platform`, `okf_version`, `workspace_format` |
| `WebAddBookmarkRequest` | `path`, `name?`, `favorite?` |
| `WebAnswerResponse` | `title`, `markdown`, `citations` |
| `WebAskRequest` | `current_only?`, `question`, `model?` |
| `WebBookmark` | `id`, `name`, `path`, `favorite`, `saved`, `last_opened`, `available` |
| `WebBookmarkRequest` | `id` |
| `WebBookmarksResponse` | `items`, `csrf_token` |
| `WebBundleResponse` | `title`, `version`, `description`, `license`, `pages`, `issues` |
| `WebCaptureRequest` | `kind`, `data` |
| `WebCaptureResponse` | `content` |
| `WebCitation` | `number`, `concept_id` |
| `WebComparisonResponse` | `diff` |
| `WebConceptPageResponse` | `items`, `next_cursor` |
| `WebConceptResponse` | `concept_id`, `type`, `title`, `description`, `tags`, `markdown`, `digest` |
| `WebConceptSummary` | `concept_id`, `type`, `title`, `description`, `tags` |
| `WebCopyRequest` | `path`, `digest`, `parent`, `name` |
| `WebCopyResponse` | `files`, `digest`, `size` |
| `WebCreateWorkspaceRequest` | `parent`, `name`, `conventions_style?`, `favorite?` |
| `WebCreateWorkspaceResponse` | `id` |
| `WebCrossSearchRequest` | `ids`, `query` |
| `WebCrossSearchResponse` | `hits`, `unavailable`, `truncated` |
| `WebCurrentRefreshResponse` | `status`, `concept_id`, `answer`, `review` |
| `WebDuplicateIngestionResponse` | `status`, `review` |
| `WebEditBookmarkRequest` | `id`, `name`, `favorite` |
| `WebEditRequest` | `id`, `digest`, `action`, `actor?`, `title?`, `body?`, `status?`, `deadline?`, `successor?`, `source_name?`, `content?` |
| `WebErrorDetail` | `code`, `message`, `retryable`, `review_id`, `diagnostic_id` |
| `WebErrorResponse` | `error` |
| `WebEvidenceRequest` | `concept_ids` |
| `WebEvidenceResponse` | `items` |
| `WebExportRequest` | — |
| `WebExportResponse` | `archive` |
| `WebFolderRequest` | `path` |
| `WebHealthResponse` | `findings`, `deterministic_has_errors`, `total`, `checked`, `counts`, `severities`, `titles`, `next_cursor` |
| `WebIngestionRequest` | `source_name`, `content`, `model?` |
| `WebLibraryRequest` | `query?`, `type?`, `current_only?`, `sort?`, `status?`, `trust?`, `freshness?`, `show?` |
| `WebLintFinding` | `origin`, `severity`, `code`, `message`, `path`, `evidence_paths`, `remediation` |
| `WebLintRequest` | `semantic?`, `model?` |
| `WebLintResponse` | `findings`, `deterministic_has_errors` |
| `WebMutationResponse` | `review_id`, `status` |
| `WebNeighborhoodRequest` | `id`, `digest`, `view` |
| `WebNeighborhoodResponse` | `pages`, `issues`, `truncated` |
| `WebOpenBookmarkResponse` | `key` |
| `WebPassageRequest` | `id`, `digest`, `start`, `end` |
| `WebPassageResponse` | `first`, `lines`, `total`, `sha256` |
| `WebPendingIngestionResponse` | `status`, `review` |
| `WebPendingRefreshResponse` | `status`, `concept_id`, `answer`, `review` |
| `WebPendingReviewSummary` | `review_id`, `kind`, `status`, `summary` |
| `WebPickDirectoryRequest` | — |
| `WebPickDirectoryResponse` | `path` |
| `WebRefreshRequest` | `current_only?`, `instruction`, `concept_id`, `model?` |
| `WebRelationshipResponse` | `digest`, `items` |
| `WebReviewResponse` | `review_id`, `kind`, `status`, `summary`, `diff`, `changed_paths`, `created_at` |
| `WebSearchResponse` | `items` |
| `WebSynthesisRequest` | `current_only?`, `question`, `model?` |
| `WebSynthesisResponse` | `answer`, `review` |
| `WebWorkspaceResponse` | `display_name`, `config_version`, `concept_counts`, `pending_review`, `invalid_documents`, `csrf_token` |
| `WebWorkspaceStartResponse` | `display_name`, `config_version`, `inventory`, `pending_review`, `csrf_token` |

Web schema SHA-256 `aff0acd1c9b568c67f072eada807398018c049abfaf0d1b5d6e14c6144cc4f0c`

## Evidence decisions

Each row describes a direct read on 1 January 2026 UTC.
Browse means an owner opening a readable page. Current and Trusted use the evidence evaluator.
The notes have no citations. The Source has a human check and a future deadline.

| Page | Browse | Current | Trusted |
| --- | --- | --- | --- |
| Stable note | Yes | Yes | No |
| Draft | Yes | No | No |
| Retired | Yes | No | No |
| Overdue | Yes | No | No |
| Invalid deadline | Yes | No | No |
| Verified original | Yes | Yes | Yes |
| Changed original | Yes | No | No |
