import * as encoding from "lib0/encoding";
import { afterEach, describe, expect, it, vi } from "vitest";
import { writeSyncStep2, writeUpdate } from "y-protocols/sync";
import * as Y from "yjs";

import { hydrate } from "./hydrate.ts";
import { addReference, getPath, listEntries, setScalar, valueToJson } from "./paths.ts";
import { project } from "./project.ts";
import { syncDocs } from "./testing.ts";
import {
  CLOSE_STALE_EPOCH,
  CLOSE_UNPROJECTABLE_UPDATE,
  createScopedUndoManager,
  draftStoreName,
  EditsNotSavedError,
  MESSAGE_SYSTEM,
  parseSystemMessage,
  presencePeers,
  RecordSession,
  roomsUrl,
  SAVE_TIMEOUT_MS,
} from "./useRecordDoc.ts";

const URI = "https://example.org/id/0192f0c1-7b1e-7c3a-9d2e-5a1b2c3d4e5f";
const RECORD_ID = "0192f0c1-7b1e-7c3a-9d2e-5a1b2c3d4e5f";

function replicaOf(doc: Y.Doc): Y.Doc {
  const other = new Y.Doc();
  Y.applyUpdate(other, Y.encodeStateAsUpdate(doc));
  return other;
}

describe("scoped undo", () => {
  it("reverts only the local client's edits, never a co-editor's", () => {
    const a = hydrate({
      id: URI,
      type: "HumanMadeObject",
      identified_by: [{ type: "Name", content: "Night Scene" }],
    });
    const b = replicaOf(a);
    const originA = { client: "a" };
    const originB = { client: "b" };
    const undoA = createScopedUndoManager(a, originA);
    createScopedUndoManager(b, originB);

    setScalar(a, "identified_by.content", "Night Scene by Day", { origin: originA });
    undoA.stopCapturing();
    addReference(b, "classified_as", "http://vocab.getty.edu/aat/300033618", {
      type: "Type",
      origin: originB,
    });
    setScalar(b, "identified_by.content", "A Night Scene", { origin: originB });
    syncDocs([a, b]);
    expect(getPath(a, "identified_by.content").map(valueToJson)).toEqual(["A Night Scene by Day"]);

    // B's changes arrived through sync (another origin): A's undo stack holds only its own edit.
    expect(undoA.undoStack).toHaveLength(1);
    undoA.undo();
    syncDocs([a, b]);
    for (const doc of [a, b]) {
      expect(getPath(doc, "identified_by.content").map(valueToJson)).toEqual(["A Night Scene"]);
      expect(listEntries(doc, "classified_as")).toHaveLength(1);
    }
    expect(project(a)).toEqual(project(b));
    undoA.redo();
    syncDocs([a, b]);
    expect(getPath(b, "identified_by.content").map(valueToJson)).toEqual(["A Night Scene by Day"]);
  });

  it("does not track transactions without the local origin", () => {
    const doc = hydrate({ id: URI, type: "HumanMadeObject" });
    const undo = createScopedUndoManager(doc, {});
    setScalar(doc, "x_note", "untracked");
    expect(undo.canUndo()).toBe(false);
  });
});

/** A WebSocket that records what it was opened with and can be closed by the "server". */
class FakeSocket {
  static instances: FakeSocket[] = [];
  static readonly OPEN = 1;
  readonly OPEN = 1;
  readyState = 0;
  binaryType = "arraybuffer";
  onopen: (() => void) | null = null;
  onclose: ((event: { code: number; reason: string }) => void) | null = null;
  onmessage: ((event: { data: ArrayBuffer }) => void) | null = null;
  onerror: ((event: unknown) => void) | null = null;
  readonly url: string;

  constructor(url: string) {
    this.url = url;
    FakeSocket.instances.push(this);
  }

  readonly sent: Uint8Array[] = [];

  send(message: Uint8Array): void {
    this.sent.push(message);
  }

  close(): void {
    this.readyState = 3;
  }

  serverOpens(): void {
    this.readyState = 1;
    this.onopen?.();
  }

  serverCloses(code: number, reason: string): void {
    this.onclose?.({ code, reason });
  }

  serverSends(message: Uint8Array): void {
    const copy = new Uint8Array(message);
    this.onmessage?.({ data: copy.buffer });
  }
}

/** A `MESSAGE_SYSTEM` frame as `lae.crdt.protocol.encode_system_message` writes it. */
function systemFrame(message: unknown): Uint8Array {
  const encoder = encoding.createEncoder();
  encoding.writeVarUint(encoder, MESSAGE_SYSTEM);
  encoding.writeVarString(encoder, JSON.stringify(message));
  return encoding.toUint8Array(encoder);
}

