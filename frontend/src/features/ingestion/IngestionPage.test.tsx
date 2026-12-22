// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, useLocation } from "react-router";
import { afterEach, beforeEach, expect, test, vi } from "vitest";

import { AppRoutes } from "../../app/routes";
import { jsonResponse } from "../../test/responses";

const workspace = {
  display_name: "knowledge",
  config_version: 1,
  concept_counts: { Topic: 1 },
  pending_review: null,
  invalid_documents: 0,
  csrf_token: "csrf-token",
};

const pendingResult = {
  status: "pending",
  review: {
    review_id: "a".repeat(32),
    kind: "ingestion",
    status: "pending",
    summary: "Integrated browser notes",
    diff: "--- /dev/null\n+++ wiki/sources/notes.md\n",
    changed_paths: ["sources/notes.md"],
    created_at: "2026-07-25T12:00:00Z",
  },
};

function LocationProbe() {
  return <div data-testid="location">{useLocation().pathname}</div>;
}

function renderIngestion() {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
      mutations: { retry: false },
    },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={["/ingest"]}>
        <AppRoutes />
        <LocationProbe />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

function textFile(name: string, content: string): File {
  return byteFile(name, new TextEncoder().encode(content));
}

function byteFile(name: string, bytes: Uint8Array): File {
  const ownedBytes = new Uint8Array(bytes.byteLength);
  ownedBytes.set(bytes);
  const file = new File([ownedBytes.buffer], name, {
    type: "text/markdown",
  });
  Object.defineProperty(file, "arrayBuffer", {
    configurable: true,
    value: vi.fn().mockResolvedValue(ownedBytes.slice().buffer),
  });
  Object.defineProperty(file, "text", {
    configurable: true,
    value: vi.fn().mockResolvedValue(new TextDecoder().decode(ownedBytes)),
  });
  return file;
}

function ingestionRequest(): [RequestInfo | URL, RequestInit | undefined] {
  const call = vi
    .mocked(fetch)
    .mock.calls.find(([url]) => url === "/api/v1/ingestions");
  if (call === undefined) throw new Error("ingestion request was not sent");
  return [call[0], call[1]];
}

beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn());
});

afterEach(() => {
  vi.unstubAllGlobals();
});

test("uploads one accepted file by reading its bytes and sending its basename as JSON", async () => {
  vi.mocked(fetch)
    .mockResolvedValueOnce(jsonResponse(workspace))
    .mockResolvedValueOnce(jsonResponse({ status: "duplicate", review: null }));
  const user = userEvent.setup();
  renderIngestion();

  await user.click(await screen.findByRole("radio", { name: "Choose files" }));
  const input = screen.getByLabelText("Add files") as HTMLInputElement;
  expect(input.accept).toBe(".md,.txt");
  expect(input.multiple).toBe(true);
  const first = textFile("meeting notes.md", "# Meeting\n\nEvidence.");
  await user.upload(input, first);

  await user.click(screen.getByRole("button", { name: "Prepare proposal" }));

  await screen.findByText(/^This source is already in the wiki\./u);
  expect(first.arrayBuffer).toHaveBeenCalledTimes(1);
  const [, init] = ingestionRequest();
  expect(init?.headers).toBeInstanceOf(Headers);
  expect(JSON.parse(String(init?.body))).toEqual({
    source_name: "meeting notes.md",
    content: "# Meeting\n\nEvidence.",
    model: null,
  });
});

test("rejects malformed UTF-8 file bytes without sending replacement text", async () => {
  vi.mocked(fetch).mockResolvedValueOnce(jsonResponse(workspace));
  const user = userEvent.setup();
  renderIngestion();

  await user.click(await screen.findByRole("radio", { name: "Choose files" }));
  const file = byteFile(
    "malformed.md",
    new Uint8Array([0x23, 0x20, 0xc3, 0x28]),
  );
  const input = screen.getByLabelText("Add files");
  await user.upload(input, file);
  await user.click(screen.getByRole("button", { name: "Prepare proposal" }));

  expect((await screen.findByRole("alert")).textContent).toContain(
    "valid UTF-8",
  );
  expect(screen.getByText("Selected: malformed.md")).toBeTruthy();
  expect(screen.getByRole("radio", { name: "Choose files" })).toHaveProperty(
    "checked",
    true,
  );
  expect(document.activeElement).toBe(screen.getByRole("alert"));
  expect(file.arrayBuffer).toHaveBeenCalledTimes(1);
  expect(file.text).not.toHaveBeenCalled();
  expect(
    vi.mocked(fetch).mock.calls.filter(([url]) => url === "/api/v1/ingestions"),
  ).toHaveLength(0);
});

