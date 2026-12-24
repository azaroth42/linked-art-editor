/**
 * The editor's live connection to a record's draft (Phase 1, Step 1.17; ADR-0027).
 *
 * A {@link RecordSession} owns one `Y.Doc` for one **draft epoch** of one record: the
 * `WebsocketProvider` to `/ws/rooms/{id}?epoch=<n>` (`crdt-ws`; the epoch is mandatory and the
 * server closes any other with `4409 stale-epoch`), the presence `Awareness`, a `Y.UndoManager`
 * that tracks only this client's own transactions, and a `y-indexeddb` copy of the document.
 *
 * - A document never moves to another epoch: a new epoch means a new session with an empty
 *   `Y.Doc`, so two hydrations are never merged (R2). The IndexedDB store is named after the
 *   record **and** the epoch for the same reason; a stale session's edits stay in its store.
 * - `BroadcastChannel` sync between tabs is off: it bypasses the server and its epoch guard.
 * - Close codes 4400–4499 are final (y-websocket stops); `closeCode` reports them. `1011` and
 *   `1012` make y-websocket reconnect with the same epoch.
 * - `4422 unprojectable-update` (issue #215, ADR-0047): the server refused an update from this
 *   client because the draft would no longer project to JSON-LD. Nothing of it was saved, but
 *   this document (and its IndexedDB copy) already contains it, and a reload would send it
 *   again. So the session at once deletes the epoch's IndexedDB store
 *   ({@link RecordSession.whenLocalCopyDiscarded}); the editor then reloads into a new, empty
 *   `Y.Doc` synced from the server. Edits the server had not received are lost. The server also
 *   closes with 4422 (reason `incomplete-update`) when this client's sync step 2 does not
 *   integrate: the document holds changes it cannot complete, and the same reset is the cure.
 * - `4100 resync` (#215 review): an update sent after the sync step 2 depended on something the
 *   server does not have; y-websocket reconnects and the next step 2 carries it. Nothing to do.
 * - Local edits are made with {@link RecordSession.localOrigin} (pass it as the `origin` of the
 *   `paths.ts` operations, or use `transact`); undo never reverts a co-editor's change.
 * - Maintenance mode (Step 2.17): the server drops this client's updates and says so once with
 *   the typed message {@link MESSAGE_SYSTEM} `{"type": "maintenance"}`; `editsPaused` is then
 *   true. The edits stay in this document; when maintenance ends the server closes with `4100`
 *   and the reconnect's sync step 2 carries them, after which `editsPaused` is false again.
 * - Yjs updates have no acknowledgement. {@link RecordSession.whenSaved} asks for one: `crdt-ws`
 *   handles the frames of a socket in order and saves an update before it reads the next frame,
 *   so its answer to a sync step 1 means that every edit sent before it is saved (issue #326).
 */
import * as decoding from "lib0/decoding";
import * as encoding from "lib0/encoding";
import { useEffect, useState, useSyncExternalStore } from "react";
import { IndexeddbPersistence } from "y-indexeddb";
import { Awareness } from "y-protocols/awareness";
import { messageYjsSyncStep2, writeSyncStep1 } from "y-protocols/sync";
import { messageSync, WebsocketProvider } from "y-websocket";
import * as Y from "yjs";

import { recordMap } from "./project.ts";

/** Close code: the draft was published, discarded or reverted (another epoch is current). */
export const CLOSE_STALE_EPOCH = 4409;

/** Close code: the server refused an update from this client (it would leave the draft
 * unprojectable); this client's document has diverged and its local copy is discarded. */
export const CLOSE_UNPROJECTABLE_UPDATE = 4422;

/**
 * Close code of a stored draft that the server cannot read (`unreadable-draft`, issue #345). Only
 * discarding the draft helps, so the editor keeps "Discard draft" enabled.
 */
export const CLOSE_UNREADABLE_DRAFT = 4423;

/** How long {@link RecordSession.whenSaved} waits for the server, in milliseconds. */
export const SAVE_TIMEOUT_MS = 10_000;

/** The server has not confirmed that it saved this client's edits: disconnected, or too slow. */
export class EditsNotSavedError extends Error {
  override name = "EditsNotSavedError";
}

/** Message type of `crdt-ws`'s typed JSON messages in a room (`lae.crdt.protocol`). */
export const MESSAGE_SYSTEM = 100;