describe("RecordSession", () => {
  const sessions: RecordSession[] = [];
  afterEach(() => {
    sessions.splice(0).forEach((session) => session.destroy());
    FakeSocket.instances = [];
  });

  function open(epoch = 3, localCopy?: ReturnType<typeof fakeLocalCopy>): RecordSession {
    const session = new RecordSession({
      recordId: RECORD_ID,
      epoch,
      user: { id: "user-1", displayName: "Ada" },
      serverUrl: "ws://example.test/ws/rooms",
      persist: localCopy !== undefined,
      WebSocketPolyfill: FakeSocket as unknown as typeof WebSocket,
      ...(localCopy ? { createPersistence: localCopy.create } : {}),
    });
    sessions.push(session);
    return session;
  }

  it("connects to the room with its epoch and publishes the user's presence", () => {
    const session = open();
    expect(FakeSocket.instances.map((s) => s.url)).toEqual([
      `ws://example.test/ws/rooms/${RECORD_ID}?epoch=3`,
    ]);
    expect(session.awareness.getLocalState()).toEqual({
      user_id: "user-1",
      display_name: "Ada",
      kind: "human",
    });
    FakeSocket.instances[0]?.serverOpens();
    expect(session.getState().connected).toBe(true);
  });

  it("reports 4409 as final and does not reconnect", async () => {
    const session = open();
    const socket = FakeSocket.instances[0] as FakeSocket;
    socket.serverOpens();
    socket.serverCloses(CLOSE_STALE_EPOCH, "stale-epoch");
    expect(session.getState()).toMatchObject({ connected: false, closeCode: CLOSE_STALE_EPOCH });
    await new Promise((resolve) => setTimeout(resolve, 300));
    expect(FakeSocket.instances).toHaveLength(1);
  });

  /** A local copy (in place of `IndexeddbPersistence`) whose calls are recorded. */
  function fakeLocalCopy() {
    const names: string[] = [];
    const clearData = vi.fn(() => Promise.resolve());
    const destroy = vi.fn(() => Promise.resolve());
    const create = (name: string) => {
      names.push(name);
      return { clearData, destroy };
    };
    return { names, clearData, destroy, create };
  }

  it("reports 4422 as final, discards the epoch's local copy and does not reconnect", async () => {
    const localCopy = fakeLocalCopy();
    const session = open(3, localCopy);
    expect(localCopy.names).toEqual([draftStoreName(RECORD_ID, 3)]);
    let discarded = false;
    const waiting = session.whenLocalCopyDiscarded().then(() => (discarded = true));
    await Promise.resolve();
    expect(discarded).toBe(false); // nothing to wait for before the refusal
    const socket = FakeSocket.instances[0] as FakeSocket;
    socket.serverOpens();
    socket.serverCloses(4422, "unprojectable-update"); // what crdt-ws sends (lae.crdt.rooms)
    expect(CLOSE_UNPROJECTABLE_UPDATE).toBe(4422);
    expect(session.getState()).toMatchObject({ connected: false, closeCode: 4422 });
    expect(localCopy.clearData).toHaveBeenCalledTimes(1);
    await waiting;
    await session.whenLocalCopyDiscarded();
    await new Promise((resolve) => setTimeout(resolve, 300));
    expect(FakeSocket.instances).toHaveLength(1);
    expect(localCopy.clearData).toHaveBeenCalledTimes(1);
    // Destroying the session afterwards only closes the (already cleared) binding again.
    sessions.splice(sessions.indexOf(session), 1);
    session.destroy();
    expect(localCopy.destroy).toHaveBeenCalledTimes(1);
    expect(localCopy.clearData).toHaveBeenCalledTimes(1);
  });

  it("keeps the local copy on 4409", async () => {
    const localCopy = fakeLocalCopy();
    const session = open(3, localCopy);
    const socket = FakeSocket.instances[0] as FakeSocket;
    socket.serverOpens();
    socket.serverCloses(CLOSE_STALE_EPOCH, "stale-epoch");
    expect(session.getState().closeCode).toBe(CLOSE_STALE_EPOCH);
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(localCopy.clearData).not.toHaveBeenCalled();
  });

  it("pauses on the typed maintenance message and resumes with the next sync", () => {
    const session = open();
    const socket = FakeSocket.instances[0] as FakeSocket;
    socket.serverOpens();
    expect(session.getState().editsPaused).toBe(false);
    socket.serverSends(systemFrame({ type: "something else" }));
    expect(session.getState().editsPaused).toBe(false);
    socket.serverSends(systemFrame({ type: "maintenance" }));
    expect(session.getState()).toMatchObject({ editsPaused: true, closeCode: null });
    // The end of maintenance: 4100 resync, a reconnect, and its sync step 2.
    socket.serverCloses(4100, "resync");
    session.provider.emit("sync", [true]);
    expect(session.getState().editsPaused).toBe(false);
  });

  it("ignores a system message that is not JSON with a type", () => {
    expect(parseSystemMessage("not json")).toBeNull();
    expect(parseSystemMessage("[1]")).toBeNull();
    expect(parseSystemMessage('{"type": 3}')).toBeNull();
    expect(parseSystemMessage('{"type": "maintenance"}')).toEqual({ type: "maintenance" });
  });

  it("has no local copy to wait for without persistence", async () => {
    const session = open();
    await expect(session.whenLocalCopyDiscarded()).resolves.toBeUndefined();
  });

  it("tracks local edits for undo and lists peers without the server's own state", () => {
    const session = open();
    session.transact(() => session.doc.getMap("record").set("x_note", "mine"));
    expect(session.getState().canUndo).toBe(true);
    session.undo();
    expect(session.doc.getMap("record").has("x_note")).toBe(false);
    expect(session.getState().canRedo).toBe(true);

    const remote = new Y.Doc();
    const states = session.awareness.states;
    states.set(remote.clientID, {
      user_id: "user-2",
      display_name: "Grace",
      kind: "human",
      read_only: false,
    });
    states.set(remote.clientID + 1, { kind: "server", draft_epoch: 3, read_only: ["user-1"] });
    expect(presencePeers(session.awareness)).toEqual([
      {
        clientId: remote.clientID,
        userId: "user-2",
        displayName: "Grace",
        kind: "human",
        readOnly: false,
      },
    ]);
  });

  /** A server's answer to sync step 1, and one of its document updates. */
  function syncFrame(write: (encoder: encoding.Encoder) => void): Uint8Array {
    const encoder = encoding.createEncoder();
    encoding.writeVarUint(encoder, 0);
    write(encoder);
    return encoding.toUint8Array(encoder);
  }
  const answer = () => syncFrame((encoder) => writeSyncStep2(encoder, new Y.Doc()));

  function openSynced(): { session: RecordSession; socket: FakeSocket } {
    const session = open();
    const socket = FakeSocket.instances.at(-1);
    if (socket === undefined) {
      throw new Error("no socket was opened");
    }
    socket.serverOpens();
    socket.serverSends(answer());
    expect(session.getState().synced).toBe(true);
    return { session, socket };
  }

  it("knows its edits are saved when the server answers a sync step 1 sent after them", async () => {
    const { session, socket } = openSynced();
    socket.sent.length = 0;
    setScalar(session.doc, "x_note", "last edit", { origin: session.localOrigin });
    let saved = 0;
    const first = session.whenSaved().then(() => (saved += 1));
    // The edit (sync update, 2) goes out before the question (sync step 1, 0).
    expect(socket.sent.map((frame) => [frame[0], frame[1]])).toEqual([
      [0, 2],
      [0, 0],
    ]);
    const second = session.whenSaved().then(() => (saved += 1));

    // A co-editor's update is no answer.
    const other = hydrate({ id: URI, type: "HumanMadeObject" });
    socket.serverSends(syncFrame((encoder) => writeUpdate(encoder, Y.encodeStateAsUpdate(other))));
    await Promise.resolve();
    expect(saved).toBe(0);
    socket.serverSends(answer());
    await first;
    expect(saved).toBe(1);
    socket.serverSends(answer());
    await second;
    expect(saved).toBe(2);
  });

  it("does not claim edits are saved without a connection, or when it closes or is silent", async () => {
    await expect(open().whenSaved()).rejects.toBeInstanceOf(EditsNotSavedError);

    const { session, socket } = openSynced();
    const closed = expect(session.whenSaved()).rejects.toBeInstanceOf(EditsNotSavedError);
    socket.serverCloses(CLOSE_STALE_EPOCH, "stale-epoch");
    await closed;

    vi.useFakeTimers();
    try {
      const silent = openSynced();
      const waited = expect(silent.session.whenSaved()).rejects.toBeInstanceOf(EditsNotSavedError);
      await vi.advanceTimersByTimeAsync(SAVE_TIMEOUT_MS);
      await waited;
      // The late answer belongs to the call that gave up, not to the next one.
      let saved = false;
      const next = silent.session.whenSaved().then(() => (saved = true));
      silent.socket.serverSends(answer());
      await vi.advanceTimersByTimeAsync(0);
      expect(saved).toBe(false);
      silent.socket.serverSends(answer());
      await next;
      expect(saved).toBe(true);
    } finally {
      vi.useRealTimers();
    }
  });
});

describe("addresses", () => {
  it("builds the rooms URL and the per-epoch IndexedDB store name", () => {
    expect(roomsUrl({ protocol: "https:", host: "lae.example" })).toBe(
      "wss://lae.example/ws/rooms",
    );
    expect(roomsUrl({ protocol: "http:", host: "127.0.0.1:4173" })).toBe(
      "ws://127.0.0.1:4173/ws/rooms",
    );
    expect(draftStoreName(RECORD_ID, 2)).not.toBe(draftStoreName(RECORD_ID, 3));
  });
});