test("preserves valid multibyte UTF-8 file content exactly", async () => {
  vi.mocked(fetch)
    .mockResolvedValueOnce(jsonResponse(workspace))
    .mockResolvedValueOnce(jsonResponse({ status: "duplicate", review: null }));
  const user = userEvent.setup();
  renderIngestion();

  await user.click(await screen.findByRole("radio", { name: "Choose files" }));
  const utf8 = new Uint8Array([
    0x23, 0x20, 0x47, 0x72, 0xc3, 0xbc, 0xc3, 0x9f, 0x65, 0x20, 0xf0, 0x9f,
    0x8c, 0x8d,
  ]);
  await user.upload(
    screen.getByLabelText("Add files"),
    byteFile("grüße.md", utf8),
  );
  await user.click(screen.getByRole("button", { name: "Prepare proposal" }));

  await screen.findByText(/^This source is already in the wiki\./u);
  const [, init] = ingestionRequest();
  expect(JSON.parse(String(init?.body))).toMatchObject({
    source_name: "grüße.md",
    content: "# Grüße 🌍",
  });
});

test("submits only the active mode and supports dropping a single file", async () => {
  vi.mocked(fetch)
    .mockResolvedValueOnce(jsonResponse(workspace))
    .mockResolvedValueOnce(jsonResponse({ status: "duplicate", review: null }));
  const user = userEvent.setup();
  renderIngestion();

  const pasted = await screen.findByRole("textbox", { name: "Text" });
  await user.type(pasted, "Pasted content that must stay inactive.");
  await user.click(screen.getByRole("radio", { name: "Choose files" }));
  const file = textFile("dropped.txt", "Dropped evidence.");
  fireEvent.drop(screen.getByTestId("file-drop-target"), {
    dataTransfer: { files: [file] },
  });
  await user.click(screen.getByRole("button", { name: "Prepare proposal" }));

  await screen.findByText(/^This source is already in the wiki\./u);
  const [, init] = ingestionRequest();
  expect(JSON.parse(String(init?.body))).toMatchObject({
    source_name: "dropped.txt",
    content: "Dropped evidence.",
  });
  expect(JSON.parse(String(init?.body)).content).not.toContain(
    "Pasted content",
  );
});

test.each([
  ["unsupported suffix", textFile("notes.pdf", "Evidence.")],
  ["unsafe separator", textFile("folder/notes.md", "Evidence.")],
  ["dot-only name", textFile(".md", "Evidence.")],
  ["control character", textFile("notes\nprivate.md", "Evidence.")],
  ["blank content", textFile("notes.md", " \n\t")],
  ["oversized bytes", textFile("notes.md", "a".repeat(4_000_001))],
])(
  "repeats %s validation before submitting a selected file",
  async (_case, file) => {
    vi.mocked(fetch).mockResolvedValueOnce(jsonResponse(workspace));
    const user = userEvent.setup();
    renderIngestion();

    await user.click(
      await screen.findByRole("radio", { name: "Choose files" }),
    );
    fireEvent.drop(screen.getByTestId("file-drop-target"), {
      dataTransfer: { files: [file] },
    });
    await user.click(screen.getByRole("button", { name: "Prepare proposal" }));

    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(
      vi
        .mocked(fetch)
        .mock.calls.filter(([url]) => url === "/api/v1/ingestions"),
    ).toHaveLength(0);
  },
);

