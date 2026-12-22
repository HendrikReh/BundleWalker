// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate } from "react-router";
import type { BundlePage, WebEditRequest } from "../../api/contracts";
import { refreshReview } from "../../api/pendingReview";
import { apiClient, useWorkspace } from "../../api/queries";
import { RequestError } from "../../components/RequestError";
import { readSourceFile } from "../ingestion/source";
import { encodeConceptRoute } from "../../routing/conceptRoute";

type Action = WebEditRequest["action"];
const labels: Record<Action, string> = {
  edit: "Edit page",
  verify: "Verify concept",
  lifecycle: "Lifecycle",
  version: "Update source",
};
type Props = {
  page: BundlePage;
  pages: readonly BundlePage[];
  follow: (id: string) => void;
};

export function Maintenance({ page, pages, follow }: Props) {
  const { data } = useWorkspace({ refetchOnMount: false });
  const [active, setActive] = useState<Action>();
  if (!["Source", "Topic", "Entity", "Synthesis"].includes(page.type))
    return null;
  if (data?.pending_review)
    return (
      <Link to={"/review/" + data.pending_review.review_id}>
        Review the pending proposal
      </Link>
    );
  if (active)
    return (
      <Editor
        action={active}
        page={page}
        pages={pages}
        close={() => setActive(undefined)}
        follow={follow}
      />
    );
  return (
    <div className="x-actions x-maintenance">
      {(Object.keys(labels) as Action[]).map((action) =>
        action === "version" &&
        (page.type !== "Source" || page.status === "deprecated") ? null : (
          <button key={action} onClick={() => setActive(action)}>
            {labels[action]}
          </button>
        ),
      )}
      {page.type === "Synthesis" && (
        <Link to={"/refresh/" + encodeConceptRoute(page.id)}>
          Prepare refresh
        </Link>
      )}
    </div>
  );
}

