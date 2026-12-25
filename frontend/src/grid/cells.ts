/**
 * What a Grid cell shows of a published record (Step 2.8), and which cells fill down.
 *
 * A column is a UI Profile slot; its cell is what the slot's `path` addresses in the record's
 * JSON-LD (`parsePath`: keys, each with an optional `[Type]` filter). A cell is read-only text:
 * the labels of references, the `content` of names and statements, a time-span's label or dates,
 * a dimension's value. Only a column whose path is one top-level property of references
 * (`classification`, `entity_ref`) fills down: that is what `POST /api/batches/fill-down` edits.
 */
import type { ProfileSlot, VocabBundle } from "../api/hooks/editing.ts";
import { displayLabel, nameFrom, type Reader } from "../crdt/displayLabel.ts";
import { languageTagOf, UNDETERMINED } from "../crdt/langtags.ts";
import { parsePath, PathSyntaxError } from "../crdt/pathSyntax.ts";
import type { JsonObject } from "../crdt/rules.ts";
import { intlLocale } from "../i18n/formatters.ts";
import { type PartSummary, partSummaries } from "../widgets/provenance.ts";
import { type PublicationSummary, publicationSummaries } from "../widgets/publication.ts";
import { type Reference, readReference, referenceLabel } from "../widgets/vocab.ts";

type Json = Record<string, unknown>;

function asArray(value: unknown): unknown[] {
  if (value === undefined || value === null) {
    return [];
  }
  return Array.isArray(value) ? value : [value];
}