test("preserves pasted content and source name after a bounded error", async () => {
  vi.mocked(fetch)
    .mockResolvedValueOnce(jsonResponse(workspace))
    .mockResolvedValueOnce(
      jsonResponse(
        {
          error: {
            code: "model_failed",
            message: "model request failed",
            retryable: false,
            review_id: null,
            diagnostic_id: null,
          },
        },
        502,
      ),
    );
  const user = userEvent.setup();
  renderIngestion();

  const sourceName = await screen.findByRole("textbox", {
    name: "File name",
  });
  const content = screen.getByRole("textbox", { name: "Text" });
  await user.clear(sourceName);
  await user.type(sourceName, "field-notes.md");
  await user.type(content, "# Field notes\n\nEvidence.");
  await user.click(screen.getByRole("button", { name: "Prepare proposal" }));

  await screen.findByText("model request failed");
  expect((sourceName as HTMLInputElement).value).toBe("field-notes.md");
  expect((content as HTMLTextAreaElement).value).toBe(
    "# Field notes\n\nEvidence.",
  );
  expect(screen.getByRole("status").textContent).toContain(
    "No proposal was prepared",
  );
});

test("shows a no-change result for duplicate pasted content", async () => {
  vi.mocked(fetch)
    .mockResolvedValueOnce(jsonResponse(workspace))
    .mockResolvedValueOnce(jsonResponse({ status: "duplicate", review: null }));
  const user = userEvent.setup();
  renderIngestion();

  await user.type(
    await screen.findByRole("textbox", { name: "Text" }),
    "Existing evidence.",
  );
  await user.click(screen.getByRole("button", { name: "Prepare proposal" }));

  expect(
    await screen.findByText(/^This source is already in the wiki\./u),
  ).toBeTruthy();
  expect(screen.getByRole("status").textContent).toContain(
    "No changes prepared",
  );
});

test("navigates a pending result to its opaque review route", async () => {
  vi.mocked(fetch).mockImplementation((input) => {
    const path = String(input);
    if (path === "/api/v1/workspace") {
      return Promise.resolve(
        jsonResponse({
          ...workspace,
          pending_review: {
            review_id: pendingResult.review.review_id,
            kind: pendingResult.review.kind,
            status: pendingResult.review.status,
            summary: pendingResult.review.summary,
          },
        }),
      );
    }
    if (path === "/api/v1/ingestions") {
      return Promise.resolve(jsonResponse(pendingResult));
    }
    if (path === "/api/v1/review") {
      return Promise.resolve(jsonResponse(pendingResult.review));
    }
    throw new Error(`Unexpected request: ${path}`);
  });
  const user = userEvent.setup();
  renderIngestion();

  await user.type(
    await screen.findByRole("textbox", { name: "Text" }),
    "New evidence.",
  );
  await user.click(screen.getByRole("button", { name: "Prepare proposal" }));

  await waitFor(() => {
    expect(screen.queryByRole("heading", { name: "Add source" })).toBeNull();
  });
  expect(
    await screen.findByRole("heading", { name: "Review proposal" }),
  ).toBeTruthy();
  expect(screen.getByText("Integrated browser notes")).toBeTruthy();
});

test("waits for both authoritative refetches before navigating", async () => {
  let workspaceCalls = 0;
  let resolveReview: ((response: Response) => void) | undefined;
  const reviewResponse = new Promise<Response>((resolve) => {
    resolveReview = resolve;
  });
  vi.mocked(fetch).mockImplementation((input) => {
    const path = String(input);
    if (path === "/api/v1/workspace") {
      workspaceCalls += 1;
      return Promise.resolve(
        workspaceCalls === 1
          ? jsonResponse(workspace)
          : jsonResponse({
              ...workspace,
              pending_review: {
                review_id: pendingResult.review.review_id,
                kind: pendingResult.review.kind,
                status: pendingResult.review.status,
                summary: pendingResult.review.summary,
              },
            }),
      );
    }
    if (path === "/api/v1/ingestions") {
      return Promise.resolve(jsonResponse(pendingResult));
    }
    if (path === "/api/v1/review") return reviewResponse;
    throw new Error(`Unexpected request: ${path}`);
  });
  const user = userEvent.setup();
  renderIngestion();

  await user.type(
    await screen.findByRole("textbox", { name: "Text" }),
    "New evidence.",
  );
  await user.click(screen.getByRole("button", { name: "Prepare proposal" }));

  await waitFor(() => {
    expect(
      vi.mocked(fetch).mock.calls.filter(([url]) => url === "/api/v1/review"),
    ).toHaveLength(1);
  });
  expect(screen.getByTestId("location").textContent).toBe("/ingest");
  expect(screen.getByRole("heading", { name: "Add source" })).toBeTruthy();
  expect(
    screen.queryByRole("link", { name: "Review the proposal" }),
  ).toBeNull();

  if (resolveReview === undefined) {
    throw new Error("review response resolver was not initialized");
  }
  resolveReview(jsonResponse(pendingResult.review));

  await waitFor(() => {
    expect(screen.getByTestId("location").textContent).toBe(
      `/review/${pendingResult.review.review_id}`,
    );
  });
  expect(
    await screen.findByRole("heading", { name: "Review proposal" }),
  ).toBeTruthy();
});

