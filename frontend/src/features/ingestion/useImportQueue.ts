// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useEffectEvent, useState } from "react";
import { useNavigate, useOutletContext } from "react-router";

import { ApiError } from "../../api/client";
import { apiClient, queryKeys } from "../../api/queries";
import type { WebMutationResponse } from "../../api/contracts";
import { readSourceFile, refreshReview } from "./source";

type Decision = "Imported" | "Discarded";
type Result =
  Decision | "Duplicate" | "Skipped" | "Cancelled" | "Resolved elsewhere";
type Item = { file: File } & (
  | { status: "Waiting" | "Preparing" | Result }
  | { status: "Failed"; message: string }
  | {
      status: "Awaiting review";
      id: string;
      verified: boolean;
      decision?: Decision;
    }
);

export function finished(item: Item) {
  return (
    item.status !== "Waiting" &&
    item.status !== "Preparing" &&
    item.status !== "Failed" &&
    item.status !== "Awaiting review"
  );
}

// Only replace the exact item that started an operation. A late response cannot
// advance another selection, even if it has the same file name.
function replace(items: Item[], previous: Item, next: Item) {
  return items.map((item) => (item === previous ? next : item));
}

/** Lives on one cockpit's layout, across navigation between ingestion and review. */
export function useImportQueueController(
  onImportPage: boolean,
  blocked: boolean,
) {
  const [items, setItems] = useState<Item[]>([]);
  const [model, setModel] = useState<string | null>(null);
  const [paused, setPaused] = useState(false);
  const client = useQueryClient();
  const navigate = useNavigate();
  const current = items.find((item) => !finished(item));
  const waiting =
    current?.status === "Waiting" && onImportPage && !paused && !blocked
      ? current
      : undefined;

  const openReview = useEffectEvent((id: string) => {
    if (onImportPage) navigate("/review/" + id);
  });

  useEffect(() => {
    if (!waiting) return;
    let cancelled = false;
    const { file } = waiting;
    async function prepare(item: Item) {
      const source = await readSourceFile(file);
      // A pause, route change or StrictMode remount can interrupt the read.
      // Once submitted, always handle the result, even if the user left this page.
      if (cancelled) return;
      if ("error" in source) {
        setItems((items) =>
          replace(items, item, {
            file,
            status: "Failed",
            message: source.error,
          }),
        );
        return;
      }
      const sending: Item = { file, status: "Preparing" };
      setItems((items) => replace(items, item, sending));
      let result;
      try {
        result = await apiClient.prepareIngestion({
          source_name: file.name,
          content: source.content,
          model,
        });
      } catch (error) {
        const message =
          error instanceof ApiError
            ? error.message
            : "Request failed. Check for a pending review before retrying.";
        setItems((items) =>
          replace(items, sending, { file, status: "Failed", message }),
        );
        void client.invalidateQueries({ queryKey: queryKeys.workspace });
        return;
      }
      if (result.status === "duplicate") {
        setItems((items) =>
          replace(items, sending, { file, status: "Duplicate" }),
        );
        return;
      }
      const id = result.review.review_id;
      const verified = await refreshReview(client).then(
        (currentId) => currentId === id,
        () => false,
      );
      setItems((items) =>
        replace(items, sending, {
          file,
          status: "Awaiting review",
          id,
          verified,
        }),
      );
      if (verified) openReview(id);
    }
    void prepare(waiting);
    return () => {
      cancelled = true;
    };
  }, [waiting, client, model]);

  function start(files: readonly File[], model: string | null) {
    if (items.length || blocked) return;
    setModel(model);
    setPaused(false);
    setItems(files.map((file) => ({ file, status: "Waiting" })));
  }

  function recordDecision(
    result: WebMutationResponse,
    refresh: "complete" | "uncertain",
  ) {
    if (
      current?.status !== "Awaiting review" ||
      current.id !== result.review_id
    )
      return;
    // Keep an acknowledged decision even if the following reads fail. Only
    // a confirmed refresh permits automatic continuation.
    const decision = result.status === "applied" ? "Imported" : "Discarded";
    setItems((items) =>
      replace(
        items,
        current,
        refresh === "complete"
          ? { file: current.file, status: decision }
          : { ...current, verified: false, decision },
      ),
    );
  }

  async function checkReview() {
    if (current?.status !== "Awaiting review") return;
    let id;
    try {
      id = await refreshReview(client);
    } catch {
      setItems((items) =>
        replace(items, current, { ...current, verified: false }),
      );
      return;
    }
    if (id === current.id) {
      if (current.decision) return;
      setItems((items) =>
        replace(items, current, { ...current, verified: true }),
      );
    } else {
      // Without a matching response we cannot infer what the CLI, MCP or another tab did.
      setPaused(true);
      setItems((items) =>
        replace(items, current, {
          file: current.file,
          status: current.decision ?? "Resolved elsewhere",
        }),
      );
    }
  }

  function failedAction(status: "Waiting" | "Skipped") {
    if (current?.status === "Failed")
      setItems((items) =>
        replace(items, current, { file: current.file, status }),
      );
  }

  function cancel() {
    setItems((items) =>
      items.map((item) =>
        item.status === "Waiting" || item.status === "Failed"
          ? { file: item.file, status: "Cancelled" }
          : item,
      ),
    );
  }

  return {
    items,
    current,
    paused,
    blocked,
    start,
    recordDecision,
    checkReview,
    canCancel: items.some(
      (item) => item.status === "Waiting" || item.status === "Failed",
    ),
    togglePause: () => setPaused((paused) => !paused),
    cancel,
    retry: () => failedAction("Waiting"),
    skip: () => failedAction("Skipped"),
    clear: () => {
      if (!current) {
        setItems([]);
        setModel(null);
      }
    },
  };
}

export function useImportQueue() {
  return useOutletContext<ReturnType<typeof useImportQueueController>>();
}
