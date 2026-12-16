// Copyright (C) 2026 Hendrik Reh
// SPDX-License-Identifier: LicenseRef-BundleWalker-NC-1.0

/** Tells whether a value has the type that it should have. */
export type Check<T> = (value: unknown) => value is T;

export const isString: Check<string> = (value) => typeof value === "string";

export const isNumber: Check<number> = (value): value is number =>
  Number.isFinite(value);

export const isBoolean: Check<boolean> = (value) => typeof value === "boolean";

export const isNull: Check<null> = (value) => value === null;

export function oneOf<const T extends string>(
  ...texts: readonly T[]
): Check<T> {
  return (value): value is T => texts.some((text) => text === value);
}

export function anyOf<T extends readonly unknown[]>(
  ...checks: { readonly [K in keyof T]: Check<T[K]> }
): Check<T[number]> {
  return (value): value is T[number] => checks.some((check) => check(value));
}

export function arrayOf<T>(isItem: Check<T>): Check<readonly T[]> {
  return (value): value is readonly T[] =>
    Array.isArray(value) && value.every((item) => isItem(item));
}

export function recordOf<T>(
  isEntry: Check<T>,
): Check<Readonly<Record<string, T>>> {
  return (value): value is Readonly<Record<string, T>> =>
    isObject(value) && Object.values(value).every((entry) => isEntry(entry));
}

export function objectOf<T extends object>(fields: {
  readonly [K in keyof T]-?: Check<T[K]>;
}): Check<T> {
  const checks = Object.entries<Check<unknown>>(fields);
  return (value): value is T =>
    isObject(value) && checks.every(([name, check]) => check(value[name]));
}

function isObject(value: unknown): value is Readonly<Record<string, unknown>> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}