test("retains a pending ingestion when workspace reconciliation fails", async () => {
  let workspaceCalls = 0;
  vi.mocked(fetch).mockImplementation((input) => {
    const path = String(input);
    if (path === "/api/v1/workspace") {
      workspaceCalls += 1;
      return workspaceCalls === 1
        ? Promise.resolve(jsonResponse(workspace))
        : Promise.reject(new Error("workspace reload failed"));
    }
    if (path === "/api/v1/ingestions") {
      return Promise.resolve(jsonResponse(pendingResult));
    }
    if (path === "/api/v1/review") {
      return Promise.resolve(jsonResponse(pendingResult.review));
    }
    throw new Error(`Unexpected request: ${path}`);
  });
  const user = userEvent.setup();
  renderIngestion();

  await user.type(
    await screen.findByRole("textbox", { name: "Text" }),
    "New evidence.",
  );
  await user.click(screen.getByRole("button", { name: "Prepare proposal" }));

  expect(
    (
      await screen.findByRole("status", {
        name: "Ingestion reconciliation warning",
      })
    ).textContent,
  ).toContain(
    "The proposal was prepared, but its state could not be confirmed",
  );
  expect(screen.getByRole("heading", { name: "Add source" })).toBeTruthy();
  expect(screen.getByTestId("location").textContent).toBe("/ingest");
  expect(
    screen
      .getByRole("link", { name: "Review the proposal" })
      .getAttribute("href"),
  ).toBe(`/review/${pendingResult.review.review_id}`);
  expect(screen.getByText("Integrated browser notes")).toBeTruthy();
  expect(screen.queryByText("No proposal was prepared")).toBeNull();
  expect(
    vi.mocked(fetch).mock.calls.filter(([url]) => url === "/api/v1/ingestions"),
  ).toHaveLength(1);
  expect(
    screen.getByRole("button", { name: "Prepare proposal" }),
  ).toHaveProperty("disabled", true);
  await user.click(screen.getByRole("button", { name: "Prepare proposal" }));
  expect(
    vi.mocked(fetch).mock.calls.filter(([url]) => url === "/api/v1/ingestions"),
  ).toHaveLength(1);
});

test("retains a pending ingestion when review reconciliation fails", async () => {
  let workspaceCalls = 0;
  vi.mocked(fetch).mockImplementation((input) => {
    const path = String(input);
    if (path === "/api/v1/workspace") {
      workspaceCalls += 1;
      return Promise.resolve(
        workspaceCalls === 1
          ? jsonResponse(workspace)
          : jsonResponse({
              ...workspace,
              pending_review: {
                review_id: pendingResult.review.review_id,
                kind: pendingResult.review.kind,
                status: pendingResult.review.status,
                summary: pendingResult.review.summary,
              },
            }),
      );
    }
    if (path === "/api/v1/ingestions") {
      return Promise.resolve(jsonResponse(pendingResult));
    }
    if (path === "/api/v1/review") {
      return Promise.reject(new Error("review reload failed"));
    }
    throw new Error(`Unexpected request: ${path}`);
  });
  const user = userEvent.setup();
  renderIngestion();

  await user.type(
    await screen.findByRole("textbox", { name: "Text" }),
    "New evidence.",
  );
  await user.click(screen.getByRole("button", { name: "Prepare proposal" }));

  expect(
    await screen.findByRole("status", {
      name: "Ingestion reconciliation warning",
    }),
  ).toBeTruthy();
  expect(screen.getByRole("heading", { name: "Add source" })).toBeTruthy();
  expect(screen.getByTestId("location").textContent).toBe("/ingest");
  expect(
    screen
      .getByRole("link", { name: "Review the proposal" })
      .getAttribute("href"),
  ).toBe(`/review/${pendingResult.review.review_id}`);
  expect(screen.getByText("Integrated browser notes")).toBeTruthy();
  expect(
    screen.queryByRole("heading", { name: "Review unavailable" }),
  ).toBeNull();
  expect(
    vi.mocked(fetch).mock.calls.filter(([url]) => url === "/api/v1/ingestions"),
  ).toHaveLength(1);
  expect(
    screen.getByRole("button", { name: "Prepare proposal" }),
  ).toHaveProperty("disabled", true);
});

