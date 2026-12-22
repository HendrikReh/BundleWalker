// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

export const MAX_SOURCE_NAME_CHARACTERS = 255;
export const MAX_SOURCE_CHARACTERS = 1_000_000;
const MAX_SOURCE_BYTES = 4_000_000;

/** Keep the original UTF-8 bytes, including a leading BOM, when sending JSON text. */
export async function readSourceFile(
  file: File,
): Promise<{ content: string } | { error: string }> {
  const invalid = validateFileBeforeRead(file);
  if (invalid) return { error: invalid };
  let bytes: ArrayBuffer;
  try {
    bytes = await file.arrayBuffer();
  } catch {
    return { error: "The selected file could not be read." };
  }
  let content: string;
  try {
    content = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(
      bytes,
    );
  } catch {
    return { error: "The selected file is not valid UTF-8." };
  }
  const error = validateSource(file.name, content);
  return error ? { error } : { content };
}

function validateFileBeforeRead(file: File): string | null {
  const nameError = validateSourceName(file.name);
  if (nameError !== null) return nameError;
  if (file.size > MAX_SOURCE_BYTES) {
    return "The selected file is larger than 4,000,000 bytes.";
  }
  return null;
}

export function validateSource(
  sourceName: string,
  content: string,
): string | null {
  const nameError = validateSourceName(sourceName);
  if (nameError !== null) return nameError;
  if (content.trim().length === 0) return "The text is empty.";
  if (content.length > MAX_SOURCE_CHARACTERS) {
    return "The text is longer than 1,000,000 characters.";
  }
  if (new TextEncoder().encode(content).byteLength > MAX_SOURCE_BYTES) {
    return "The text is larger than 4,000,000 bytes.";
  }
  return null;
}

function validateSourceName(sourceName: string): string | null {
  if (
    sourceName.length === 0 ||
    sourceName.length > MAX_SOURCE_NAME_CHARACTERS ||
    sourceName === "." ||
    sourceName === ".." ||
    sourceName.includes("/") ||
    sourceName.includes("\\") ||
    sourceName.includes(":") ||
    /[\u0000-\u001f\u007f-\u009f]/u.test(sourceName)
  ) {
    return "Use a simple file name without slashes or colons.";
  }
  const suffix = sourceName.endsWith(".md")
    ? ".md"
    : sourceName.endsWith(".txt")
      ? ".txt"
      : null;
  if (suffix === null) return "The file name must end in .md or .txt.";
  if (sourceName.slice(0, -suffix.length).trim().length === 0) {
    return "The file name needs a name before its ending.";
  }
  return null;
}