/** The JSON of a {@link MESSAGE_SYSTEM} frame, or `null` when it is not an object with a type. */
export function parseSystemMessage(text: string): { type: string } | null {
  try {
    const value: unknown = JSON.parse(text);
    if (
      typeof value === "object" &&
      value !== null &&
      typeof (value as { type?: unknown }).type === "string"
    ) {
      return value as { type: string };
    }
  } catch {
    // not JSON: ignored
  }
  return null;
}

/** The local copy of a draft epoch's document: y-indexeddb's `IndexeddbPersistence`. */
export interface LocalCopy {
  /** Stop persisting and delete the store. */
  clearData(): Promise<void>;
  /** Stop persisting; the store stays. */
  destroy(): Promise<void>;
}

/** Who this client is, published as presence (the server stamps the authoritative values). */
export interface RecordDocUser {
  id: string;
  displayName: string;
}

/** Another client in the room. */
export interface Peer {
  clientId: number;
  userId: string | null;
  displayName: string | null;
  kind: string | null;
  readOnly: boolean;
}

/** What a session reports; a new object whenever anything in it changes. */
export interface RecordSessionState {
  connected: boolean;
  synced: boolean;
  /** The final close code (4400–4499) when the server ended the session, else `null`. */
  closeCode: number | null;
  peers: Peer[];
  /** The server lists this user as read-only (no `edit_draft`): edits are dropped. */
  readOnly: boolean;
  /** Maintenance mode: the server dropped this client's edits (kept here, sent afterwards). */
  editsPaused: boolean;
  canUndo: boolean;
  canRedo: boolean;
}

export interface RecordSessionOptions {
  recordId: string;
  epoch: number;
  user: RecordDocUser;
  /** WebSocket base URL of the rooms; default {@link roomsUrl}. */
  serverUrl?: string;
  /** Keep the document in IndexedDB (default: when the browser has IndexedDB). */
  persist?: boolean;
  /** Tests: a WebSocket implementation. */
  WebSocketPolyfill?: typeof WebSocket;
  /** Tests: the local copy instead of `IndexeddbPersistence` (persists by default when given). */
  createPersistence?: (name: string, doc: Y.Doc) => LocalCopy;
}

/** `ws(s)://<host>/ws/rooms` of the page's origin (the Vite proxy sends `/ws/` to `crdt-ws`). */
export function roomsUrl(location: Pick<Location, "protocol" | "host"> = globalThis.location) {
  return `${location.protocol === "https:" ? "wss:" : "ws:"}//${location.host}/ws/rooms`;
}

/** The IndexedDB store of one draft epoch of one record. */
export function draftStoreName(recordId: string, epoch: number): string {
  return `lae-draft:${recordId}:${String(epoch)}`;
}

/** An undo manager over the record that tracks only transactions made with `localOrigin`. */
export function createScopedUndoManager(doc: Y.Doc, localOrigin: object): Y.UndoManager {
  return new Y.UndoManager(recordMap(doc), { trackedOrigins: new Set([localOrigin]) });
}

function text(value: unknown): string | null {
  return typeof value === "string" ? value : null;
}

/** Every other client's presence; the server's own state (`kind: "server"`) is not a peer. */
export function presencePeers(awareness: Awareness): Peer[] {
  const peers: Peer[] = [];
  for (const [clientId, state] of awareness.getStates()) {
    if (clientId === awareness.clientID || state.kind === "server") {
      continue;
    }
    peers.push({
      clientId,
      userId: text(state.user_id),
      displayName: text(state.display_name),
      kind: text(state.kind),
      readOnly: state.read_only === true,
    });
  }
  return peers.sort((a, b) => a.clientId - b.clientId);
}

function serverReadOnly(awareness: Awareness, userId: string): boolean {
  for (const state of awareness.getStates().values()) {
    if (state.kind === "server" && Array.isArray(state.read_only)) {
      return (state.read_only as unknown[]).includes(userId);
    }
  }
  return false;
}

/** One record, one epoch: the document and everything attached to it. */
export class RecordSession {
  readonly doc: Y.Doc;
  readonly awareness: Awareness;
  readonly provider: WebsocketProvider;
  readonly persistence: LocalCopy | null;
  readonly undoManager: Y.UndoManager;
  /** Origin of this client's own edits; the only origin the undo manager tracks. */
  readonly localOrigin: object;
  private state: RecordSessionState = {
    connected: false,
    synced: false,
    closeCode: null,
    peers: [],
    readOnly: false,
    editsPaused: false,
    canUndo: false,
    canRedo: false,
  };
  private readonly listeners = new Set<() => void>();
  private readonly userId: string;
  private localCopyDiscarded: Promise<void> | null = null;
  /** Callers of `whenSaved`, in the order of the sync step 1 each has sent. */
  private saveWaiters: { resolve: () => void; reject: (error: unknown) => void }[] = [];
  private readonly discardWaiters: { resolve: () => void; reject: (error: unknown) => void }[] = [];