test.each(["workspace", "review"] as const)(
  "does not navigate when the authoritative %s review identity differs",
  async (mismatch) => {
    const otherReview = {
      ...pendingResult.review,
      review_id: "b".repeat(32),
      summary: "A different pending proposal",
    };
    let workspaceCalls = 0;
    vi.mocked(fetch).mockImplementation((input) => {
      const path = String(input);
      if (path === "/api/v1/workspace") {
        workspaceCalls += 1;
        return Promise.resolve(
          workspaceCalls === 1
            ? jsonResponse(workspace)
            : jsonResponse({
                ...workspace,
                pending_review: {
                  review_id:
                    mismatch === "workspace"
                      ? otherReview.review_id
                      : pendingResult.review.review_id,
                  kind: pendingResult.review.kind,
                  status: pendingResult.review.status,
                  summary: pendingResult.review.summary,
                },
              }),
        );
      }
      if (path === "/api/v1/ingestions") {
        return Promise.resolve(jsonResponse(pendingResult));
      }
      if (path === "/api/v1/review") {
        return Promise.resolve(
          jsonResponse(
            mismatch === "review" ? otherReview : pendingResult.review,
          ),
        );
      }
      throw new Error(`Unexpected request: ${path}`);
    });
    const user = userEvent.setup();
    renderIngestion();

    await user.type(
      await screen.findByRole("textbox", { name: "Text" }),
      "New evidence.",
    );
    await user.click(screen.getByRole("button", { name: "Prepare proposal" }));

    expect(
      await screen.findByRole("status", {
        name: "Ingestion reconciliation warning",
      }),
    ).toBeTruthy();
    expect(screen.getByTestId("location").textContent).toBe("/ingest");
    expect(screen.getByText("Integrated browser notes")).toBeTruthy();
    expect(
      screen
        .getByRole("link", { name: "Review the proposal" })
        .getAttribute("href"),
    ).toBe(`/review/${pendingResult.review.review_id}`);
    expect(
      vi
        .mocked(fetch)
        .mock.calls.filter(([url]) => url === "/api/v1/ingestions"),
    ).toHaveLength(1);
  },
);

function pendingResponse() {
  let resolve!: (response: Response) => void;
  const promise = new Promise<Response>((done) => {
    resolve = done;
  });
  return { promise, resolve };
}

function servedFiles() {
  return vi
    .mocked(fetch)
    .mock.calls.filter(([url]) => url === "/api/v1/ingestions")
    .map(
      ([, init]) =>
        JSON.parse(String(init?.body)) as {
          source_name: string;
          content: string;
          model: string | null;
        },
    );
}

async function startQueue(files: File[]) {
  const user = userEvent.setup();
  renderIngestion();
  await user.click(await screen.findByRole("radio", { name: "Choose files" }));
  fireEvent.drop(screen.getByTestId("file-drop-target"), {
    dataTransfer: { files },
  });
  await user.type(
    screen.getByRole("textbox", { name: "Model (optional)" }),
    "test:model",
  );
  expect(servedFiles()).toEqual([]);
  await user.click(screen.getByRole("button", { name: "Start import" }));
  return user;
}

