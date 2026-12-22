// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { vi } from "vitest";

import { AppRoutes } from "../app/routes";
import { Address } from "./Address";
import { jsonResponse } from "./responses";

export const WORKSPACE = {
  display_name: "knowledge",
  config_version: 1,
  concept_counts: { Topic: 1 } as Record<string, number>,
  pending_review: null as unknown,
  invalid_documents: 0,
  csrf_token: "csrf-token",
};

/** The whole cockpit at one address. */
export function renderCockpit(address = "/browse") {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  const view = render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[address]}>
        <AppRoutes />
        <Address />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return { ...view, queryClient };
}

/** Answer each address with its body. An address that is not listed answers 404. */
export function serve(responses: Readonly<Record<string, unknown>>) {
  const answers = { "/api/v1/workspace": WORKSPACE, ...responses };
  vi.mocked(fetch).mockImplementation((input) => {
    const body = (answers as Record<string, unknown>)[String(input)];
    if (body instanceof Promise) return body as Promise<Response>;
    if (body instanceof Response) return Promise.resolve(body.clone());
    return Promise.resolve(
      body === undefined
        ? jsonResponse(
            {
              error: {
                code: "concept_not_found",
                message: "not served by this test",
                retryable: false,
                review_id: null,
                diagnostic_id: null,
              },
            },
            404,
          )
        : jsonResponse(body),
    );
  });
}

export function requestsTo(address: string) {
  return vi
    .mocked(fetch)
    .mock.calls.filter(([input]) => String(input) === address);
}
