/**
 * Pure helpers of the Vocabulary Manager (Phase 2 Step 2.4): the shapes the admin endpoints
 * exchange (`lae.vocab.admin`) and the edits the page makes to them before saving.
 */
import type { Schemas } from "../../api/client.ts";
import { matchLabel } from "../../crdt/languageOrder.ts";
import type { BundleBinding, VocabBundle } from "../../vocab/useVocabBundle.ts";

export type AdminValueSet = Schemas["AdminValueSet"];
export type AdminTerm = Schemas["AdminTerm"];
export type TermBody = Schemas["TermBody"];
export type BindingBody = Schemas["BindingBody"];
export type ValueSetBody = Schemas["ValueSetBody"];
export type RuleBody = Schemas["RuleBody"];
export type Enforcement = AdminValueSet["enforcement"];
export type Mode = AdminValueSet["mode"];
export type LangMap = Record<string, string>;

export const ENFORCEMENTS: readonly Enforcement[] = ["strict", "extensible", "advisory"];
export const MODES: readonly Mode[] = ["enumerated", "rule"];

/** The concept classes a rule may be restricted to (`profiles/vocab/_schema.json`). */
export const RULE_CLASSES = [
  "Type",
  "Language",
  "Material",
  "MeasurementUnit",
  "Currency",
] as const;

/** The language every `LangMap` must have: the curated label of last resort. */
export const REQUIRED_LANGUAGE = "en";

/** `items` with the item at `from` moved to `to` (both clamped to the list). */
export function moveItem<T>(items: readonly T[], from: number, to: number): T[] {
  const result = [...items];
  if (from < 0 || from >= result.length) {
    return result;
  }
  const target = Math.max(0, Math.min(result.length - 1, to));
  const [moved] = result.splice(from, 1);
  if (moved !== undefined) {
    result.splice(target, 0, moved);
  }
  return result;
}

/** A term as `PUT /api/vocab/{id}/terms` takes it (without the display-only label). */
export function termBody(term: TermBody): TermBody {
  return {
    uri: term.uri,
    label: term.label ?? null,
    scope_note: term.scope_note ?? null,
    is_default: term.is_default ?? false,
    deprecated: term.deprecated ?? false,
    flags: term.flags ?? null,
  };
}

/** A term the page edits: the request body with the label shown for it. */
export interface EditedTerm extends TermBody {
  /** The label the editors show (the bundle's), or the URI for a term added on this page. */
  default_label: string;
}

/** The terms of a stored Value Set as the page edits them. */
export function editedTerms(valueSet: AdminValueSet): EditedTerm[] {
  return valueSet.terms.map((term) => ({ ...termBody(term), default_label: term.default_label }));
}

/**
 * The label of a term the page shows, for a reader's `order` of languages: of its curated labels
 * laid over those of the term itself (`labels`, as the bundle has it), as the editors show it.
 */
export function termTitle(
  term: EditedTerm,
  order: readonly string[],
  labels: Readonly<LangMap> = {},
): string {
  return matchLabel({ ...labels, ...term.label }, order) ?? term.default_label;
}

/**
 * `map` with `text` as its entry for `tag`; an empty `text` removes the entry. A map left
 * without entries is `null`.
 */
export function setLangEntry(
  map: LangMap | null | undefined,
  tag: string,
  text: string,
): LangMap | null {
  const entries = Object.entries(map ?? {}).filter(([key]) => key !== tag);
  if (text !== "") {
    entries.push([tag, text]);
  }
  return entries.length === 0 ? null : Object.fromEntries(entries);
}

/** The tags of `map`, `en` first, then in code-point order. */
export function langTags(map: LangMap | null | undefined): string[] {
  return Object.keys(map ?? {}).sort((a, b) => {
    if (a === REQUIRED_LANGUAGE || b === REQUIRED_LANGUAGE) {
      return a === REQUIRED_LANGUAGE ? (b === REQUIRED_LANGUAGE ? 0 : -1) : 1;
    }
    return a < b ? -1 : a > b ? 1 : 0;
  });
}

/** The URIs of a textarea, one per line, blank lines and repeats dropped. */
export function uriLines(text: string): string[] {
  return [
    ...new Set(
      text
        .split("\n")
        .map((line) => line.trim())
        .filter((line) => line !== ""),
    ),
  ];
}

