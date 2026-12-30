// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router";
import type { BundlePage, WebEditRequest } from "../../api/contracts";
import { refreshReview } from "../../api/pendingReview";
import { apiClient, useLibrary } from "../../api/queries";
import { RequestError } from "../../components/RequestError";
import { readSourceFile } from "../ingestion/source";
import { STATE_WORDS } from "../../components/stateWords";

type Action = WebEditRequest["action"];
const TITLES: Record<Action, string> = {
  edit: "Edit this page",
  verify: "Verify this page",
  lifecycle: "Status and review date",
  version: "Add a new version of this source",
};
type Props = {
  page: BundlePage;
  pages: readonly BundlePage[];
  follow: (id: string) => void;
};

/** Who edited or verified last in this tab, so that it is typed only once. */
let lastActor = "";

/** The form of one action. It prepares a proposal and leaves the page as it is. */
export function ChangeForm({
  page,
  pages,
  action,
  close,
  follow,
}: Props & { action: Action; close: () => void }) {
  const client = useQueryClient();
  const navigate = useNavigate();
  const [actor, setActor] = useState(lastActor);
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
      className="form card change-form"
      aria-label={TITLES[action]}
      onSubmit={(e) => {
        e.preventDefault();
        prepare.mutate();
      }}
    >
      <h2>{TITLES[action]}</h2>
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
            Keep the markers such as [1] and the lines they lead to. Earlier
            checks of this page become history.
          </p>
        </>
      )}
      {(action === "verify" || action === "edit") && (
        <label className="field">
          {action === "verify" ? "Your reviewer ID" : "Your author ID"}
          <input
            required
            maxLength={128}
            placeholder="alex"
            value={actor}
            onChange={(e) => {
              setActor(e.target.value);
              lastActor = e.target.value;
            }}
          />
        </label>
      )}
      {action === "verify" && (
        <p>
          You confirm that you compared this page with its sources. Your ID and
          the time are saved with it once you apply the proposal. Any later
          change of the page, also of its review date, needs a new check. So set
          the review date first.
        </p>
      )}
      {action === "lifecycle" && (
        <>
          <label className="field">
            Status
            <select value={status} onChange={(e) => setStatus(e.target.value)}>
              {["stable", "draft", "deprecated"].map((v) => (
                <option key={v} value={v}>
                  {STATE_WORDS.status.get(v)}
                </option>
              ))}
            </select>
          </label>
          {status === "deprecated" && (
            <Successor id={page.id} value={successor} change={setSuccessor} />
          )}
          <label className="field">
            Review again by
            <input
              // A deadline may also name a time, which a date field cannot show.
              type={
                /^(?:\d{4}-\d{2}-\d{2})?$/u.test(page.deadline)
                  ? "date"
                  : "text"
              }
              value={deadline}
              onChange={(e) => setDeadline(e.target.value)}
            />
          </label>
          <p className="field-hint">
            From this day on (midnight UTC) the page counts as overdue. Leave it
            empty for no review date.
          </p>
        </>
      )}
      {action === "version" && (
        <>
          <p>
            The old source stays as it is and points to the new one. Pages that
            cite the old source do not change until you edit them.
          </p>
          <label className="field">
            Markdown or text file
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
              <h3>What changed in the text</h3>
              <pre>{compare.data.preview.diff}</pre>
              <Impact page={page} pages={pages} follow={follow} />
            </>
          )}
        </>
      )}
      {error && <RequestError error={error} />}
      <div className="form-actions">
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
          Prepare proposal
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
      <h3>Pages that may be affected · {affected.size}</h3>
      <p>
        They rest on this source, directly or through another page. Check them
        for claims that no longer hold.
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

function Successor({
  id,
  value,
  change,
}: {
  id: string;
  value: string;
  change: (id: string) => void;
}) {
  const [query, setQuery] = useState("");
  const found = useLibrary({ query, status: "stable" });
  const choices =
    found.data?.pages
      .flatMap((p) => p.items)
      .filter((p) => p.concept_id !== id) ?? [];
  return (
    <>
      <label className="field">
        Find a replacement
        <input
          type="search"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
        />
      </label>
      <label className="field">
        Replaced by
        <select value={value} onChange={(event) => change(event.target.value)}>
          <option value="">No replacement</option>
          {value && !choices.some((p) => p.concept_id === value) ? (
            <option value={value}>{value}</option>
          ) : null}
          {choices.map((p) => (
            <option key={p.concept_id} value={p.concept_id}>
              {p.title} · {p.concept_id}
            </option>
          ))}
        </select>
      </label>
      {found.expired ? (
        <button type="button" onClick={() => void found.restart()}>
          Restart results
        </button>
      ) : found.hasNextPage ? (
        <button
          type="button"
          disabled={found.isFetching}
          onClick={() => void found.fetchNextPage()}
        >
          More replacements
        </button>
      ) : null}
      {found.error ? <RequestError error={found.error} /> : null}
    </>
  );
}
