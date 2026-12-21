// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test, vi } from "vitest";

import { MarkdownContent } from "./MarkdownContent";

const parsed = vi.hoisted(() => vi.fn());

vi.mock("react-markdown", async (importOriginal) => {
  const original = await importOriginal<typeof import("react-markdown")>();
  return {
    ...original,
    default: (props: Parameters<typeof original.default>[0]) => {
      parsed(props.children);
      return original.default(props);
    },
  };
});

beforeEach(() => parsed.mockClear());

test("keeps a focused link when its surroundings render again", () => {
  const page = () => (
    <MarkdownContent
      markdown="A claim [1] and a [guide](guide.pdf)."
      cited={[1]}
      targets={new Map([["guide.pdf", "guide.pdf"]])}
    />
  );
  const { rerender } = render(page());
  const link = screen.getByRole("link", { name: "guide" });
  link.focus();

  rerender(page());

  expect(screen.getByRole("link", { name: "guide" })).toBe(link);
  expect(document.activeElement).toBe(link);
  expect(parsed).toHaveBeenCalledTimes(1);
});

test("parses again when the text or its citations change", () => {
  const { rerender } = render(<MarkdownContent markdown="Claim [1]." />);
  expect(screen.queryByRole("link")).toBeNull();

  rerender(<MarkdownContent markdown="Claim [1]." cited={[1]} />);
  expect(screen.getByRole("link", { name: "Citation 1" })).toBeTruthy();

  rerender(<MarkdownContent markdown="Another claim." cited={[1]} />);
  expect(screen.getByText("Another claim.")).toBeTruthy();
  expect(parsed).toHaveBeenCalledTimes(3);
});

test("follows a link and a citation with the handlers of the last render", async () => {
  const user = userEvent.setup();
  const outdated = vi.fn();
  const follow = vi.fn();
  const trace = vi.fn();
  const page = (
    onFollow: (id: string) => void,
    onCitation: (label: string) => void,
    target: string,
  ) => (
    <MarkdownContent
      markdown="A claim [1] and [agents](/topics/agents.md)."
      cited={[1]}
      onFollow={onFollow}
      onCitation={onCitation}
      targets={new Map([["/topics/agents.md", target]])}
    />
  );
  const { rerender } = render(page(outdated, outdated, "topics/old"));

  rerender(page(follow, trace, "topics/agents"));
  await user.click(screen.getByRole("button", { name: "agents" }));
  await user.click(screen.getByRole("button", { name: "Trace citation 1" }));

  expect(outdated).not.toHaveBeenCalled();
  expect(follow).toHaveBeenCalledExactlyOnceWith("topics/agents");
  expect(trace).toHaveBeenCalledExactlyOnceWith("1");
});
