# Review a queue of local files in the browser

Decision of 2026-12-17 extending [New ingestion](2026-07-25-local-web-ui-design.md#new-ingestion).

The cockpit accepts a selection or drop of several Markdown and text files. The user
checks the order and starts the import explicitly. The tab keeps file references in
memory and reads one file at a time. The existing ingestion endpoint receives one
basename, UTF-8 text and the selected model. Duplicate detection stays in the workflow
before model resolution. No server job, new API, storage format or MCP change is needed.

An accepted duplicate advances automatically. A new proposal opens the existing review
workbench. A successful decision for the matching review ID and a refresh of workspace
and review state allow the next file to start. Never resolve a review automatically or
infer acceptance from a missing review. After an external decision, check the server
and require explicit continuation. A failed file waits for Retry or Skip. A retry can
incur a new provider charge.

Pause stops the next file. Cancel remaining drops waiting work and leaves an in-flight
request and any pending review intact. Other cockpit pages can be visited without
losing progress. New requests start only on the import page. Reloading or closing the
tab forgets the queue. A pending review remains in the workspace.
