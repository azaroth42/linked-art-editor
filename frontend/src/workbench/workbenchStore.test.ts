import { beforeEach, describe, expect, it } from "vitest";

import { readDragData, REF_MIME, writeDragData } from "./refPayload.ts";
import {
  parseList,
  RECENT_LIMIT,
  rememberRecent,
  storageKey,
  withFirst,
} from "./workbenchStore.ts";

const entity = (n: number) => ({
  id: `https://data.test/id/${String(n)}`,
  type: "Person",
  _label: `Person ${String(n)}`,
  recordId: String(n),
});

beforeEach(() => localStorage.clear());

describe("workbench lists", () => {
  it("keeps each user's Recent list apart, newest first, without repeats, at most the limit", () => {
    for (let n = 0; n < RECENT_LIMIT + 5; n += 1) {
      rememberRecent("a", entity(n));
    }
    rememberRecent("a", entity(10));
    const recent = parseList(localStorage.getItem(storageKey("recent", "a")));
    expect(recent).toHaveLength(RECENT_LIMIT);
    expect(recent[0]).toEqual(entity(10));
    expect(recent.filter((item) => item.id === entity(10).id)).toHaveLength(1);
    expect(localStorage.getItem(storageKey("recent", "b"))).toBeNull();
  });

  it("skips what it cannot read", () => {
    expect(parseList("not json")).toEqual([]);
    expect(parseList(JSON.stringify({ id: "x" }))).toEqual([]);
    expect(
      parseList(JSON.stringify([{ id: "x" }, entity(1), { ...entity(2), recordId: 5 }])),
    ).toEqual([entity(1), { ...entity(2), recordId: null }]);
  });

  it("puts an entity first", () => {
    expect(withFirst([entity(1), entity(2)], entity(2))).toEqual([entity(2), entity(1)]);
  });
});

describe("native drag data", () => {
  it("carries the reference as JSON and as a URI list", () => {
    const store = new Map<string, string>();
    const data = {
      setData: (type: string, value: string) => store.set(type, value),
      getData: (type: string) => store.get(type) ?? "",
      effectAllowed: "none",
    } as unknown as DataTransfer;
    writeDragData(data, {
      ...entity(1),
      classified_as: [{ id: "https://vocab.test/painter" }],
    });
    expect(JSON.parse(store.get(REF_MIME) ?? "")).toEqual({
      id: entity(1).id,
      type: "Person",
      _label: "Person 1",
      classified_as: [{ id: "https://vocab.test/painter" }],
    });
    expect(store.get("text/uri-list")).toBe(entity(1).id);
    expect(readDragData(data)).toEqual({
      id: entity(1).id,
      type: "Person",
      _label: "Person 1",
      classified_as: [{ id: "https://vocab.test/painter" }],
    });
  });
});
