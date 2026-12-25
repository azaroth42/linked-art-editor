import { useTranslation } from "react-i18next";

import type { BundleVocabulary } from "../api/hooks/editing.ts";
import type { YMap } from "../crdt/paths.ts";
import { useYPath } from "../crdt/useYPath.ts";
import { conceptKey, type EquivalentsOf, keysOf } from "../vocab/concepts.ts";
import {
  ASSIGNMENT,
  assignmentKey,
  assignmentsOf,
  pruneAssignment,
  pruneAssignments,
} from "./assignments.ts";
import { claims } from "./classifications.ts";
import { MEASURING } from "./dimensions.ts";
import { useWidgetEnv } from "./environment.ts";
import { TermSelect } from "./TermSelect.tsx";
import type { Reference } from "./vocab.ts";

/** What the assignment is, not what was measured: not listed (see below). */
const isMeasuring = (reference: Reference, known: EquivalentsOf) =>
  keysOf(reference.id, reference.equivalents ?? [], known).includes(conceptKey(MEASURING));

interface PartMeasuredSelectProps {
  /** The `Dimension` node. */
  entry: YMap;
  /** The dimension's accessible name, e.g. "Dimensions 1". */
  name: string;
  /** The measured parts (`vocab:dimension_parts`), or `null`: no field. */
  vocabulary: BundleVocabulary | null;
  /** The Value Set is its path's single binding and claims every value there (ADR-0048). */
  claimsAll: boolean;
}

/**
 * "Part measured" of one dimension (issue #240): which part or state of the object was measured
 * (overall, sheet, image, frame, …), as real data records it: the type (`classified_as`) of the
 * measuring `AttributeAssignment` the dimension is `assigned_by`. The first choice creates the
 * assignment; choosing none removes the assignment too unless it holds something else (who
 * measured, a `technique`), in the same undo step. A dimension with several assignments shows one
 * select per assignment. The assignment type Measuring (aat:300053578, which cromulent writes)
 * says what the assignment is, not what was measured: it is neither shown here nor replaced.
 */
export function PartMeasuredSelect({
  entry,
  name,
  vocabulary,
  claimsAll,
}: PartMeasuredSelectProps) {
  const { t } = useTranslation("editor");
  const env = useWidgetEnv();
  // Subscribes to the assignments, so that this re-renders when one is added or removed.
  useYPath(env.doc, "assigned_by", { base: entry });
  const assignments = assignmentsOf(env.doc, entry);
  const claim = (reference: Reference, known: EquivalentsOf) =>
    !isMeasuring(reference, known) &&
    (claimsAll || (vocabulary !== null && claims(vocabulary, reference, known)));
  const common = {
    vocabulary,
    property: "classified_as",
    referenceType: "Type",
    claim,
    implied: isMeasuring,
  };
  if (assignments.length <= 1) {
    return (
      <TermSelect
        {...common}
        label={t("widgets.dimension.part", { name })}
        base={entry}
        property={`${ASSIGNMENT}.classified_as`}
        afterChange={() => pruneAssignments(env.doc, entry, { origin: env.origin })}
      />
    );
  }
  return (
    <>
      {assignments.map((assignment, index) => (
        <TermSelect
          key={assignmentKey(assignment, index)}
          {...common}
          label={t("widgets.dimension.part_numbered", { name, number: index + 1 })}
          base={assignment}
          afterChange={() => pruneAssignment(env.doc, entry, assignment, { origin: env.origin })}
        />
      ))}
    </>
  );
}
