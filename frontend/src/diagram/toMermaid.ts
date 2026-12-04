/**
 * A record as a Mermaid flowchart (Step 2.13; spec §6.6, "Single-Record Mermaid Diagramming").
 *
 * {@link toMermaid} is a pure function of the JSON-LD and the mode: the same record always gives
 * the same text, so it can be snapshot-tested and diffed. {@link buildDiagram} is the model both
 * the diagram and its accessible table are made from.
 *
 * - **Nodes.** The record and every node or reference in it (`isStructured`: an object with a
 *   `type`, or a reference) is a node; other JSON objects (`_links`, anything under `@context`)
 *   are not drawn. Mermaid ids
 *   are local aliases `n1, n2, …` in document order (depth first, keys in order), so no IRI is
 *   ever part of the Mermaid syntax, and internal node IRIs (`<record>/node/<uuid>`) are never
 *   shown at all: an internal node shows its class and label only. The same IRI met twice is one
 *   node with two incoming edges.
 * - **Edges** are labelled with the property (`classified_as`, `produced_by`, …).
 * - **Modes.** `conceptual` hides `Name` and `Identifier` nodes with everything under them (the
 *   record's label already says what it is called) and shows one label line per node. `full`
 *   shows every node, and up to {@link MAX_LITERAL_LINES} literal properties per node
 *   (`content: …`, `begin_of_the_begin: …`).
 * - **Size.** At most `maxNodes` nodes ({@link MAX_NODES} by default) are drawn; the rest are
 *   counted, and one node `more` ("… +N") linked from the record says how many were left out
 *   ({@link DiagramModel.total}). Labels are cut at {@link MAX_LABEL} characters.
 * - **Escaping.** Labels come from user data. A node label is always inside `["…"]`/`("…")` and
 *   holds only letters, marks, digits, spaces and a few punctuation marks as they are; every other
 *   character is a Mermaid entity code `#<code point>;` ({@link escapeLabel}), so a label can
 *   never close its quotes or brackets, start a new statement, or carry markup: Mermaid draws the
 *   decoded text as SVG text (`htmlLabels: false`). Edge labels are JSON keys; anything but
 *   letters, digits, `_`, `-`, `.`, `:` and spaces in them is replaced ({@link escapeEdgeLabel}).
 */
import { NODE_PATH } from "../crdt/hydrate.ts";
import { isStructured, type JsonObject, own } from "../crdt/rules.ts";

export type DiagramMode = "conceptual" | "full";

/** The most nodes drawn; the others are counted in the `more` node. */
export const MAX_NODES = 150;
/** The most characters of one label line. */
export const MAX_LABEL = 60;
/** The most literal lines of one node (`full` mode); more are summed up as `… +N`. */
export const MAX_LITERAL_LINES = 4;
/** The most characters of an edge label. */
const MAX_EDGE_LABEL = 40;
/** Classes whose nodes `conceptual` mode hides, with everything under them. */
const HIDDEN_IN_CONCEPTUAL: ReadonlySet<string> = new Set(["Name", "Identifier"]);
/** Keys that are not shown as properties: identity, the label, the JSON-LD context. */
const NOT_PROPERTIES: ReadonlySet<string> = new Set(["id", "type", "_label", "@context"]);
/** The alias of the node that counts what was left out. */
export const MORE_ALIAS = "more";

/** Well-known vocabularies, shown as `prefix:local` in reference labels. */
const PREFIXES: readonly (readonly [string, string])[] = [
  ["http://vocab.getty.edu/aat/", "aat:"],
  ["http://vocab.getty.edu/ulan/", "ulan:"],
  ["http://vocab.getty.edu/tgn/", "tgn:"],
  ["http://www.wikidata.org/entity/", "wd:"],
  ["https://sws.geonames.org/", "geonames:"],
  ["http://id.loc.gov/authorities/names/", "lcnaf:"],
  ["http://viaf.org/viaf/", "viaf:"],
];

export type DiagramNodeKind = "record" | "node" | "reference";

export interface DiagramLiteral {
  key: string;
  value: string;
}

