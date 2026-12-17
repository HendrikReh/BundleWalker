// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

import { useEffect, useRef, useState } from "react";
import { useMutation } from "@tanstack/react-query";
import type {
  ConventionsStyle,
  WebBookmark,
  WebCreateWorkspaceResponse,
} from "../../api/contracts";
import { apiClient } from "../../api/queries";
import { Icon } from "../../components/Icon";
import { RequestError } from "../../components/RequestError";
import { useChangeBookmarks, useCreateWorkspace } from "./useBookmarks";

export type WorkspaceEditorTarget = WebBookmark | "add" | "create";

export function WorkspaceEditor({
  editor,
  open,
  close,
}: {
  readonly editor: WorkspaceEditorTarget;
  readonly open: (workspace: Promise<WebCreateWorkspaceResponse>) => void;
  readonly close: (message?: string) => void;
}) {
  const creating = editor === "create";
  const item = typeof editor === "string" ? null : editor;
  const dialog = useRef<HTMLDialogElement>(null);
  const create = useCreateWorkspace();
  const [style, setStyle] = useState<ConventionsStyle>("default");
  const [openAfter, setOpenAfter] = useState(true);
  const change = useChangeBookmarks();
  const [path, setPath] = useState(item?.path ?? "");
  const [name, setName] = useState(item?.name ?? "");
  const [favorite, setFavorite] = useState(item?.favorite ?? creating);
  const directory = useRef<HTMLInputElement>(null);
  const picker = useMutation({
    mutationFn: () => apiClient.pickDirectory(),
    retry: false,
    gcTime: 0,
    onSuccess: ({ path }) => {
      if (path !== null) setPath(path);
    },
    onSettled: () => directory.current?.focus(),
  });
  const saving = change.isPending || create.isPending;
  const busy = saving || picker.isPending;
  const label = name.trim();
  const validName =
    label && label !== "." && label !== ".." && !/[\\/]/.test(label);
  const validParent = path.startsWith("/") && !path.split("/").includes("..");
  const destination =
    validParent && validName ? `${path.replace(/\/+$/, "")}/${label}` : "";

  useEffect(() => {
    const element = dialog.current;
    element?.showModal();
    return () => element?.close();
  }, []);

  function save() {
    if (busy) return;
    picker.reset();
    if (creating) {
      if (!destination) return;
      const request = {
        parent: path,
        name: label,
        conventions_style: style,
        favorite,
      };
      const options = { onSuccess: () => close(`Created ${label}.`) };
      if (openAfter) open(create.mutateAsync(request, options));
      else create.mutate(request, options);
      return;
    }
    change.mutate(
      () =>
        item
          ? apiClient.editBookmark({ id: item.id, name: label, favorite })
          : apiClient.addBookmark({ path, name: label || null, favorite }),
      { onSuccess: () => close("Workspace saved.") },
    );
  }
  function forget(item: WebBookmark) {
    change.mutate(() => apiClient.removeBookmark({ id: item.id }), {
      onSuccess: () => close(`Removed ${item.name} from the list.`),
    });
  }

  return (
    <dialog
      className={
        creating ? "bookmark-editor create-workspace" : "bookmark-editor"
      }
      ref={dialog}
      aria-labelledby="editor-heading"
      onCancel={(event) => {
        event.preventDefault();
        if (!saving) close();
      }}
    >
      <form
        onSubmit={(event) => {
          event.preventDefault();
          save();
        }}
      >
        <h2 id="editor-heading">
          {creating
            ? "Create workspace"
            : item
              ? "Edit workspace bookmark"
              : "Add workspace"}
        </h2>
        {creating && (
          <label>
            Workspace name
            <input
              required
              maxLength={128}
              placeholder="My Research"
              value={name}
              readOnly={busy}
              aria-describedby={name && !validName ? "name-error" : undefined}
              aria-invalid={!!name && !validName}
              onChange={(event) => {
                setName(event.target.value);
                if (create.error) create.reset();
              }}
            />
            {name && !validName && (
              <small id="name-error" role="alert">
                Enter a single folder name without slashes.
              </small>
            )}
          </label>
        )}
        {item ? (
          <p>{item.path}</p>
        ) : (
          <div className="workspace-directory">
            <label htmlFor="workspace-directory">
              {creating ? "Parent folder" : "Workspace directory"}
            </label>
            <div className="directory-controls">
              <input
                ref={directory}
                id="workspace-directory"
                aria-describedby="directory-hint"
                aria-invalid={creating && !!path && !validParent}
                required
                maxLength={4096}
                placeholder={
                  creating ? "/path/to/parent" : "/path/to/workspace"
                }
                pattern="/.*"
                title="Enter an absolute directory path"
                readOnly={busy}
                value={path}
                onChange={(event) => {
                  setPath(event.target.value);
                  if (picker.error) picker.reset();
                  if (change.error) change.reset();
                  if (create.error) create.reset();
                }}
              />
              <button
                type="button"
                disabled={busy}
                onClick={() => {
                  change.reset();
                  create.reset();
                  picker.mutate();
                }}
              >
                <Icon name="folder" />
                Browse…
              </button>
            </div>
            <small id="directory-hint" role="status">
              {picker.isPending
                ? "Choose a folder in the desktop dialog or cancel to return."
                : !creating
                  ? "Choose the folder containing bundlewalker.toml or enter its full path."
                  : path && !validParent
                    ? "Use a full path starting with / and without .. segments."
                    : "Choose an existing folder or type its full path."}
            </small>
            {picker.error && <RequestError error={picker.error} />}
          </div>
        )}
        {creating ? (
          <TemplateSelector style={style} onChange={setStyle} disabled={busy} />
        ) : (
          <label>
            Display name
            <input
              required={!!item}
              maxLength={128}
              placeholder="Use the folder name"
              value={name}
              onChange={(event) => setName(event.target.value)}
            />
          </label>
        )}
        {creating && (
          <div className="workspace-destination" id="workspace-destination">
            <small>Workspace folder</small>
            {destination ? (
              <code dir="ltr">{destination}</code>
            ) : (
              <span>Enter a name and parent folder to see the path.</span>
            )}
          </div>
        )}
        <div className="workspace-options">
          <label className="favorite-option">
            <input
              type="checkbox"
              disabled={busy}
              checked={favorite}
              onChange={(event) => setFavorite(event.target.checked)}
            />{" "}
            Add to favorites
          </label>
          {creating && (
            <label className="favorite-option">
              <input
                type="checkbox"
                checked={openAfter}
                disabled={busy}
                onChange={(event) => setOpenAfter(event.target.checked)}
              />
              Open after creation
            </label>
          )}
        </div>
        {create.error && <RequestError error={create.error} />}
        {change.error && <RequestError error={change.error} />}
        <div className="workspace-actions">
          <button type="button" disabled={saving} onClick={() => close()}>
            Cancel
          </button>
          <button
            type="submit"
            className="button--primary"
            aria-describedby={creating ? "workspace-destination" : undefined}
            disabled={busy || (creating && !destination)}
          >
            {creating
              ? create.isPending
                ? "Creating…"
                : "Create workspace"
              : "Save workspace"}
          </button>
        </div>
        {item && (
          <div className="forget-workspace">
            <button
              type="button"
              className="link-button"
              disabled={change.isPending}
              onClick={() => forget(item)}
            >
              Remove from list
            </button>
            <small>All workspace files stay on disk.</small>
          </div>
        )}
      </form>
    </dialog>
  );
}

