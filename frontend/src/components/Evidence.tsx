// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";
import { apiClient } from "../api/queries";
import { encodeConceptRoute } from "../routing/conceptRoute";

export function Evidence({
  ids,
  expectedDigest,
}: {
  readonly ids: readonly string[];
  readonly expectedDigest?: string;
}) {
  const [open, setOpen] = useState(false);
  const evidence = useQuery({
    queryKey: ["concept-evidence", ids, expectedDigest],
    queryFn: () => apiClient.evidence(ids),
    enabled: open && ids.length > 0,
    staleTime: 0,
    retry: false,
  });
  if (!ids.length) return null;
  return (
    <section aria-label="Source evidence">
      <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}>
        {open ? "Hide" : "Show"} evidence
      </button>
      {open &&
        (evidence.error ? (
          <p role="alert">Evidence unavailable.</p>
        ) : evidence.isFetching ? (
          <p role="status">Checking evidence…</p>
        ) : expectedDigest &&
          evidence.data?.items[0]?.digest !== expectedDigest ? (
          <p role="status">This concept changed. Reload to see its evidence.</p>
        ) : (
          <ul>
            {evidence.data?.items.map((item) => (
              <li key={item.concept_id}>
                <strong>{item.concept_id}</strong> · {item.trust} ·{" "}
                {item.status} · freshness {item.freshness}
                {item.computation !== "not-applicable"
                  ? " · " + item.computation
                  : ""}
                {" · "}
                <Link
                  to={
                    "/explore?mode=evidence&concept=" +
                    encodeURIComponent(item.concept_id)
                  }
                >
                  Trace evidence
                </Link>
                {item.successor && (
                  <>
                    {" "}
                    ·{" "}
                    <Link to={"/browse/" + encodeConceptRoute(item.successor)}>
                      Replacement {item.successor}
                    </Link>
                  </>
                )}
                <br />
                {item.current} current and {item.historical} past verifications
                as of <time dateTime={item.as_of}>{item.as_of}</time>
              </li>
            ))}
          </ul>
        ))}
    </section>
  );
}
