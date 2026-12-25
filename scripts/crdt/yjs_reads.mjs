// Applies updates with the browser's own Yjs: base64, one per line, on stdin. For each line it
// writes what Yjs made of it as JSON: {"error": <message>}, or {"values": <the root `record`>},
// integers and bigints as strings of all their digits. Each update gets a new document. Used by
// backend/tests/crdt/test_yjs_reads.py: what `check_ranges` accepts, Yjs has to read (issue #364).
import { createRequire } from "node:module";
import { createInterface } from "node:readline";

const require = createRequire(new URL("../../frontend/package.json", import.meta.url));
const Y = require("yjs");

const exact = (_key, value) =>
  Number.isInteger(value) || typeof value === "bigint" ? BigInt(value).toString() : value;

for await (const line of createInterface({ input: process.stdin })) {
  const doc = new Y.Doc();
  let answer;
  try {
    Y.applyUpdate(doc, Buffer.from(line, "base64"));
    answer = JSON.stringify({ values: Object.fromEntries(doc.getMap("record").entries()) }, exact);
  } catch (error) {
    answer = JSON.stringify({ error: String(error?.message ?? error) });
  }
  console.log(answer);
}
