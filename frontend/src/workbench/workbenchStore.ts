/**
 * The Entity Workbench's lists, kept in `localStorage` per signed-in user: the pinned tray
 * (`lae.workbench.pinned.<user id>`), the records recently opened in the editor
 * (`lae.workbench.recent.<user id>`, newest first, at most {@link RECENT_LIMIT}), and whether the
 * panel is open. Every component that reads a list re-renders when it changes, in this tab or
 * another one (`storage` events).
 */
import { useCallback, useMemo, useSyncExternalStore } from "react";

import { readEntity, type WorkbenchEntity } from "./refPayload.ts";

/** Most records the Recent tab keeps. */
export const RECENT_LIMIT = 20;

export type WorkbenchList = "pinned" | "recent";

/** The `localStorage` key of `list` for `userId`. */
export function storageKey(list: WorkbenchList | "open", userId: string): string {
  return `lae.workbench.${list}.${userId}`;
}

const listeners = new Set<() => void>();

function notify(): void {
  for (const listener of listeners) {
    listener();
  }
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  globalThis.addEventListener("storage", listener);
  return () => {
    listeners.delete(listener);
    globalThis.removeEventListener("storage", listener);
  };
}

function read(key: string): string | null {
  try {
    return globalThis.localStorage.getItem(key);
  } catch {
    return null;
  }
}

function write(key: string, value: string): void {
  try {
    globalThis.localStorage.setItem(key, value);
  } catch {
    // Storage full or disabled: the list lasts for this page only.
  }
  notify();
}

/** The entities stored under `raw` (anything unreadable is skipped). */
export function parseList(raw: string | null): WorkbenchEntity[] {
  if (raw === null) {
    return [];
  }
  try {
    const value: unknown = JSON.parse(raw);
    return Array.isArray(value)
      ? value.map(readEntity).filter((entity): entity is WorkbenchEntity => entity !== null)
      : [];
  } catch {
    return [];
  }
}

/** `entity` first, then `list` without it, at most `limit` long. */
export function withFirst(
  list: readonly WorkbenchEntity[],
  entity: WorkbenchEntity,
  limit = Infinity,
): WorkbenchEntity[] {
  return [entity, ...list.filter((item) => item.id !== entity.id)].slice(0, limit);
}

function useStored(key: string | null): string | null {
  return useSyncExternalStore(subscribe, () => (key === null ? null : read(key)));
}

/** One list of `userId` (`null`: nobody signed in, an empty list that ignores changes). */
export function useWorkbenchList(list: WorkbenchList, userId: string | null) {
  const key = userId === null ? null : storageKey(list, userId);
  const raw = useStored(key);
  const items = useMemo(() => parseList(raw), [raw]);
  const save = useCallback(
    (next: WorkbenchEntity[]) => {
      if (key !== null) {
        write(key, JSON.stringify(next));
      }
    },
    [key],
  );
  return { items, save };
}

/** The pinned tray: its items, whether an URI is pinned, and pin / unpin. */
export function usePinned(userId: string | null) {
  const { items, save } = useWorkbenchList("pinned", userId);
  const pinned = useMemo(() => new Set(items.map((item) => item.id)), [items]);
  const pin = useCallback(
    (entity: WorkbenchEntity) => {
      if (!items.some((item) => item.id === entity.id)) {
        save([...items, entity]);
      }
    },
    [items, save],
  );
  const unpin = useCallback(
    (id: string) => save(items.filter((item) => item.id !== id)),
    [items, save],
  );
  return { items, pinned, pin, unpin };
}

/** Put `entity` first in the Recent list of `userId` (a record opened in the editor). */
export function rememberRecent(userId: string, entity: WorkbenchEntity): void {
  const key = storageKey("recent", userId);
  write(key, JSON.stringify(withFirst(parseList(read(key)), entity, RECENT_LIMIT)));
}

/** Whether the panel is open for `userId` (closed until opened), and a setter that persists. */
export function useWorkbenchOpen(userId: string | null): [boolean, (open: boolean) => void] {
  const key = userId === null ? null : storageKey("open", userId);
  const open = useStored(key) === "true";
  const setOpen = useCallback(
    (next: boolean) => {
      if (key !== null) {
        write(key, next ? "true" : "false");
      }
    },
    [key],
  );
  return [open, setOpen];
}