  constructor(options: RecordSessionOptions) {
    this.userId = options.user.id;
    this.doc = new Y.Doc();
    this.localOrigin = Object.freeze({ recordSession: options.recordId });
    const createPersistence =
      options.createPersistence ??
      ((name: string, doc: Y.Doc): LocalCopy => new IndexeddbPersistence(name, doc));
    const persist =
      options.persist ??
      (options.createPersistence !== undefined || typeof indexedDB !== "undefined");
    this.persistence = persist
      ? createPersistence(draftStoreName(options.recordId, options.epoch), this.doc)
      : null;
    this.awareness = new Awareness(this.doc);
    this.awareness.setLocalState({
      user_id: options.user.id,
      display_name: options.user.displayName,
      kind: "human",
    });
    this.undoManager = createScopedUndoManager(this.doc, this.localOrigin);
    this.provider = new WebsocketProvider(
      options.serverUrl ?? roomsUrl(),
      options.recordId,
      this.doc,
      {
        awareness: this.awareness,
        params: { epoch: String(options.epoch) },
        disableBc: true,
        ...(options.WebSocketPolyfill ? { WebSocketPolyfill: options.WebSocketPolyfill } : {}),
      },
    );
    this.provider.on("status", ({ status }) => this.update({ connected: status === "connected" }));
    this.provider.on("sync", (synced: boolean) =>
      // A new sync step 2 carried the paused edits (or maintenance was over before any).
      this.update(synced ? { synced, editsPaused: false } : { synced }),
    );
    this.provider.messageHandlers[MESSAGE_SYSTEM] = (_encoder, decoder) => {
      if (parseSystemMessage(decoding.readVarString(decoder))?.type === "maintenance") {
        this.update({ editsPaused: true });
      }
    };
    const readSync = this.provider.messageHandlers[messageSync];
    this.provider.messageHandlers[messageSync] = (encoder, decoder, ...rest) => {
      const answer = decoding.peekVarUint(decoder) === messageYjsSyncStep2;
      readSync?.(encoder, decoder, ...rest);
      if (answer) {
        this.saveWaiters.shift()?.resolve(); // none for the answer that ends the first sync
      }
    };
    this.provider.on("connection-close", this.failSaveWaiters);
    this.provider.on("closed", ({ code }) => {
      if (code === CLOSE_UNPROJECTABLE_UPDATE) {
        this.discardLocalCopy();
      }
      this.update({ closeCode: code });
    });
    this.awareness.on("change", this.onPresence);
    for (const event of ["stack-item-added", "stack-item-popped", "stack-cleared"] as const) {
      this.undoManager.on(event, this.onUndoStack);
    }
  }

  private readonly onPresence = () => {
    this.update({
      peers: presencePeers(this.awareness),
      readOnly: serverReadOnly(this.awareness, this.userId),
    });
  };

  private readonly onUndoStack = () => {
    this.update({ canUndo: this.undoManager.canUndo(), canRedo: this.undoManager.canRedo() });
  };

  private update(change: Partial<RecordSessionState>): void {
    const changed = (Object.keys(change) as (keyof RecordSessionState)[]).some(
      (key) => JSON.stringify(change[key]) !== JSON.stringify(this.state[key]),
    );
    if (changed) {
      this.state = { ...this.state, ...change };
      for (const listener of this.listeners) {
        listener();
      }
    }
  }

  readonly subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  readonly getState = (): RecordSessionState => this.state;

  /** Delete the epoch's IndexedDB store, once: it holds the update the server refused. */
  private discardLocalCopy(): void {
    if (this.localCopyDiscarded !== null) {
      return;
    }
    this.localCopyDiscarded = this.persistence?.clearData() ?? Promise.resolve();
    this.localCopyDiscarded.catch((error: unknown) => {
      console.warn("could not discard the local copy of the draft", error);
    });
    for (const waiter of this.discardWaiters.splice(0)) {
      this.localCopyDiscarded.then(waiter.resolve, waiter.reject);
    }
  }

  /**
   * Resolves when the local copy has been discarded after a 4422 close (at once if this
   * session keeps no local copy); stays pending until then.
   */
  whenLocalCopyDiscarded(): Promise<void> {
    if (this.persistence === null) {
      return Promise.resolve();
    }
    if (this.localCopyDiscarded !== null) {
      return this.localCopyDiscarded;
    }
    return new Promise((resolve, reject) => this.discardWaiters.push({ resolve, reject }));
  }