export interface DiagramNode {
  /** The Mermaid id: `n1` is the record. */
  alias: string;
  kind: DiagramNodeKind;
  /** The class (`type`); several are joined with ", ". */
  type: string | null;
  /** `_label`, else (conceptual mode) `content` or `value`; cut to {@link MAX_LABEL}. */
  label: string | null;
  /**
   * A reference's IRI, shortened (`aat:300033618`): always in `full` mode, without a label in
   * `conceptual` mode; `null` for the record and its nodes.
   */
  reference: string | null;
  /** Literal properties (`full` mode only), each cut to {@link MAX_LABEL}. */
  literals: DiagramLiteral[];
  /** Literal properties not listed in {@link literals}. */
  moreLiterals: number;
  /**
   * The IRI the editor's form may show this node under (`data-anchor-iri`): the record URI or
   * an internal node IRI. Never drawn; `null` for references and nodes without an `id`.
   */
  anchorIri: string | null;
  /** JSON Pointer to where the node first occurs in the record (`""` for the record). */
  pointer: string;
  /** The alias of the node it first occurs under (`null` for the record). */
  parent: string | null;
}

export interface DiagramEdge {
  from: string;
  to: string;
  property: string;
}

export interface DiagramModel {
  nodes: DiagramNode[];
  edges: DiagramEdge[];
  /** Every node the mode shows, drawn or not; more than `nodes.length` when cut. */
  total: number;
}

/** The record URI's internal node IRI prefix (`<record>/node/`); `null` without a record URI. */
function internalPrefix(recordUri: string | null): string | null {
  return recordUri === null ? null : recordUri + NODE_PATH;
}

/** Code points, not UTF-16 units, so a cut never splits a character. */
function cut(text: string, max: number): string {
  const points = Array.from(text);
  return points.length <= max ? text : `${points.slice(0, max - 1).join("")}…`;
}

/** Control characters, bidirectional overrides and lone surrogates: drawn as U+FFFD. */
const UNSAFE = /[\p{Cc}\u202a-\u202e\u2066-\u2069\ud800-\udfff]/gu;

/**
 * Text as one line: whitespace runs as one space, trimmed; control characters, bidirectional
 * overrides (they would reorder the text around them) and lone surrogates as U+FFFD.
 */
function oneLine(text: string): string {
  return text.replace(/\s+/gu, " ").trim().replace(UNSAFE, "\ufffd");
}

function typeOf(obj: JsonObject): string | null {
  const type = own(obj, "type");
  let text: string | null = null;
  if (typeof type === "string") {
    text = type;
  } else if (Array.isArray(type)) {
    const names = type.filter((item): item is string => typeof item === "string");
    text = names.length > 0 ? names.join(", ") : null;
  }
  return text === null || oneLine(text) === "" ? null : cut(oneLine(text), MAX_LABEL);
}

function hasHiddenType(obj: JsonObject): boolean {
  const type = own(obj, "type");
  const types = Array.isArray(type) ? type : [type];
  return types.some((item) => typeof item === "string" && HIDDEN_IN_CONCEPTUAL.has(item));
}

/** A scalar (or a list of scalars) as one line of text; `null` for anything else. */
function literalText(value: unknown): string | null {
  if (typeof value === "string") {
    return value;
  }
  if (typeof value === "number" || typeof value === "boolean") {
    return String(value);
  }
  if (Array.isArray(value) && value.length > 0) {
    const parts = value.map(literalText);
    return parts.every((part) => part !== null) ? parts.join(", ") : null;
  }
  return null;
}

/** A shortened IRI: a known vocabulary as `prefix:local`, anything else as it is. */
export function compactIri(iri: string): string {
  for (const [base, prefix] of PREFIXES) {
    if (iri.startsWith(base) && iri.length > base.length) {
      return prefix + iri.slice(base.length);
    }
  }
  return iri;
}

function escapePointerToken(token: string): string {
  return token.replaceAll("~", "~0").replaceAll("/", "~1");
}