const templates: Record<
  ConventionsStyle,
  { title: string; description: string }
> = {
  default: {
    title: "General purpose (default)",
    description:
      "Organize facts, link related topics and note conflicting evidence.",
  },
  "personal-workbook": {
    title: "Personal workbook",
    description:
      "Keep observations, changing views and open questions together.",
  },
  "agent-context": {
    title: "Agent context",
    description:
      "Document tasks, permissions and recovery steps for an AI agent.",
  },
  "software-agent": {
    title: "Software agent",
    description:
      "Map a codebase and record commands, design decisions and tests.",
  },
  "research-agent": {
    title: "Research agent",
    description:
      "Compare sources, methods and limitations to plan further research.",
  },
};

function TemplateSelector({
  style,
  onChange,
  disabled,
}: {
  readonly style: ConventionsStyle;
  readonly onChange: (style: ConventionsStyle) => void;
  readonly disabled: boolean;
}) {
  return (
    <div className="workspace-template">
      <label htmlFor="workspace-template">Template</label>
      <select
        id="workspace-template"
        value={style}
        disabled={disabled}
        aria-describedby="template-description"
        onChange={(event) => onChange(event.target.value as ConventionsStyle)}
      >
        {Object.entries(templates).map(([id, preset]) => (
          <option key={id} value={id}>
            {preset.title}
          </option>
        ))}
      </select>
      <small id="template-description">{templates[style].description}</small>
    </div>
  );
}