function Editor({
  page,
  pages,
  action,
  close,
  follow,
}: Props & { action: Action; close: () => void }) {
  const client = useQueryClient();
  const navigate = useNavigate();
  const [actor, setActor] = useState("");
  const [body, setBody] = useState(page.body);
  const [title, setTitle] = useState(page.title);
  const [status, setStatus] = useState(page.status);
  const [deadline, setDeadline] = useState(page.deadline);
  const [successor, setSuccessor] = useState(
    page.links.find((e) => e.field === "superseded_by")?.target ?? "",
  );
  const [fileError, setFileError] = useState("");
  const base = { id: page.id, digest: page.digest, action };
  const compare = useMutation({
    gcTime: 0,
    mutationFn: async (file: File) => {
      const source = await readSourceFile(file);
      if ("error" in source) {
        setFileError(source.error);
        return null;
      }
      const request = {
        ...base,
        source_name: file.name,
        content: source.content,
      };
      return { request, preview: await apiClient.compareSource(request) };
    },
  });
  const prepare = useMutation({
    gcTime: 0,
    mutationFn: async () => {
      const request =
        action === "version"
          ? compare.data?.request
          : action === "lifecycle"
            ? {
                ...base,
                status,
                deadline,
                successor: status === "deprecated" ? successor : "",
              }
            : action === "edit"
              ? { ...base, actor, body, title }
              : { ...base, actor };
      if (!request) return;
      const review = await apiClient.prepareEdit(request);
      const actual = await refreshReview(client);
      if (actual !== review.review_id) throw new Error("Review changed");
      navigate("/review/" + actual);
    },
  });
  const error = prepare.error ?? compare.error;
  return (
    <form
      className="form card x-maintenance"
      onSubmit={(e) => {
        e.preventDefault();
        prepare.mutate();
      }}
    >
      <h3>{labels[action]}</h3>
      {action === "edit" && (
        <>
          <label className="field">
            Page title
            <input
              required
              maxLength={300}
              value={title}
              onChange={(e) => setTitle(e.target.value)}
            />
          </label>
          <label className="field">
            Markdown
            <textarea
              required
              rows={10}
              maxLength={128000}
              value={body}
              onChange={(e) => setBody(e.target.value)}
            />
          </label>
          <p className="field-hint">
            Keep the citation markers and references. Earlier verifications will
            remain as history.
          </p>
        </>
      )}
      {(action === "verify" || action === "edit") && (
        <label className="field">
          {action === "verify" ? "Reviewer ID" : "Author ID"}
          <input
            required
            maxLength={128}
            placeholder="alex"
            value={actor}
            onChange={(e) => setActor(e.target.value)}
          />
        </label>
      )}
      {action === "verify" && (
        <p>
          Confirm that you checked this revision against its sources. Your ID,
          time and a digest of the page will be saved after approval. Set the
          review deadline first. Changes to content or metadata require another
          check.
        </p>
      )}
      {action === "lifecycle" && (
        <>
          <label className="field">
            Status
            <select value={status} onChange={(e) => setStatus(e.target.value)}>
              {["stable", "draft", "deprecated"].map((v) => (
                <option key={v}>{v}</option>
              ))}
            </select>
          </label>
          {status === "deprecated" && (
            <label className="field">
              Replacement
              <select
                value={successor}
                onChange={(e) => setSuccessor(e.target.value)}
              >
                <option value="">No replacement</option>
                {pages
                  .filter((p) => p.id !== page.id && p.status === "stable")
                  .map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.title} · {p.id}
                    </option>
                  ))}
              </select>
            </label>
          )}
          <label className="field">
            Review deadline
            <input
              placeholder="YYYY-MM-DD or RFC 3339"
              value={deadline}
              onChange={(e) => setDeadline(e.target.value)}
            />
          </label>
          <p className="field-hint">
            A date alone expires at midnight UTC. Leave blank for no deadline.
          </p>
        </>
      )}
      {action === "version" && (
        <>
          <p>
            Keep this original, create a new Source and direct current-only
            searches to the new version. Related pages stay unchanged until you
            review them.
          </p>
          <label className="field">
            New version
            <input
              type="file"
              accept=".md,.txt"
              disabled={compare.isPending || prepare.isPending}
              onChange={(e) => {
                setFileError("");
                compare.reset();
                const file = e.target.files?.[0];
                if (file) compare.mutate(file);
              }}
            />
          </label>
          {fileError && <p role="alert">{fileError}</p>}
          {compare.isPending && <p role="status">Comparing versions…</p>}
          {compare.data && (
            <>
              <h4>Original text changes</h4>
              <pre>{compare.data.preview.diff}</pre>
              <Impact page={page} pages={pages} follow={follow} />
            </>
          )}
        </>
      )}
      {error && <RequestError error={error} />}
      <div className="x-actions">
        <button type="button" disabled={prepare.isPending} onClick={close}>
          Cancel
        </button>
        <button
          type="submit"
          className="button--primary"
          disabled={
            prepare.isPending || (action === "version" && !compare.data)
          }
        >
          Prepare review
        </button>
      </div>
    </form>
  );
}

function Impact({ page, pages, follow }: Props) {
  const inbound = new Map<string, Set<BundlePage>>();
  for (const p of pages)
    for (const edge of p.links) {
      if (edge.field === "superseded_by") continue;
      const dependents = inbound.get(edge.target) ?? new Set<BundlePage>();
      dependents.add(p);
      inbound.set(edge.target, dependents);
    }
  const affected = new Set([page]);
  for (const item of affected)
    for (const dependent of inbound.get(item.id) ?? []) affected.add(dependent);
  affected.delete(page);
  return (
    <>
      <h4>Potentially affected pages · {affected.size}</h4>
      <p>
        Check these pages for outdated claims and conflicting evidence. Follow a
        link to inspect the page before choosing the file again.
      </p>
      <ul>
        {[...affected].map((p) => {
          const direct = p.links.filter((e) => e.target === page.id);
          return (
            <li key={p.id}>
              <button
                type="button"
                className="link-button"
                onClick={() => follow(p.id)}
              >
                {p.title}
              </button>{" "}
              · {p.type} · {direct.length ? "direct" : "indirect"}{" "}
              {direct.map(
                (e, i) =>
                  e.label && (
                    <span key={i}>
                      [{e.label}]
                      {e.start && e.end
                        ? " lines " + e.start + "–" + e.end
                        : ""}{" "}
                    </span>
                  ),
              )}{" "}
              {p.type === "Synthesis" && " · consider a refresh"}
            </li>
          );
        })}
      </ul>
    </>
  );
}
