import mermaid from "mermaid";
import { beforeAll, describe, expect, it } from "vitest";

import { hydrate } from "../crdt/hydrate.ts";
import { project } from "../crdt/project.ts";
import type { JsonObject } from "../crdt/rules.ts";
import {
  buildDiagram,
  compactIri,
  type DiagramMode,
  escapeEdgeLabel,
  escapeLabel,
  MAX_LABEL,
  MAX_NODES,
  MORE_ALIAS,
  nodeLines,
  toMermaid,
} from "./toMermaid.ts";

const CORPUS = import.meta.glob<JsonObject>("../../../tests/corpus/*/*.json", {
  eager: true,
  import: "default",
});

function corpus(name: string): JsonObject {
  const record = CORPUS[`../../../tests/corpus/${name}`];
  if (record === undefined) {
    throw new Error(`no corpus record ${name}`);
  }
  return record;
}

/** One record of each corpus source, and the largest record (cut to {@link MAX_NODES}). */
const SNAPSHOTS = [
  "linkedart/object-0.json",
  "linkedart/provenance-4.json",
  "lux/object-6a76f826-54e7-4b94-8fee-f043b29bb2b8.json",
  "lux/person-2107305b-7a4c-4af8-9d02-7a75bb1b2a4e.json",
  "institutional/ycba-object-5497f1dd-415f-4c05-b593-2a87e00d2ee2.json",
  "institutional/yul-node-07e71913-f2be-479c-a388-65025173b4fb.json",
];

const MODES: readonly DiagramMode[] = ["conceptual", "full"];

interface FlowDb {
  getVertices: () => Map<string, { text?: string }>;
  getEdges: () => { start: string; end: string; text: string }[];
}

/** What Mermaid draws for a label: its entity codes decoded as the renderer decodes them. */
function drawn(text: string): string {
  return text
    .replace(/ﬂ°°(\d+)¶ß/g, (_, code: string) => String.fromCodePoint(Number(code)))
    .replaceAll("\u2060", "");
}

/** Parse Mermaid text with Mermaid's own parser and return the flowchart's nodes and edges. */
async function parsed(text: string): Promise<FlowDb> {
  const diagram = await mermaid.mermaidAPI.getDiagramFromText(text);
  return diagram.db as unknown as FlowDb;
}

beforeAll(() => {
  mermaid.initialize({ startOnLoad: false, securityLevel: "strict", htmlLabels: false });
});

describe("toMermaid on the corpus", () => {
  for (const name of SNAPSHOTS) {
    for (const mode of MODES) {
      it(`${name} (${mode}) matches its snapshot`, async () => {
        const slug = name.replace("/", "__").replace(/\.json$/, "");
        await expect(toMermaid(corpus(name), mode)).toMatchFileSnapshot(
          `__snapshots__/${slug}.${mode}.mmd`,
        );
      });
    }
  }

  it("every corpus record parses, with exactly the model's nodes, edges and labels", async () => {
    const names = Object.keys(CORPUS).sort();
    expect(names.length).toBeGreaterThan(200);
    for (const path of names) {
      const record = CORPUS[path] as JsonObject;
      for (const mode of MODES) {
        const model = buildDiagram(record, mode);
        const db = await parsed(toMermaid(record, mode));
        const vertices = db.getVertices();
        const more = model.total > model.nodes.length ? 1 : 0;
        expect(vertices.size, `${path} ${mode}`).toBe(model.nodes.length + more);
        for (const node of model.nodes) {
          expect(drawn(vertices.get(node.alias)?.text ?? ""), `${path} ${node.alias}`).toBe(
            nodeLines(node).join("<br>"),
          );
        }
        expect(db.getEdges().length).toBe(model.edges.length + more);
        expect(model.nodes.length).toBeLessThanOrEqual(MAX_NODES);
      }
    }
  }, 120_000);

  it("conceptual mode hides Name and Identifier nodes; full mode shows them", () => {
    const record = corpus("linkedart/object-0.json");
    const types = (mode: DiagramMode) => buildDiagram(record, mode).nodes.map((node) => node.type);
    expect(types("conceptual")).not.toContain("Name");
    expect(types("conceptual")).not.toContain("Identifier");
    expect(types("full")).toContain("Name");
    expect(types("full")).toContain("Identifier");
    expect(toMermaid(record, "conceptual").startsWith("graph LR\n")).toBe(true);
  });

  it("a large record is cut to MAX_NODES and says how many nodes are left out", async () => {
    const record = corpus("lux/person-2107305b-7a4c-4af8-9d02-7a75bb1b2a4e.json");
    const model = buildDiagram(record, "full");
    expect(model.nodes).toHaveLength(MAX_NODES);
    expect(model.total).toBeGreaterThan(MAX_NODES);
    const db = await parsed(toMermaid(record, "full"));
    expect(drawn(db.getVertices().get(MORE_ALIAS)?.text ?? "")).toBe(
      `… +${String(model.total - MAX_NODES)}`,
    );
    // Uncut, the table has every node.
    expect(buildDiagram(record, "full", Infinity).nodes).toHaveLength(model.total);
  });
});

