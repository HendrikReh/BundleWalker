# Explore, exchange and maintain OKF bundles

Decision of 2026-12-17 following the [interoperability design](2026-12-16-okf-v0.3-interoperability-design.md).

## Read-only exploration

The workspace manager accepts a directory selected explicitly by the local user.
Inspect a bounded snapshot of its visible OKF files with the existing parser,
resolver, lint and trust rules. Skip hidden trees and refuse unsafe filesystem
entries. The input folder needs no workspace, recovery, initialization, external
requests or model. Treat computations and links as data. The graph, evidence
chains and health filters use the same snapshot. Keep historical and current
verification distinct. Only a managed workspace can resolve a checked citation
to its immutable original bytes. Never accept a raw path from a client.

## Reviewed maintenance

Keep workspace format 1. Limit edits to supported producer types and check the
base digest. Human verification is an explicit statement about a specific revision,
separate from accepting a proposal. Preserve extensions and verification history.
Route edits, lifecycle changes and source updates through the existing single
pending review, complete diff, deterministic validation and recovery mechanism.
Keep every accepted source version. Show dependencies as candidates for review.
Do not infer a contradiction or rewrite a dependent concept from a graph edge.

## Exchange and import

Export visible wiki content to a portable archive separately from workspace backups.
Keep private raw originals and transaction state out of the archive. Searching
across workspaces requires an explicit selection of bookmarks. Keep their results
and review decisions separate. PDF and web capture produce an inspectable text
source before ingestion. Preserve the accepted text as the evidence, never run
document scripts, and keep the default suite offline.

## Copying a standalone bundle

A separate creation action lists visible files including assets, pins their paths
and bytes by digest and checks the snapshot again before initialization. Reject
destinations within the source. Keep custom documents and indexes, add workspace
scaffolding and validate the resulting wiki. Use the same exclusive initialization
and cleanup as a new empty workspace. Never initialize the original in place.