test("pausing a dropped queue defers even reading the next file, then resumes after a duplicate", async () => {
  const first = pendingResponse();
  const duplicate = { status: "duplicate", review: null };
  vi.mocked(fetch)
    .mockResolvedValueOnce(jsonResponse(workspace))
    .mockReturnValueOnce(first.promise)
    .mockResolvedValueOnce(jsonResponse(duplicate));
  const later = textFile("later.txt", "\uFEFFsecond\r\n");
  const user = await startQueue([textFile("first.md", "one"), later]);
  await waitFor(() => expect(servedFiles()).toHaveLength(1));
  await user.click(screen.getByRole("button", { name: "Pause" }));
  first.resolve(jsonResponse(duplicate));
  await screen.findByText("Duplicate");
  expect(later.arrayBuffer).not.toHaveBeenCalled();
  await user.click(screen.getByRole("button", { name: "Resume" }));
  await screen.findByText("Import complete");
  expect(servedFiles()).toEqual([
    { source_name: "first.md", content: "one", model: "test:model" },
    {
      source_name: "later.txt",
      content: "\uFEFFsecond\r\n",
      model: "test:model",
    },
  ]);
  await user.click(screen.getByRole("button", { name: "Clear queue" }));
  expect(await screen.findByRole("radio", { name: "Paste text" })).toBeTruthy();
});

test("stops at a failed file until retry or skip and never submits invalid UTF-8", async () => {
  vi.mocked(fetch)
    .mockResolvedValueOnce(jsonResponse(workspace))
    .mockRejectedValueOnce(new Error("private diagnostic"))
    .mockResolvedValueOnce(jsonResponse(workspace))
    .mockResolvedValueOnce(jsonResponse({ status: "duplicate", review: null }))
    .mockResolvedValueOnce(jsonResponse({ status: "duplicate", review: null }));
  const user = await startQueue([
    textFile("first.md", "one"),
    byteFile("bad.txt", new Uint8Array([0xff])),
    textFile("last.md", "end"),
  ]);
  await screen.findByRole("alert");
  expect(screen.queryByText("private diagnostic")).toBeNull();
  expect(servedFiles()).toHaveLength(1);
  await user.click(screen.getByRole("button", { name: "Retry" }));
  await screen.findByText(/not valid UTF-8/);
  expect(servedFiles().map((f) => f.source_name)).toEqual([
    "first.md",
    "first.md",
  ]);
  await user.click(screen.getByRole("button", { name: "Skip" }));
  await screen.findByText("Import complete");
  expect(screen.getByText("Skipped")).toBeTruthy();
  expect(servedFiles().map((f) => f.source_name)).toEqual([
    "first.md",
    "first.md",
    "last.md",
  ]);
});

test("cancelling while a request is running keeps its result and never sends the rest", async () => {
  const first = pendingResponse();
  vi.mocked(fetch)
    .mockResolvedValueOnce(jsonResponse(workspace))
    .mockReturnValueOnce(first.promise);
  const user = await startQueue([
    textFile("first.md", "first"),
    textFile("second.txt", "second"),
  ]);
  await waitFor(() => expect(servedFiles()).toHaveLength(1));
  await user.click(screen.getByRole("button", { name: "Cancel remaining" }));
  first.resolve(jsonResponse({ status: "duplicate", review: null }));
  await screen.findByText("Duplicate");
  expect(screen.getByText("Cancelled")).toBeTruthy();
  expect(servedFiles()).toHaveLength(1);
});

test("a missing prepared review cannot silently advance the queue or count as an import", async () => {
  vi.mocked(fetch).mockImplementation(async (url) => {
    if (url === "/api/v1/workspace") return jsonResponse(workspace);
    if (url === "/api/v1/review") return jsonResponse(null);
    if (url === "/api/v1/ingestions") return jsonResponse(pendingResult);
    throw new Error("unexpected request");
  });
  const user = await startQueue([
    textFile("one.txt", "first"),
    textFile("two.txt", "second"),
  ]);
  await user.click(
    await screen.findByRole("button", { name: "Check review status" }),
  );
  await screen.findByText("Resolved elsewhere");
  expect(screen.queryByText("Imported")).toBeNull();
  expect(screen.getByRole("button", { name: "Resume" })).toBeTruthy();
  expect(servedFiles()).toHaveLength(1);
});