/** The model of the diagram of `jsonld` in `mode`, cut to `maxNodes` drawn nodes. */
export function buildDiagram(
  jsonld: JsonObject,
  mode: DiagramMode,
  maxNodes: number = MAX_NODES,
): DiagramModel {
  const rootId = own(jsonld, "id");
  const recordUri = typeof rootId === "string" && rootId !== "" ? rootId : null;
  const prefix = internalPrefix(recordUri);
  const nodes: DiagramNode[] = [];
  const edges: DiagramEdge[] = [];
  /** Alias by IRI; `null` for a node that was counted but not drawn. */
  const seen = new Map<string, string | null>();
  let total = 0;

  const describe = (
    obj: JsonObject,
    kind: DiagramNodeKind,
    iri: string | null,
  ): Pick<DiagramNode, "label" | "reference" | "literals" | "moreLiterals"> => {
    const ownLabel = own(obj, "_label");
    let label = typeof ownLabel === "string" ? ownLabel : null;
    const literals: DiagramLiteral[] = [];
    let moreLiterals = 0;
    if (mode === "conceptual") {
      if (label === null) {
        label = literalText(own(obj, "content")) ?? literalText(own(obj, "value"));
      }
    } else {
      for (const [key, value] of Object.entries(obj)) {
        const text = NOT_PROPERTIES.has(key) ? null : literalText(value);
        if (text === null) {
          continue;
        }
        if (literals.length < MAX_LITERAL_LINES) {
          literals.push({
            key: cut(oneLine(key), MAX_LABEL),
            value: cut(oneLine(text), MAX_LABEL),
          });
        } else {
          moreLiterals += 1;
        }
      }
    }
    const shown = label === null || oneLine(label) === "" ? null : cut(oneLine(label), MAX_LABEL);
    return {
      label: shown,
      reference:
        kind === "reference" && iri !== null && (mode === "full" || shown === null)
          ? cut(compactIri(iri), MAX_LABEL)
          : null,
      literals,
      moreLiterals,
    };
  };

  /** `parent` is `null` for the record, and below a node that is counted but not drawn. */
  const visit = (
    obj: JsonObject,
    pointer: string,
    parent: string | null,
    property: string | null,
  ): void => {
    const isRecord = property === null;
    if (mode === "conceptual" && !isRecord && hasHiddenType(obj)) {
      return;
    }
    const id = own(obj, "id");
    const iri = typeof id === "string" && id !== "" ? id : null;
    if (iri !== null && seen.has(iri)) {
      const alias = seen.get(iri) ?? null;
      if (alias !== null && parent !== null && property !== null) {
        edges.push({ from: parent, to: alias, property });
      }
      return;
    }
    total += 1;
    const internal = iri !== null && prefix !== null && iri.startsWith(prefix);
    let kind: DiagramNodeKind = "node";
    if (isRecord) {
      kind = "record";
    } else if (iri !== null && !internal && iri !== recordUri) {
      kind = "reference";
    }
    let alias: string | null = null;
    if (nodes.length < maxNodes) {
      alias = `n${String(nodes.length + 1)}`;
      nodes.push({
        alias,
        kind,
        type: typeOf(obj),
        ...describe(obj, kind, iri),
        anchorIri: kind === "reference" ? null : iri,
        pointer,
        parent,
      });
      if (parent !== null && property !== null) {
        edges.push({ from: parent, to: alias, property });
      }
    }
    if (iri !== null) {
      seen.set(iri, alias);
    }
    for (const [key, value] of Object.entries(obj)) {
      if (NOT_PROPERTIES.has(key)) {
        continue;
      }
      const base = `${pointer}/${escapePointerToken(key)}`;
      if (isStructured(value)) {
        visit(value, base, alias, key);
      } else if (Array.isArray(value)) {
        value.forEach((item, index) => {
          if (isStructured(item)) {
            visit(item, `${base}/${String(index)}`, alias, key);
          }
        });
      }
    }
  };

  visit(jsonld, "", null, null);
  return { nodes, edges, total };
}

