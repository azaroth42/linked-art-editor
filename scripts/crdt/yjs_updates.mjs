// Writes backend/tests/crdt/fixtures/yjs_updates.json: updates as the real Yjs 13 encodes them, of
// every kind of content it can write, so that `lae.crdt.protocol.check_ranges` is tested against
// the browser's encoder and not only against pycrdt's (issue #345). Generated once and committed;
// CI does not regenerate it. Run from the repository root, with the frontend's modules installed:
//
//   node scripts/crdt/yjs_updates.mjs
import { writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const root = new URL("../../", import.meta.url);
const require = createRequire(new URL("frontend/package.json", root));
const Y = require("yjs");

const cases = {};
function record(name, edit, { gc = true, clientID = 1 } = {}) {
  const doc = new Y.Doc({ gc });
  doc.clientID = clientID;
  const updates = [];
  doc.on("update", (update) => updates.push(update));
  edit(doc);
  updates.forEach((update, i) => (cases[`${name} ${i + 1}`] = update));
  cases[`${name}, whole`] = Y.encodeStateAsUpdate(doc);
  return updates;
}

const values = {
  integers: [0, 1, 63, 64, -1, -64, 8191, 8192, 2 ** 31 - 1, -(2 ** 31 - 1), 2 ** 31, 2 ** 53 - 1],
  floats: [0.5, 1.1, -2.25, 1e300, Number.NaN, Infinity],
  // Yjs writes an integer as such up to 2^31 - 1 and as a float beyond: none of these is refused.
  "integers near 2^53": [2 ** 53 - 2, 2 ** 53, 2 ** 53 + 2, 2 ** 60 + 2 ** 10, 2 ** 63].flatMap(
    (value) => [value, -value],
  ),
  bigints: [1n, -1n, 2n ** 62n],
  "bigints near 2^53": [2n ** 53n - 1n, 2n ** 53n + 1n, -(2n ** 53n) - 1n, 2n ** 63n - 1n],
  constants: [null, undefined, true, false],
  strings: ["", "a", "é", "日本", "😀", "x".repeat(300)],
  bytes: [new Uint8Array(0), new Uint8Array([1, 2, 255])],
  nested: [[], {}, [[1, [2, "x"]], { a: { b: [null] }, c: "d" }], Array(200).fill(7)],
};
for (const [name, list] of Object.entries(values)) {
  record(name, (doc) => list.forEach((value, i) => doc.getMap("record").set(`k${i}`, value)));
  // A list refuses undefined and bigint values of its own; nested they are written.
  record(`${name} in an array`, (doc) => doc.getArray("a").insert(0, [1, list, { list }]));
}
record("shared types", (doc) => {
  const map = doc.getMap("record");
  map.set("map", new Y.Map([["x", 1]]));
  map.set("array", Y.Array.from([1, 2]));
  map.set("text", new Y.Text("abc"));
  map.set("fragment", new Y.XmlFragment());
  map.set("element", new Y.XmlElement("p"));
  map.set("xmltext", new Y.XmlText("t"));
  map.set("subdocument", new Y.Doc({ guid: "g", autoLoad: true }));
});
record("subdocuments", (doc) => {
  const map = doc.getMap("other");
  const options = [{}, { gc: false }, { meta: null }, { meta: { a: 1 }, autoLoad: true }];
  options.forEach((opts, i) => map.set(`k${i}`, new Y.Doc({ guid: `g${i}`, ...opts })));
});
for (const gc of [true, false]) {
  record(
    gc ? "text" : "text without gc",
    (doc) => {
      const text = doc.getText("t");
      text.insert(0, "Hello 😀 world");
      text.insert(3, "é", { bold: true });
      text.format(0, 5, { italic: { deep: [1] } });
      text.insertEmbed(2, { image: "x" });
      text.delete(1, 6);
      doc.getMap("record").set("entry", new Y.Map([["content", new Y.Text("gone")]]));
      doc.getMap("record").delete("entry");
      text.delete(0, text.length);
    },
    { gc },
  );
}
record("the highest client id", (doc) => doc.getMap("record").set("k", 1), {
  clientID: Number.MAX_SAFE_INTEGER,
});
const letters = record("letters", (doc) => {
  for (const letter of "abcdef") doc.getText("t").insert(0, letter);
});
cases["merged with a gap"] = Y.mergeUpdates([letters[0], letters[3], letters[5]]);
cases["two clients"] = Y.mergeUpdates([
  letters[0],
  ...record("another client", (doc) => doc.getText("t").insert(0, "x"), { clientID: 2 ** 32 - 1 }),
]);

const encoded = Object.fromEntries(
  Object.entries(cases).map(([name, update]) => [name, Buffer.from(update).toString("base64")]),
);
const out = new URL("backend/tests/crdt/fixtures/yjs_updates.json", root);
const yjs = require("yjs/package.json").version;
writeFileSync(out, `${JSON.stringify({ yjs, updates: encoded }, null, 1)}\n`);
console.log(`wrote ${Object.keys(encoded).length} updates to ${fileURLToPath(out)}`);