test("does not start another file if review and workspace disagree after a decision", async () => {
  let prepared = false;
  let applied = false;
  let recovered = false;
  vi.mocked(fetch).mockImplementation(async (url) => {
    if (url === "/api/v1/workspace") {
      return jsonResponse({
        ...workspace,
        pending_review: prepared && !applied ? pendingResult.review : null,
      });
    }
    if (url === "/api/v1/ingestions") {
      prepared = true;
      return jsonResponse(pendingResult);
    }
    if (url === "/api/v1/review")
      return jsonResponse(recovered ? null : pendingResult.review);
    if (
      url ===
      "/api/v1/reviews/" + pendingResult.review.review_id + "/apply"
    ) {
      applied = true;
      return jsonResponse({
        review_id: pendingResult.review.review_id,
        status: "applied",
      });
    }
    throw new Error("unexpected request");
  });
  const second = textFile("later.txt", "later");
  const user = await startQueue([textFile("first.md", "first"), second]);
  await user.click(
    await screen.findByRole("button", { name: "Apply proposal" }),
  );
  await user.click(screen.getByRole("button", { name: "Apply" }));
  await screen.findByRole("status", { name: "Review reconciliation failed" });
  recovered = true;
  await user.click(screen.getByRole("link", { name: "Add source" }));
  await user.click(
    await screen.findByRole("button", { name: "Check review status" }),
  );
  await screen.findByText("Imported");
  expect(screen.getByRole("button", { name: "Resume" })).toBeTruthy();
  expect(second.arrayBuffer).not.toHaveBeenCalled();
  expect(servedFiles()).toHaveLength(1);
});

test("a late discard updates the queue while away without starting a file or redirecting", async () => {
  const discard = pendingResponse();
  const review = pendingResult.review;
  let prepared = false;
  let decided = false;
  let refreshed = false;
  vi.mocked(fetch).mockImplementation(async (url) => {
    if (url === "/api/v1/workspace")
      return jsonResponse({
        ...workspace,
        pending_review: prepared && !decided ? review : null,
      });
    if (url === "/api/v1/ingestions") {
      prepared = true;
      return jsonResponse(
        decided ? { status: "duplicate", review: null } : pendingResult,
      );
    }
    if (url === "/api/v1/review") {
      if (decided) refreshed = true;
      return jsonResponse(decided ? null : review);
    }
    if (url === "/api/v1/reviews/" + review.review_id + "/discard")
      return discard.promise;
    throw new Error("unexpected request");
  });
  const second = textFile("later.txt", "later");
  const user = await startQueue([textFile("first.md", "first"), second]);
  await user.click(
    await screen.findByRole("button", { name: "Discard proposal" }),
  );
  await user.click(screen.getByRole("button", { name: "Discard" }));
  await user.click(screen.getByRole("link", { name: "Ask" }));
  decided = true;
  discard.resolve(
    jsonResponse({ review_id: review.review_id, status: "discarded" }),
  );
  await waitFor(() => expect(refreshed).toBe(true));
  expect(screen.getByTestId("location").textContent).toBe("/ask");
  expect(second.arrayBuffer).not.toHaveBeenCalled();
  await user.click(screen.getByRole("link", { name: "Add source" }));
  await screen.findByText("Import complete");
  expect(screen.getByText("Discarded")).toBeTruthy();
  expect(servedFiles()).toHaveLength(2);
});

test("asks before an extracted text takes the place of a draft", async () => {
  vi.mocked(fetch).mockImplementation((url) =>
    Promise.resolve(
      jsonResponse(
        url === "/api/v1/workspace" ? workspace : { content: "Extracted." },
      ),
    ),
  );
  const user = userEvent.setup();
  renderIngestion();
  await user.type(
    await screen.findByRole("textbox", { name: "Text" }),
    "My draft",
  );

  async function extract() {
    await user.click(screen.getByRole("radio", { name: "PDF or web page" }));
    await user.click(screen.getByRole("radio", { name: "A public web page" }));
    await user.type(
      screen.getByRole("textbox", { name: "Web address" }),
      "https://example.org/article",
    );
    await user.click(screen.getByRole("button", { name: "Extract text" }));
    await user.click(
      await screen.findByRole("button", { name: "Use this text" }),
    );
  }
  const text = () =>
    (screen.getByRole("textbox", { name: "Text" }) as HTMLTextAreaElement)
      .value;

  await extract();
  await user.click(screen.getByRole("button", { name: "Cancel" }));
  await user.click(screen.getByRole("radio", { name: "Paste text" }));
  expect(text()).toBe("My draft");

  await extract();
  await user.click(screen.getByRole("button", { name: "Replace" }));
  expect(text()).toBe("Extracted.");
  expect(servedFiles()).toEqual([]);
});