/** An empty rule: what a set switched to `rule` mode starts from. */
export function emptyRule(): RuleBody {
  return { metatype_uris: [], broader_roots: [], exclusions: [], classes: [] };
}

/** The definition of a stored Value Set as `PUT /api/vocab/{id}` takes it (terms unchanged). */
export function definitionBody(valueSet: AdminValueSet): ValueSetBody {
  return {
    label: valueSet.label,
    scope_note: valueSet.scope_note,
    mode: valueSet.mode,
    enforcement: valueSet.enforcement,
    rule: valueSet.rule,
  };
}

/** `body` with blank and repeated lines dropped from its rule's URI lists. */
export function tidyDefinition(body: ValueSetBody): ValueSetBody {
  const rule = body.rule ?? null;
  if (rule === null) {
    return body;
  }
  const tidy = (list: string[] | undefined) => uriLines((list ?? []).join("\n"));
  return {
    ...body,
    rule: {
      metatype_uris: tidy(rule.metatype_uris),
      broader_roots: tidy(rule.broader_roots),
      exclusions: tidy(rule.exclusions),
      classes: rule.classes ?? [],
    },
  };
}

/** The binding as `PUT /api/vocab/bindings` takes it. */
export function bindingBody(binding: BindingBody): BindingBody {
  return {
    entity_class: binding.entity_class,
    property_path: binding.property_path,
    vocabulary_id: binding.vocabulary_id,
    enforcement: binding.enforcement ?? null,
  };
}

/** Whether two bindings are the same `(class, path, Value Set)`. */
export function sameBinding(a: BindingBody, b: BindingBody): boolean {
  return (
    a.entity_class === b.entity_class &&
    a.property_path === b.property_path &&
    a.vocabulary_id === b.vocabulary_id
  );
}

/** Every binding of the bundle with `changed`'s enforcement in place of its own. */
export function withBindingEnforcement(
  bundle: VocabBundle,
  changed: BindingBody,
  enforcement: Enforcement | null,
): BindingBody[] {
  return bundle.bindings.map((binding) =>
    sameBinding(binding, changed) ? { ...bindingBody(binding), enforcement } : bindingBody(binding),
  );
}

/** The bundle's bindings grouped by Linked Art class, classes and paths in code-point order. */
export function bindingsByClass(bundle: VocabBundle | null): [string, BundleBinding[]][] {
  const groups = new Map<string, BundleBinding[]>();
  for (const binding of bundle?.bindings ?? []) {
    groups.set(binding.entity_class, [...(groups.get(binding.entity_class) ?? []), binding]);
  }
  const order = (a: string, b: string) => (a < b ? -1 : a > b ? 1 : 0);
  return [...groups.entries()]
    .sort(([a], [b]) => order(a, b))
    .map(([cls, bindings]) => [
      cls,
      [...bindings].sort(
        (a, b) =>
          order(a.property_path, b.property_path) || order(a.vocabulary_id, b.vocabulary_id),
      ),
    ]);
}

/** The ids of the bundle's Value Sets that no binding names, in id order. */
export function unboundValueSets(bundle: VocabBundle | null): string[] {
  const bound = new Set((bundle?.bindings ?? []).map((binding) => binding.vocabulary_id));
  return (bundle?.vocabularies ?? [])
    .map((vocabulary) => vocabulary.id)
    .filter((id) => !bound.has(id))
    .sort();
}

/** A `{path, keyword}` problem of a 422 `LAE-VOCAB-003`. */
export interface Problem {
  path: string;
  keyword: string;
}

/** The problems a failed write reports, if it is a `LAE-VOCAB-003`. */
export function writeProblems(params: Record<string, unknown> | undefined): Problem[] {
  const problems = params?.problems;
  if (!Array.isArray(problems)) {
    return [];
  }
  return problems.filter(
    (problem): problem is Problem =>
      typeof problem === "object" &&
      problem !== null &&
      typeof (problem as Problem).path === "string" &&
      typeof (problem as Problem).keyword === "string",
  );
}

/** The lines a failed import reports, if it is a `LAE-VOCAB-006`. */
export function importProblems(params: Record<string, unknown> | undefined): string[] {
  const problems = params?.problems;
  return Array.isArray(problems)
    ? problems.filter((problem): problem is string => typeof problem === "string")
    : [];
}
