// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { lazy, Suspense } from "react";
import { Navigate, Route, Routes } from "react-router";

import { PageRequestError } from "../components/RequestError";
import { AskPage } from "../features/ask/AskPage";
import { BrowsePage, NoOpenConcept } from "../features/browse/BrowsePage";
import { ConceptPage } from "../features/browse/ConceptPage";
import { RefreshPage } from "../features/browse/RefreshPage";
import { LintPage } from "../features/lint/LintPage";
import { ReviewPage } from "../features/review/ReviewPage";
import { useWorkspace } from "../api/queries";
import { App } from "./App";

const Explorer = lazy(() => import("../features/explorer/Explorer"));
const IngestionPage = lazy(() => import("../features/ingestion/IngestionPage"));
const WorkspaceManager = lazy(
  () => import("../features/workspaces/WorkspaceManager"),
);

export function AppRoutes() {
  return (
    <Routes>
      <Route
        path="workspaces"
        element={
          <Suspense
            fallback={
              <p className="loading-state" role="status">
                Loading workspaces…
              </p>
            }
          >
            <WorkspaceManager />
          </Suspense>
        }
      />
      <Route element={<App />}>
        <Route index element={<DefaultRoute />} />
        <Route path="browse" element={<BrowsePage />}>
          <Route index element={<NoOpenConcept />} />
          <Route path="*" element={<ConceptPage />} />
        </Route>
        <Route path="refresh/*" element={<RefreshPage />} />
        <Route
          path="explore"
          element={
            <Suspense fallback={<p role="status">Reading bundle…</p>}>
              <Explorer />
            </Suspense>
          }
        />
        <Route path="ask" element={<AskPage />} />
        <Route path="lint" element={<LintPage />} />
        <Route
          path="ingest"
          element={
            <Suspense
              fallback={
                <p className="loading-state" role="status">
                  Loading ingestion…
                </p>
              }
            >
              <IngestionPage />
            </Suspense>
          }
        />
        <Route path="review/:reviewId" element={<ReviewPage />} />
      </Route>
    </Routes>
  );
}

function DefaultRoute() {
  const workspace = useWorkspace();
  if (workspace.data === undefined && workspace.error)
    return (
      <PageRequestError title="Workspace unavailable" error={workspace.error} />
    );
  if (workspace.data === undefined)
    return (
      <p className="loading-state" role="status">
        Loading workspace…
      </p>
    );
  return (
    <Navigate
      replace
      to={
        workspace.data.pending_review
          ? `/review/${workspace.data.pending_review.review_id}`
          : "/browse"
      }
    />
  );
}