/** Characters a node label keeps as they are; all others become entity codes. */
const PLAIN = /[\p{L}\p{M}\p{N} .,:\-_/()'!?+*]/u;
/** WORD JOINER: invisible; keeps Mermaid from reading `\n` or `<br>` in a label as a line break. */
const WORD_JOINER = "#8288;";

/**
 * One line of user text as the inside of a quoted Mermaid node label.
 *
 * - Whitespace runs (newlines included) become one space.
 * - Letters, marks and digits of any script, spaces and `.,:-_/()'!?+*` stay as they are.
 * - Every other character becomes `#<decimal code point>;`, which Mermaid decodes after parsing:
 *   `"`, `[`, `]`, `{`, `}`, `|`, `<`, `>`, `#`, `;`, `%`, `&`, `\`, backquotes, emoji, ….
 * - `\` and `<` are followed by an invisible WORD JOINER, because Mermaid splits the decoded text
 *   into lines at `\n` and `<br>`.
 * - Control characters, bidirectional overrides and lone surrogates become U+FFFD (`#65533;`).
 * - `style` and `classDef` have one letter encoded: Mermaid rewrites `;` on any line where these
 *   words are followed by `:` and `#`, which would undo the entity codes.
 */
export function escapeLabel(text: string): string {
  let out = "";
  for (const char of oneLine(text)) {
    const code = char.codePointAt(0) ?? 0xfffd;
    if (PLAIN.test(char)) {
      out += char;
    } else {
      out += `#${String(code)};`;
      if (char === "\\" || char === "<") {
        out += WORD_JOINER;
      }
    }
  }
  return out.replaceAll("style", "styl#101;").replaceAll("classDef", "classDe#102;");
}

/** A property name as an edge label: only letters, marks, digits, `_-.:` and spaces are kept. */
export function escapeEdgeLabel(text: string): string {
  return cut(oneLine(text), MAX_EDGE_LABEL).replace(/[^\p{L}\p{M}\p{N}_\-.: ]/gu, "\ufffd");
}

/** The lines of a node's label, unescaped: class, label or reference, literals. */
export function nodeLines(node: DiagramNode): string[] {
  const lines: string[] = [];
  if (node.type !== null) {
    lines.push(node.type);
  }
  if (node.label !== null) {
    lines.push(node.label);
  }
  if (node.reference !== null) {
    lines.push(node.reference);
  }
  for (const { key, value } of node.literals) {
    lines.push(`${key}: ${value}`);
  }
  if (node.moreLiterals > 0) {
    lines.push(`… +${String(node.moreLiterals)}`);
  }
  return lines.length > 0 ? lines : ["…"];
}

/** Mermaid text of a model (`graph LR`). */
export function modelToMermaid(model: DiagramModel): string {
  const out = ["graph LR"];
  for (const node of model.nodes) {
    const text = nodeLines(node).map(escapeLabel).join("<br/>");
    out.push(
      node.kind === "reference" ? `  ${node.alias}("${text}")` : `  ${node.alias}["${text}"]`,
    );
  }
  for (const edge of model.edges) {
    out.push(`  ${edge.from} -->|"${escapeEdgeLabel(edge.property)}"| ${edge.to}`);
  }
  const missing = model.total - model.nodes.length;
  if (missing > 0 && model.nodes.length > 0) {
    out.push(`  ${MORE_ALIAS}["${escapeLabel(`… +${String(missing)}`)}"]`);
    out.push(`  n1 -.- ${MORE_ALIAS}`);
  }
  const byKind = (kind: DiagramNodeKind) =>
    model.nodes.filter((node) => node.kind === kind).map((node) => node.alias);
  out.push("  classDef record fill:#e0f2fe,stroke:#0369a1,color:#0f172a");
  out.push("  classDef reference fill:#f8fafc,stroke:#64748b,color:#0f172a");
  for (const kind of ["record", "reference"] as const) {
    const aliases = byKind(kind);
    if (aliases.length > 0) {
      out.push(`  class ${aliases.join(",")} ${kind}`);
    }
  }
  return `${out.join("\n")}\n`;
}

/** The Mermaid text (`graph LR`) of a record in `mode`. */
export function toMermaid(
  jsonld: JsonObject,
  mode: DiagramMode,
  maxNodes: number = MAX_NODES,
): string {
  return modelToMermaid(buildDiagram(jsonld, mode, maxNodes));
}
