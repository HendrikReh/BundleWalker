// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { lazy, Suspense } from "react";
import { Navigate, Route, Routes, useSearchParams } from "react-router";

import { PageRequestError } from "../components/RequestError";
import { AskPage } from "../features/ask/AskPage";
import { BrowsePage } from "../features/browse/BrowsePage";
import { ConceptPage } from "../features/browse/ConceptPage";
import { LibraryHome } from "../features/browse/LibraryHome";
import { RefreshPage } from "../features/browse/RefreshPage";
import { HealthPage } from "../features/health/HealthPage";
import { ReviewPage } from "../features/review/ReviewPage";
import { useWorkspace } from "../api/queries";
import { encodeConceptRoute } from "../routing/conceptRoute";
import { App } from "./App";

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
          <Route index element={<LibraryHome />} />
          <Route path="*" element={<ConceptPage />} />
        </Route>
        <Route path="refresh/*" element={<RefreshPage />} />
        <Route path="ask" element={<AskPage />} />
        <Route path="health" element={<HealthPage />} />
        <Route
          path="ingest"
          element={
            <Suspense
              fallback={
                <p className="loading-state" role="status">
                  Loading form…
                </p>
              }
            >
              <IngestionPage />
            </Suspense>
          }
        />
        <Route path="review/:reviewId" element={<ReviewPage />} />
        <Route path="lint" element={<Navigate replace to="/health" />} />
        <Route path="explore" element={<FromExplorer />} />
      </Route>
    </Routes>
  );
}

/** Lead an address of the former Explorer to the same page of the Library. */
function FromExplorer() {
  const [params] = useSearchParams();
  const concept = params.get("concept");
  const view = params.get("mode") === "evidence" ? "?view=evidence" : "";
  return (
    <Navigate
      replace
      to={concept ? `/browse/${encodeConceptRoute(concept)}${view}` : "/browse"}
    />
  );
}

function DefaultRoute() {
  const workspace = useWorkspace({ refetchOnMount: false });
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
