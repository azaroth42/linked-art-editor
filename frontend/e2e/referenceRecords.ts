/**
 * Published records the reference tests open (`references.spec.ts`), stored by `globalSetup.ts`.
 * `Concept learning` has the shape of a record loaded from LUX: two broader concepts that are
 * records here around one that is not known here and has no label.
 */
import { READER_BASE_URI } from "./readerRecords.ts";

export const LEARNING_ID = "01937a4e-0000-7000-8000-00000000f001";
export const COGNITION_ID = "01937a4e-0000-7000-8000-00000000f002";
export const CONCEPT_LEARNING_ID = "01937a4e-0000-7000-8000-00000000f003";

/** A concept nothing here knows. */
export const OUTSIDE_CONCEPT = "https://elsewhere.example.org/data/concept/af07aba1";

function concept(id: string, name: string, rest: object = {}): object {
  return {
    "@context": "https://linked.art/ns/v1/linked-art.json",
    id: `${READER_BASE_URI}${id}`,
    type: "Type",
    _label: name,
    identified_by: [{ type: "Name", content: name }],
    ...rest,
  };
}

export const REFERENCE_RECORDS: object[] = [
  concept(LEARNING_ID, "Learning, Psychology of"),
  concept(COGNITION_ID, "Cognition"),
  concept(CONCEPT_LEARNING_ID, "Concept learning", {
    broader: [
      { id: `${READER_BASE_URI}${LEARNING_ID}`, type: "Type" },
      { id: OUTSIDE_CONCEPT, type: "Type" },
      { id: `${READER_BASE_URI}${COGNITION_ID}`, type: "Type" },
    ],
  }),
];