describe("internal node IRIs", () => {
  it("are aliased n1, n2, … and never appear in the text", () => {
    for (const name of SNAPSHOTS) {
      const draft = project(hydrate(corpus(name)));
      const uri = draft.id as string;
      const text = JSON.stringify(draft);
      expect(text).toContain(`${uri}/node/`);
      for (const mode of MODES) {
        const out = toMermaid(draft, mode);
        expect(out).not.toContain(`${uri}/node/`);
        expect(out).not.toContain(uri);
        const model = buildDiagram(draft, mode);
        // The same nodes as the published form of the record (the draft only adds node IRIs).
        expect(model.nodes.length).toBe(buildDiagram(corpus(name), mode).nodes.length);
        model.nodes.forEach((node, index) => expect(node.alias).toBe(`n${String(index + 1)}`));
        // The form can be found by them: every embedded node carries its internal IRI.
        const embedded = model.nodes.filter((node) => node.kind === "node");
        expect(embedded.every((node) => node.anchorIri?.startsWith(`${uri}/node/`))).toBe(true);
        expect(model.nodes[0]?.anchorIri).toBe(uri);
      }
    }
  });

  it("one IRI met twice is one node with two edges", () => {
    const uri = "https://data.test/id/1";
    const record = {
      id: uri,
      type: "HumanMadeObject",
      classified_as: [{ id: "http://vocab.getty.edu/aat/300033618", type: "Type" }],
      produced_by: {
        type: "Production",
        classified_as: [{ id: "http://vocab.getty.edu/aat/300033618", type: "Type" }],
        part_of: { id: uri, type: "HumanMadeObject" },
      },
    };
    expect(toMermaid(record, "conceptual")).toBe(
      [
        "graph LR",
        '  n1["HumanMadeObject"]',
        '  n2("Type<br/>aat:300033618")',
        '  n3["Production"]',
        '  n1 -->|"classified_as"| n2',
        '  n1 -->|"produced_by"| n3',
        '  n3 -->|"classified_as"| n2',
        '  n3 -->|"part_of"| n1',
        "  classDef record fill:#e0f2fe,stroke:#0369a1,color:#0f172a",
        "  classDef reference fill:#f8fafc,stroke:#64748b,color:#0f172a",
        "  class n1 record",
        "  class n2 reference",
        "",
      ].join("\n"),
    );
    const model = buildDiagram(record, "full");
    expect(model.nodes.map((node) => node.pointer)).toEqual([
      "",
      "/classified_as/0",
      "/produced_by",
    ]);
    expect(model.nodes[2]?.parent).toBe("n1");
  });
});

/** Labels a user could type: each must stay one label, drawn as the text typed. */
const HOSTILE = [
  'Mona"] --> evil["pwned',
  "x<img src=x onerror=alert(1)>",
  "<script>alert(1)</script>",
  'a]; click n1 href "javascript:alert(1)"\nb',
  "%%{init: {'securityLevel': 'loose'}}%%",
  "line one\nline two\r\n\tthree",
  "back\\nslash<br>and<br/>break",
  "#35; #quot; #lt; &amp; &#60;",
  "style n1 fill:#f00; classDef x fill:#0f0;",
  "`**markdown**` _x_ ~~y~~",
  "{curly} (round) [square] |pipe| ;semi",
  "日本語のタイトル — עברית — العربية — Ελληνικά",
  "emoji 🎨🖼️ and combining é",
  "rtl \u202eoverride\u202c end",
  "nul\u0000bell\u0007",
];

describe("escaping", () => {
  it("keeps letters of any script and escapes the syntax", () => {
    expect(escapeLabel("Mona Lisa")).toBe("Mona Lisa");
    expect(escapeLabel("日本語 テスト")).toBe("日本語 テスト");
    expect(escapeLabel('a"b')).toBe("a#34;b");
    expect(escapeLabel("[x]")).toBe("#91;x#93;");
    expect(escapeLabel("#1")).toBe("#35;1");
    expect(escapeLabel("<b>")).toBe("#60;#8288;b#62;");
    expect(escapeLabel("a\nb")).toBe("a b");
    expect(escapeEdgeLabel("classified_as")).toBe("classified_as");
    expect(escapeEdgeLabel('x"|y')).toBe("x\ufffd\ufffdy");
  });

  it("a hostile label is one node whose drawn text is the label, whatever it holds", async () => {
    for (const label of HOSTILE) {
      const record = {
        id: "https://data.test/id/2",
        type: "HumanMadeObject",
        _label: label,
        identified_by: [{ type: "Name", content: label }],
        [label]: [{ type: "Production", _label: label }],
      };
      for (const mode of MODES) {
        const model = buildDiagram(record, mode);
        const text = toMermaid(record, mode);
        expect(text.replaceAll("<br/>", "").replaceAll("-->", ""), label).not.toMatch(/[<>`]/);
        const db = await parsed(text);
        const vertices = db.getVertices();
        expect([...vertices.keys()].sort(), label).toEqual(
          model.nodes.map((node) => node.alias).sort(),
        );
        for (const node of model.nodes) {
          expect(drawn(vertices.get(node.alias)?.text ?? ""), label).toBe(
            nodeLines(node).join("<br>"),
          );
        }
        expect(db.getEdges()).toHaveLength(model.edges.length);
      }
      // The record's label is drawn as typed (one line, cut, controls replaced).
      const first = buildDiagram(record, "conceptual").nodes[0];
      expect(first?.label?.length ?? 0).toBeLessThanOrEqual(MAX_LABEL);
    }
  });

  it("no label line can start a Mermaid statement or close its quotes", () => {
    for (const label of HOSTILE) {
      const out = escapeLabel(label);
      expect(out.replace(/#\d+;/g, "")).not.toMatch(/["[\]{}|<>`;%#\n\r\\&]/u);
      expect(out).not.toContain("style");
      expect(out).not.toContain("classDef");
    }
  });

  it("shortens well-known vocabulary IRIs", () => {
    expect(compactIri("http://vocab.getty.edu/aat/300033618")).toBe("aat:300033618");
    expect(compactIri("https://example.org/x")).toBe("https://example.org/x");
  });
});
