import { useId, useMemo } from "react";
import { useTranslation } from "react-i18next";

import { useLanguageOrder } from "../app/useLanguageOrder.ts";
import type { BundleVocabulary } from "../api/hooks/editing.ts";
import type { YMap } from "../crdt/paths.ts";
import { useYPath } from "../crdt/useYPath.ts";
import { claims } from "./classifications.ts";
import { referencesAt, replaceOneReference, setReference } from "./edits.ts";
import { useWidgetEnv } from "./environment.ts";
import { OtherReferences } from "./OtherReferences.tsx";
import { FIELD, LABEL, SELECT } from "./styles.ts";
import { SelectedReference } from "./SelectedReference.tsx";
import { useAlreadyGiven } from "./useAlreadyGiven.ts";
import { useReferenceNames } from "./useReferenceNames.ts";
import { offeredTerms, type Reference, termLabel } from "./vocab.ts";

const NOTHING_IMPLIED: ReadonlySet<string> = new Set();

interface TermSelectProps {
  /** The control's accessible label. */
  label: string;
  vocabulary: BundleVocabulary | null;
  /** The node whose `property` is edited. */
  base: YMap | null;
  /** `classified_as` (an array, of which one reference is replaced) or `unit`. */
  property: string;
  /** The `type` of a reference this select writes (`Type`, `MeasurementUnit`). */
  referenceType: string;
  /** The property holds one reference (`unit`) rather than an array. */
  singleValued?: boolean;
  /**
   * Which references of the array are this select's value, instead of those the Value Set
   * claims (`classifications.ts`): e.g. every one but a few on a single-binding path
   * (ADR-0048). The first is the select's value.
   */
  claim?: ((reference: Reference) => boolean) | null;
  /** References that go without saying: not listed when they are not the select's value. */
  implied?: ReadonlySet<string>;
  /** Called inside the transaction of a change (e.g. to remove an assignment left empty). */
  afterChange?: (() => void) | null;
}

/**
 * A select of the terms of one Value Set, bound to `property` of a node: the type of a name,
 * identifier, statement or dimension (`classified_as`), a dimension's `unit`, or the part it
 * measures (`assigned_by[AttributeAssignment].classified_as`, a path from the dimension). Of an
 * array the first reference the Value Set claims is the select's value, and a change replaces only
 * that one. The others are listed below with a remove button each ({@link OtherReferences}), so
 * that nothing is there unseen, or goes with a change that did not name it. A term that one of
 * those others already names, also by another address, cannot be chosen (`useAlreadyGiven.ts`).
 */
export function TermSelect({
  label,
  vocabulary,
  base,
  property,
  referenceType,
  singleValued = false,
  claim = null,
  implied = NOTHING_IMPLIED,
  afterChange = null,
}: TermSelectProps) {
  const { t } = useTranslation("editor");
  const id = useId();
  const env = useWidgetEnv();
  const order = useLanguageOrder();
  const { json } = useYPath(env.doc, property, { base });
  // `json` changes whenever the references do.
  const held = useMemo(
    () => (json.length === 0 ? [] : referencesAt(env.doc, property, base)),
    [env.doc, property, base, json],
  );
  const claimed = (reference: Reference) =>
    singleValued ||
    (vocabulary !== null && (claim === null ? claims(vocabulary, reference) : claim(reference)));
  const shown = vocabulary === null ? undefined : held.find(({ reference }) => claimed(reference));
  const current = shown?.reference ?? null;
  const nameOf = useReferenceNames(useMemo(() => (current === null ? [] : [current]), [current]));
  const terms = offeredTerms(vocabulary);
  const given = useAlreadyGiven(
    property,
    singleValued
      ? []
      : held.filter(({ key }) => key !== shown?.key).map(({ reference }) => reference),
    terms.map((term) => term.uri),
  );
  const others = (
    <OtherReferences
      label={label}
      property={property}
      base={base}
      exclude={({ key, reference }) =>
        key === shown?.key || (reference !== null && implied.has(reference.id))
      }
      afterRemove={afterChange}
    />
  );
  if (vocabulary === null) {
    return others;
  }
  const extra = current !== null && !terms.some((term) => term.uri === current.id);

  const onChange = (uri: string) => {
    const next = uri === "" ? null : { id: uri, type: referenceType };
    env.doc.transact(() => {
      if (singleValued && (shown?.key ?? null) === null) {
        setReference(env.doc, property, next, { base, origin: env.origin });
      } else {
        replaceOneReference(env.doc, property, shown?.key, next, { base, origin: env.origin });
      }
      afterChange?.();
    }, env.origin);
  };

  return (
    <div className={FIELD}>
      <label htmlFor={id} className={LABEL}>
        {label}
      </label>
      <select
        id={id}
        className={SELECT}
        value={current?.id ?? ""}
        disabled={env.disabled}
        onChange={(event) => onChange(event.target.value)}
      >
        <option value="">{t("widgets.term.none")}</option>
        {extra && <option value={current.id}>{nameOf(current).name}</option>}
        {terms.map((term) => {
          const isCurrent = term.uri === current?.id;
          const reason = isCurrent ? null : given.reason(term.uri);
          const waits = !isCurrent && !given.settled(term.uri);
          const name = termLabel(term, order);
          return (
            <option key={term.uri} value={term.uri} disabled={reason !== null || waits}>
              {reason === null ? name : t("widgets.term.option", { term: name, reason })}
            </option>
          );
        })}
      </select>
      {extra && <SelectedReference {...nameOf(current)} />}
      {others}
    </div>
  );
}