  private readonly failSaveWaiters = (): void => {
    for (const waiter of this.saveWaiters.splice(0)) {
      waiter.reject(new EditsNotSavedError("the connection was closed"));
    }
  };

  /**
   * Resolves when the server has saved every edit made here before the call, so that what the
   * API reads next (validate, diff, publish) contains them. Rejects with
   * {@link EditsNotSavedError} when there is no synced connection, when it closes first, or
   * after {@link SAVE_TIMEOUT_MS}.
   */
  whenSaved(): Promise<void> {
    const socket = this.provider.ws;
    if (!this.provider.synced || socket === null) {
      return Promise.reject(new EditsNotSavedError("not connected"));
    }
    return new Promise((resolve, reject) => {
      // A waiter that timed out stays in the queue: its answer may still come, and must not be
      // taken for the answer to a later call.
      const timer = setTimeout(
        () => reject(new EditsNotSavedError("no answer from the server")),
        SAVE_TIMEOUT_MS,
      );
      this.saveWaiters.push({
        resolve: () => {
          clearTimeout(timer);
          resolve();
        },
        reject: (error) => {
          clearTimeout(timer);
          reject(error);
        },
      });
      const encoder = encoding.createEncoder();
      encoding.writeVarUint(encoder, messageSync);
      writeSyncStep1(encoder, this.doc);
      socket.send(encoding.toUint8Array(encoder));
    });
  }

  /** Run `fn` as one transaction of this client (tracked by undo). */
  transact<T>(fn: () => T): T {
    return this.doc.transact(fn, this.localOrigin);
  }

  readonly undo = (): void => {
    this.undoManager.undo();
  };

  readonly redo = (): void => {
    this.undoManager.redo();
  };

  destroy(): void {
    this.listeners.clear();
    this.awareness.off("change", this.onPresence);
    this.undoManager.destroy();
    this.provider.destroy();
    this.failSaveWaiters();
    this.awareness.destroy();
    void this.persistence?.destroy();
    this.doc.destroy();
  }
}

export interface UseRecordDocOptions extends Omit<RecordSessionOptions, "epoch" | "user"> {
  /** The draft epoch from `POST /api/records` or `GET /api/records/{id}`; `null` = not yet. */
  epoch: number | null;
  user: RecordDocUser | null;
}

export interface RecordDoc extends RecordSessionState {
  doc: Y.Doc | null;
  provider: WebsocketProvider | null;
  session: RecordSession | null;
  undo: () => void;
  redo: () => void;
}

const CLOSED: RecordSessionState = {
  connected: false,
  synced: false,
  closeCode: null,
  peers: [],
  readOnly: false,
  editsPaused: false,
  canUndo: false,
  canRedo: false,
};
const noSubscribe = () => () => undefined;
const closedState = () => CLOSED;
const nothing = () => undefined;

/**
 * Open the record's draft for editing: `{doc, provider, undo, redo, connected, peers}` and the
 * rest of {@link RecordSessionState}. Nothing connects until `epoch` and `user` are known; a
 * change of record or epoch closes the session and opens a new one with a new document.
 */
export function useRecordDoc(options: UseRecordDocOptions): RecordDoc {
  const { recordId, epoch, user, serverUrl, persist, WebSocketPolyfill, createPersistence } =
    options;
  const userId = user?.id ?? null;
  const displayName = user?.displayName ?? null;
  const [session, setSession] = useState<RecordSession | null>(null);

  useEffect(() => {
    if (epoch === null || userId === null || displayName === null) {
      return undefined;
    }
    const opened = new RecordSession({
      recordId,
      epoch,
      user: { id: userId, displayName },
      serverUrl,
      persist,
      WebSocketPolyfill,
      createPersistence,
    });
    setSession(opened);
    return () => {
      setSession(null);
      opened.destroy();
    };
  }, [
    recordId,
    epoch,
    userId,
    displayName,
    serverUrl,
    persist,
    WebSocketPolyfill,
    createPersistence,
  ]);

  const state = useSyncExternalStore(
    session?.subscribe ?? noSubscribe,
    session?.getState ?? closedState,
  );
  return {
    ...state,
    doc: session?.doc ?? null,
    provider: session?.provider ?? null,
    session,
    undo: session?.undo ?? nothing,
    redo: session?.redo ?? nothing,
  };
}
