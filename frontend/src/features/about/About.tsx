// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import type { ReactNode } from "react";
import { useState } from "react";

import type { WebAboutResponse } from "../../api/contracts";
import { useAbout } from "../../api/queries";
import { Dialog } from "../../components/Dialog";
import { Icon } from "../../components/Icon";
import { RequestError } from "../../components/RequestError";

const REPOSITORY = "https://github.com/HendrikReh/BundleWalker";

/** The button in the header of every page, and the dialog that it opens. */
export function About() {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button
        type="button"
        className="about-button"
        aria-label="About BundleWalker"
        title="About BundleWalker"
        onClick={() => setOpen(true)}
      >
        <Icon name="info" />
      </button>
      {open ? <AboutDialog onClose={() => setOpen(false)} /> : null}
    </>
  );
}

function AboutDialog({ onClose }: { readonly onClose: () => void }) {
  const about = useAbout();
  const [notice, setNotice] = useState("");
  const facts = about.data;
  // The terms of this version, which may differ from those of the newest one.
  const terms = `${REPOSITORY}/blob/${facts?.version ? `v${facts.version}` : "master"}`;

  function copy(text: string) {
    navigator.clipboard.writeText(text).then(
      () => setNotice("Copied."),
      () => setNotice("Copying failed. Select the text instead."),
    );
  }

  return (
    <Dialog
      title="About BundleWalker"
      onClose={onClose}
      actions={
        <>
          <span className="about-notice" role="status">
            {notice}
          </span>
          {facts ? (
            <button type="button" onClick={() => copy(asText(facts))}>
              Copy details
            </button>
          ) : null}
          <button type="button" className="button--primary" onClick={onClose}>
            Close
          </button>
        </>
      }
    >
      {facts ? (
        <dl className="about-facts">
          {rows(facts).map(({ name, text, shown }) => (
            <div key={name}>
              <dt>{name}</dt>
              <dd>{shown ?? text}</dd>
            </div>
          ))}
        </dl>
      ) : about.error ? (
        <RequestError error={about.error} />
      ) : (
        <p>Loading…</p>
      )}
      <div className="about-terms">
        <p>Copyright © 2026 Hendrik Reh</p>
        <p>
          You may use, change and share BundleWalker for noncommercial purposes
          under the{" "}
          <OutsideLink href={`${terms}/LICENSE`}>
            BundleWalker Noncommercial License 1.0
          </OutsideLink>
          . The IBM Plex fonts, © 2017 IBM Corp., and{" "}
          <OutsideLink href={`${terms}/THIRD_PARTY_NOTICES.md`}>
            third-party software
          </OutsideLink>{" "}
          keep their own licenses.
        </p>
      </div>
    </Dialog>
  );
}

interface Row {
  readonly name: string;
  readonly text: string;
  /** What the dialog shows in place of the text. */
  readonly shown?: ReactNode;
}

function rows(facts: WebAboutResponse): readonly Row[] {
  const changes = facts.modified ? ", with local changes" : "";
  return [
    { name: "Version", text: facts.version ?? "Unknown" },
    facts.commit
      ? {
          name: "Commit",
          text: facts.commit + changes,
          shown: (
            <>
              <OutsideLink href={`${REPOSITORY}/commit/${facts.commit}`}>
                <code>{facts.commit.slice(0, 12)}</code>
              </OutsideLink>
              {changes}
            </>
          ),
        }
      : { name: "Commit", text: "Not recorded" },
    { name: "Python", text: facts.python_version },
    { name: "System", text: facts.platform },
    { name: "OKF version", text: facts.okf_version },
    { name: "Workspace format", text: String(facts.workspace_format) },
  ];
}

function asText(facts: WebAboutResponse): string {
  return rows(facts)
    .map(({ name, text }) => `${name}: ${text}`)
    .join("\n");
}

function OutsideLink({
  href,
  children,
}: {
  readonly href: string;
  readonly children: ReactNode;
}) {
  return (
    <a href={href} target="_blank" rel="noopener noreferrer">
      {children}
    </a>
  );
}