function isObject(value: unknown): value is Json {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** The values `path` addresses in `record` (empty when the path is malformed). */
export function valuesAt(record: Json, path: string): unknown[] {
  let segments;
  try {
    segments = parsePath(path);
  } catch (error) {
    if (error instanceof PathSyntaxError) {
      return [];
    }
    throw error;
  }
  let current: unknown[] = [record];
  for (const { key, typeFilter } of segments) {
    current = current
      .filter(isObject)
      .flatMap((node) => asArray(node[key]))
      .filter((value) => typeFilter === null || (isObject(value) && value.type === typeFilter));
  }
  return current;
}

/** The slot widgets whose values are references to other entities or terms. */
const REFERENCE_WIDGETS = new Set<ProfileSlot["widget"]>(["classification", "entity_ref"]);

/** A column that fills down: references at one top-level property, no type filter. */
export function isFillable(slot: ProfileSlot): boolean {
  return REFERENCE_WIDGETS.has(slot.widget) && /^[a-z][a-z0-9_]*$/.test(slot.path);
}

/** The references of a reference column's cell (none for other columns). */
export function cellReferences(record: Json, slot: ProfileSlot): Reference[] {
  if (!REFERENCE_WIDGETS.has(slot.widget)) {
    return [];
  }
  return valuesAt(record, slot.path)
    .map(readReference)
    .filter((reference): reference is Reference => reference !== null);
}

/** The text of a node, else its name for `reader`, else its first identifier. */
function nodeContent(node: Json, reader: Reader): string | null {
  if (typeof node.content === "string") {
    return node.content;
  }
  const chosen = nameFrom(node.identified_by, reader);
  if (chosen !== null) {
    return chosen;
  }
  for (const name of asArray(node.identified_by)) {
    if (isObject(name) && typeof name.content === "string") {
      return name.content;
    }
  }
  return null;
}

function nodeText(
  value: unknown,
  bundle: VocabBundle | null,
  labels: ReadonlyMap<string, string>,
  reader: Reader,
): string | null {
  if (typeof value === "string" || typeof value === "number") {
    return String(value);
  }
  if (!isObject(value)) {
    return null;
  }
  const content = nodeContent(value, reader);
  if (content !== null) {
    return content;
  }
  if (typeof value.value === "number") {
    const unit = readReference(value.unit);
    return unit === null
      ? String(value.value)
      : `${String(value.value)} ${referenceLabel(unit, bundle, labels, reader.order)}`;
  }
  const begin = value.begin_of_the_begin;
  const end = value.end_of_the_end;
  if (typeof begin === "string" || typeof end === "string") {
    return [begin, end].filter((part) => typeof part === "string").join(" – ");
  }
  if (typeof value._label === "string" && value._label !== "") {
    return value._label;
  }
  const reference = readReference(value);
  return reference === null ? null : referenceLabel(reference, bundle, labels, reader.order);
}

/** The texts a cell shows, one per value (empty when the record has none). */
export function cellTexts(
  record: Json,
  slot: ProfileSlot,
  bundle: VocabBundle | null,
  labels: ReadonlyMap<string, string>,
  reader: Reader,
): string[] {
  return valuesAt(record, slot.path)
    .map((value) => nodeText(value, bundle, labels, reader))
    .filter((text): text is string => text !== null && text !== "");
}

/** One dimension of a `dimension` cell: its types, its value with the unit, the parts measured. */
export interface DimensionSummary {
  types: string[];
  amount: string;
  parts: string[];
}

/**
 * The dimensions of a `dimension` column's cell (issue #240), one per `Dimension` with a value:
 * its types (`classified_as`), value and unit, and the parts measured (the `classified_as` of
 * the assignments it is `assigned_by`), so that a sheet's height and an image's height differ.
 */
export function dimensionSummaries(
  record: Json,
  slot: ProfileSlot,
  bundle: VocabBundle | null,
  labels: ReadonlyMap<string, string>,
  reader: Reader,
): DimensionSummary[] {
  const read = (values: unknown) => referenceLabels(values, bundle, labels, reader);
  return valuesAt(record, slot.path)
    .filter(isObject)
    .flatMap((dimension) => {
      const amount = nodeText(dimension, bundle, labels, reader);
      if (typeof dimension.value !== "number" || amount === null) {
        return [];
      }
      return [
        {
          types: read(dimension.classified_as),
          amount,
          parts: asArray(dimension.assigned_by)
            .filter(isObject)
            .flatMap((assignment) => read(assignment.classified_as)),
        },
      ];
    });
}

/** One contributor of a `production` cell: the labels of its people or groups, "after" and roles. */
export interface ContributorSummary {
  agents: string[];
  after: string[];
  roles: string[];
}

function referenceLabels(
  values: unknown,
  bundle: VocabBundle | null,
  labels: ReadonlyMap<string, string>,
  reader: Reader,
): string[] {
  return asArray(values)
    .map(readReference)
    .filter((reference): reference is Reference => reference !== null)
    .map((reference) => referenceLabel(reference, bundle, labels, reader.order));
}

/**
 * The contributors of a `production` column's cell (issue #236), one per `part` of the
 * activity, then one per agent directly on it (the old shape), as the widget lists them, then
 * one per uncertain or former attribution (ADR-0067).
 */
export function contributorSummaries(
  record: Json,
  slot: ProfileSlot,
  bundle: VocabBundle | null,
  labels: ReadonlyMap<string, string>,
  reader: Reader,
): ContributorSummary[] {
  const read = (values: unknown) => referenceLabels(values, bundle, labels, reader);
  return valuesAt(record, slot.path)
    .filter(isObject)
    .flatMap((activity) => [
      ...asArray(activity.part)
        .filter(isObject)
        .map((part) => ({
          agents: read(part.carried_out_by),
          after: read(part.influenced_by),
          roles: read(part.classified_as),
        })),
      ...read(activity.carried_out_by).map((agent) => ({ agents: [agent], after: [], roles: [] })),
      // Uncertain and former attributions (ADR-0067): the agents of the part each assigns (or
      // the agents it assigns), with its qualifier as the role: "Corrodi (Possibly by)".
      ...asArray(activity.attributed_by)
        .filter(isObject)
        .filter((assignment) =>
          [undefined, "part", "carried_out_by"].includes(
            assignment.assigned_property as string | undefined,
          ),
        )
        .map((assignment) => ({
          agents: [
            ...read(assignment.assigned),
            ...asArray(assignment.assigned)
              .filter(isObject)
              .flatMap((part) => read(part.carried_out_by)),
          ],
          after: [],
          roles: read(assignment.classified_as),
        })),
    ])
    .filter((summary) => summary.agents.length > 0 || summary.after.length > 0);
}

/**
 * The activities of a `publication` column's cell (issue #204), one per activity the text is
 * `used_for`: whether it is a publication, its other types, publishers, places and date.
 */
export function publicationCell(
  record: Json,
  slot: ProfileSlot,
  bundle: VocabBundle | null,
  labels: ReadonlyMap<string, string>,
  reader: Reader,
): PublicationSummary[] {
  return publicationSummaries(
    valuesAt(record, slot.path),
    (value) => {
      const reference = readReference(value);
      return reference === null ? null : referenceLabel(reference, bundle, labels, reader.order);
    },
    reader,
  );
}

/**
 * The parts of a `provenance` column's cell (issue #209), one per part of the provenance event:
 * its class, the objects it transfers, who it passes from and to, and a payment's amount.
 */
export function provenanceCell(
  record: Json,
  slot: ProfileSlot,
  bundle: VocabBundle | null,
  labels: ReadonlyMap<string, string>,
  reader: Reader,
): PartSummary[] {
  return partSummaries(valuesAt(record, slot.path), (value) => {
    const reference = readReference(value);
    return reference === null ? null : referenceLabel(reference, bundle, labels, reader.order);
  });
}

/**
 * The languages of a `language` column's cell (issue #204): a language of the AAT's table, or a
 * concept here that stands for one, by its name in the UI language; any other by its label.
 */
export function languageCell(
  record: Json,
  slot: ProfileSlot,
  bundle: VocabBundle | null,
  labels: ReadonlyMap<string, string>,
  reader: Reader,
  uiLanguage: string,
): string[] {
  const names = new Intl.DisplayNames([intlLocale(uiLanguage)], { type: "language" });
  return valuesAt(record, slot.path).flatMap((value) => {
    const reference = readReference(value);
    if (reference === null) {
      return [];
    }
    const tag = languageTagOf(value, reader.known);
    return tag === UNDETERMINED
      ? referenceLabel(reference, bundle, labels, reader.order)
      : (names.of(tag) ?? tag);
  });
}

/** The record's title, as in search results and the editor's heading; `null` without one. */
export function recordTitle(record: Json, reader: Reader): string | null {
  const { labelLanguage, order, known } = reader;
  return displayLabel(record as JsonObject, labelLanguage, order, known)?.text ?? null;
}

/** The class most of `records` have (the first in case of a tie); `null` for none. */
export function dominantClass(records: readonly Json[]): string | null {
  const counts = new Map<string, number>();
  for (const record of records) {
    if (typeof record.type === "string") {
      counts.set(record.type, (counts.get(record.type) ?? 0) + 1);
    }
  }
  let best: string | null = null;
  let most = 0;
  for (const [cls, count] of counts) {
    if (count > most) {
      best = cls;
      most = count;
    }
  }
  return best;
}
