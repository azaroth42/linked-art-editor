/**
 * Published records the reference tests open (`references.spec.ts`), stored by `globalSetup.ts`.
 * `Concept learning` has the shape of a record loaded from LUX: two broader concepts that are
 * records here around one that is not known here and has no label. `Cognition` has everything a
 * reference's card shows; its image is of a service the tests answer for themselves.
 */
import { IMAGE_SERVICE, READER_BASE_URI } from "./readerRecords.ts";

export const LEARNING_ID = "01937a4e-0000-7000-8000-00000000f001";
export const COGNITION_ID = "01937a4e-0000-7000-8000-00000000f002";
export const CONCEPT_LEARNING_ID = "01937a4e-0000-7000-8000-00000000f003";

/** `Cognition` in the Library of Congress Subject Headings. */
export const COGNITION_LCSH = "http://id.loc.gov/authorities/subjects/sh85027742";

/** A record whose broader concept is of the Getty AAT. */
export const ELSEWHERE_ID = "01937a4e-0000-7000-8000-00000000f004";
/** `bone`, the only term of the AAT the e2e database has ({@link GETTY_TERMS}). */
export const GETTY_CONCEPT = "http://vocab.getty.edu/aat/300011798";

/** The local record of `aat:300404670`, which the Value Set of title types calls Primary Name. */
export const PREFERRED_TERMS_ID = "01937a4e-0000-7000-8000-00000000f005";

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

/** What `globalSetup.ts` loads as the AAT sidecar dataset. */
export const GETTY_TERMS: object[] = [
  {
    id: GETTY_CONCEPT,
    type: "Type",
    _label: "bone (material)",
    identified_by: [{ type: "Name", content: "bone (material)" }],
    broader: [
      { id: "http://vocab.getty.edu/aat/300011797", type: "Type", _label: "bone and horn" },
    ],
  },
];

export const REFERENCE_RECORDS: object[] = [
  concept(LEARNING_ID, "Learning, Psychology of"),
  concept(COGNITION_ID, "Cognition", {
    classified_as: [
      { id: "http://vocab.getty.edu/aat/300054593", type: "Type", _label: "faculty" },
    ],
    identified_by: [
      { type: "Name", content: "Cognition" },
      {
        type: "Identifier",
        content: "sh85027742",
        classified_as: [
          { id: "http://vocab.getty.edu/aat/300404621", type: "Type", _label: "Subject heading" },
        ],
      },
    ],
    broader: [{ id: `${READER_BASE_URI}${LEARNING_ID}`, type: "Type" }],
    equivalent: [
      { id: "http://www.wikidata.org/entity/Q2200417", type: "Type" },
      { id: COGNITION_LCSH, type: "Type" },
    ],
    referred_to_by: [
      {
        type: "LinguisticObject",
        content: "Mental processes by which knowledge is acquired.",
        classified_as: [{ id: "http://vocab.getty.edu/aat/300435416", type: "Type" }],
      },
    ],
    representation: [
      {
        type: "VisualItem",
        digitally_shown_by: [
          {
            type: "DigitalObject",
            access_point: [
              { id: `${IMAGE_SERVICE}/full/max/0/default.jpg`, type: "DigitalObject" },
            ],
          },
        ],
      },
    ],
  }),
  concept(CONCEPT_LEARNING_ID, "Concept learning", {
    broader: [
      { id: `${READER_BASE_URI}${LEARNING_ID}`, type: "Type" },
      { id: OUTSIDE_CONCEPT, type: "Type" },
      { id: `${READER_BASE_URI}${COGNITION_ID}`, type: "Type" },
    ],
  }),
  concept(ELSEWHERE_ID, "Bone carving", {
    broader: [{ id: GETTY_CONCEPT, type: "Type" }],
  }),
  concept(PREFERRED_TERMS_ID, "preferred terms", {
    equivalent: [{ id: "http://vocab.getty.edu/aat/300404670", type: "Type" }],
  }),
];
