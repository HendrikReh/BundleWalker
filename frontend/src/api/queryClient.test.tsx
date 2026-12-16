// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import {
  QueryClientProvider,
  focusManager,
  onlineManager,
  useMutation,
  useQuery,
} from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import type { PropsWithChildren } from "react";
import { afterEach, expect, test, vi } from "vitest";

import { ApiError } from "./client";
import { createQueryClient } from "./queryClient";

const KEY = ["answer"] as const;

function serverError(code: string, retryable: boolean): ApiError {
  return new ApiError({
    code,
    message: code,
    retryable,
    review_id: null,
    diagnostic_id: null,
  });
}

function cockpit() {
  const queryClient = createQueryClient();
  return function Wrapper({ children }: PropsWithChildren) {
    return (
      <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
    );
  };
}

afterEach(() => {
  vi.useRealTimers();
  onlineManager.setOnline(true);
  focusManager.setFocused(undefined);
});

test("a failure the server does not call retryable is shown at once", async () => {
  const queryFn = vi.fn().mockRejectedValue(serverError("okf_error", false));

  const { result } = renderHook(() => useQuery({ queryKey: KEY, queryFn }), {
    wrapper: cockpit(),
  });

  await waitFor(() => expect(result.current.isError).toBe(true));
  expect(queryFn).toHaveBeenCalledTimes(1);
});

test("a request that got no answer from the server is not repeated", async () => {
  const queryFn = vi.fn().mockRejectedValue(new TypeError("Failed to fetch"));

  const { result } = renderHook(() => useQuery({ queryKey: KEY, queryFn }), {
    wrapper: cockpit(),
  });

  await waitFor(() => expect(result.current.isError).toBe(true));
  expect(queryFn).toHaveBeenCalledTimes(1);
});

test("a busy workspace is asked once more and its answer is used", async () => {
  vi.useFakeTimers();
  const queryFn = vi
    .fn()
    .mockRejectedValueOnce(serverError("workspace_busy", true))
    .mockResolvedValue("free again");

  const { result } = renderHook(() => useQuery({ queryKey: KEY, queryFn }), {
    wrapper: cockpit(),
  });
  await act(() => vi.advanceTimersByTimeAsync(60_000));

  expect(result.current.data).toBe("free again");
  expect(queryFn).toHaveBeenCalledTimes(2);
});

test("a workspace that stays busy is reported after the second answer", async () => {
  vi.useFakeTimers();
  const queryFn = vi
    .fn()
    .mockRejectedValue(serverError("workspace_busy", true));

  const { result } = renderHook(() => useQuery({ queryKey: KEY, queryFn }), {
    wrapper: cockpit(),
  });
  await act(() => vi.advanceTimersByTimeAsync(60_000));

  expect(result.current.isError).toBe(true);
  expect(queryFn).toHaveBeenCalledTimes(2);
});

test("a write is sent once, whatever the server answers", async () => {
  vi.useFakeTimers();
  const mutationFn = vi
    .fn<() => Promise<string>>()
    .mockRejectedValue(serverError("workspace_busy", true));

  const { result } = renderHook(() => useMutation({ mutationFn }), {
    wrapper: cockpit(),
  });
  act(() => result.current.mutate());
  await act(() => vi.advanceTimersByTimeAsync(60_000));

  expect(result.current.isError).toBe(true);
  expect(mutationFn).toHaveBeenCalledTimes(1);
});

test("reading and writing go on when the computer loses its network", async () => {
  onlineManager.setOnline(false);
  const queryFn = vi.fn().mockResolvedValue("read");
  const mutationFn = vi
    .fn<() => Promise<string>>()
    .mockResolvedValue("written");

  const { result } = renderHook(
    () => ({
      query: useQuery({ queryKey: KEY, queryFn }),
      mutation: useMutation({ mutationFn }),
    }),
    { wrapper: cockpit() },
  );
  act(() => result.current.mutation.mutate());

  // The server is this computer. No network is needed to reach it.
  await waitFor(() => expect(result.current.query.data).toBe("read"));
  await waitFor(() => expect(result.current.mutation.data).toBe("written"));
});

test("a second reader within a second uses the answer that is there", async () => {
  const queryFn = vi.fn().mockResolvedValue("answer");
  const wrapper = cockpit();
  const first = renderHook(() => useQuery({ queryKey: KEY, queryFn }), {
    wrapper,
  });
  await waitFor(() => expect(first.result.current.data).toBe("answer"));

  const second = renderHook(() => useQuery({ queryKey: KEY, queryFn }), {
    wrapper,
  });

  expect(second.result.current.data).toBe("answer");
  expect(queryFn).toHaveBeenCalledTimes(1);
});

test("a tab that becomes visible again asks for the current state", async () => {
  vi.useFakeTimers();
  const queryFn = vi.fn().mockResolvedValue("answer");
  const { result } = renderHook(() => useQuery({ queryKey: KEY, queryFn }), {
    wrapper: cockpit(),
  });
  await act(() => vi.advanceTimersByTimeAsync(0));
  expect(result.current.data).toBe("answer");

  // Another program may have changed the workspace while the tab was hidden.
  await act(() => vi.advanceTimersByTimeAsync(1_001));
  act(() => {
    focusManager.setFocused(false);
    focusManager.setFocused(true);
  });
  await act(() => vi.advanceTimersByTimeAsync(0));

  expect(queryFn).toHaveBeenCalledTimes(2);
});
