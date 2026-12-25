import { cleanup, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as Y from "yjs";

import type { BundleVocabulary, VocabBundle } from "../api/hooks/editing.ts";
import { stubFetch } from "../api/testing.ts";
import { hydrate } from "../crdt/hydrate.ts";
import { recordMap } from "../crdt/project.ts";
import { stubLocaleFetch } from "../i18n/testing.ts";
import {
  isOfKind,
  newActivity,
  PROFESSIONAL_ACTIVITY_KIND,
  PUBLICATION_KIND,
} from "./activityKinds.ts";
import { ProfessionalActivityWidget } from "./ProfessionalActivityWidget.tsx";
import { AAT, BUNDLE, ORIGIN, projected, RECORD_URI, renderWidget, slot } from "./testing.tsx";
import { NOTHING_KNOWN } from "../vocab/concepts.ts";

// Issues #199 and #200 (docs/pattern-ranking.md, Wave 3 item 12): the professional activity of a
// person or group, `carried_out` an Activity classified as Professional Activities
// (aat:300393177) with when and where they were active (linked.art Actors page, "Active Dates").

const PROFESSIONAL = `${AAT}300393177`;
const EXHIBITION = `${AAT}300054766`;
const PAINTER = `${AAT}300025136`;
const OCCUPATION = `${AAT}300263369`;
const EDTF = "http://id.loc.gov/datatypes/edtf";
const AMSTERDAM = "https://data.test/id/place-amsterdam";
const LUX_ACTIVE = "https://lux.collections.yale.edu/data/concept/11c48705";

const ACTIVITY = slot({
  id: "carried_out",
  label: { en: "Professional Activity" },
  path: "carried_out[Activity]",
  widget: "professional_activity",
  value_set: "vocab:activity_types",
});

function term(uri: string, label: string) {
  return { uri, label: { en: label }, default_label: label, is_default: false, deprecated: false };
}

const ACTIVITY_TYPES: BundleVocabulary = {
  id: "vocab:activity_types",
  version: 1,
  label: { en: "Activity types" },
  mode: "enumerated",
  enforcement: "extensible",
  terms: [term(PROFESSIONAL, "Professional Activity"), term(EXHIBITION, "Exhibition")],
};

const OCCUPATIONS: BundleVocabulary = {
  id: "vocab:occupation",
  version: 1,
  label: { en: "Occupation" },
  mode: "rule",
  enforcement: "extensible",
  rule: { metatype_uris: [OCCUPATION], broader_roots: [], exclusions: [], classes: [] },
  terms: [],
};

/** The bundle as seeded: both Value Sets bound on Person `carried_out[Activity].classified_as`. */
const WITH_ACTIVITIES: VocabBundle = {
  ...BUNDLE,
  vocabularies: [...BUNDLE.vocabularies, ACTIVITY_TYPES, OCCUPATIONS],
  bindings: [
    ...BUNDLE.bindings,
    ...[ACTIVITY_TYPES, OCCUPATIONS].map((vocabulary) => ({
      entity_class: "Person",
      property_path: "carried_out[Activity].classified_as",
      vocabulary_id: vocabulary.id,
      enforcement: null,
      effective_enforcement: "extensible" as const,
    })),
  ],
};

function person(content: Record<string, unknown> = {}): Y.Doc {
  return hydrate({ id: RECORD_URI, type: "Person", ...content });
}

function render(doc: Y.Doc) {
  return renderWidget(<ProfessionalActivityWidget slot={ACTIVITY} base={null} />, doc, {
    recordClass: "Person",
    bundle: WITH_ACTIVITIES,
  });
}

function undoManager(doc: Y.Doc): Y.UndoManager {
  return new Y.UndoManager(recordMap(doc), { trackedOrigins: new Set([ORIGIN]) });
}

function activities(doc: Y.Doc): Record<string, unknown>[] {
  return (projected(doc).carried_out ?? []) as Record<string, unknown>[];
}

beforeEach(() => {
  stubLocaleFetch();
  stubFetch({
    "GET /api/vocab/entity-labels": () => Response.json([]),
    "GET /api/search/autocomplete": () => Response.json([]),
  });
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("ProfessionalActivityWidget (issues #199, #200)", () => {
  it("adds a professional activity, typed, in one undo step, from the keyboard", async () => {
    const user = userEvent.setup();
    const doc = person();
    const undo = undoManager(doc);
    render(doc);
    (await screen.findByRole("button", { name: "Add professional activity" })).focus();
    await user.keyboard("{Enter}");
    expect(activities(doc)).toEqual([
      { id: "<node>", type: "Activity", classified_as: [{ id: PROFESSIONAL, type: "Type" }] },
    ]);
    expect(undo.undoStack).toHaveLength(1);
    const entry = screen.getByTestId("professional-activity-entry");
    // The person carried it out: no agents of its own; when and where they were active.
    expect(within(entry).queryByRole("group", { name: /Carried out by/ })).toBeNull();
    expect(within(entry).getByLabelText("Active (Professional activity 1)")).toBeTruthy();
    expect(
      within(entry).getByRole("group", { name: "Active in (Professional activity 1)" }),
    ).toBeTruthy();
    expect(
      await within(entry).findByRole("button", { name: "Professional Activity", pressed: true }),
    ).toBeTruthy();
    // The occupation card is there for a more specific type (Painter).
    expect(within(entry).getByRole("group", { name: "Occupation" })).toBeTruthy();
    undo.undo();
    expect(projected(doc).carried_out).toBeUndefined();
  });

  it("writes when and where the person was active, as linked.art documents it", async () => {
    const user = userEvent.setup();
    const doc = person();
    render(doc);
    await user.click(await screen.findByRole("button", { name: "Add professional activity" }));
    await user.type(screen.getByLabelText("Active (Professional activity 1)"), "1631/1669");
    await user.tab();
    await user.type(
      screen.getByRole("combobox", {
        name: "Search to add to Active in (Professional activity 1)",
      }),
      AMSTERDAM,
    );
    await user.click(await screen.findByRole("option", { name: `Link to ${AMSTERDAM} as Place` }));
    expect(activities(doc)).toEqual([
      {
        id: "<node>",
        type: "Activity",
        classified_as: [{ id: PROFESSIONAL, type: "Type" }],
        timespan: {
          id: "<node>",
          type: "TimeSpan",
          begin_of_the_begin: "1631-01-01T00:00:00Z",
          end_of_the_end: "1669-12-31T23:59:59Z",
          identified_by: [
            {
              id: "<node>",
              type: "Name",
              content: "1631/1669",
              classified_as: [{ id: EDTF, type: "Type" }],
            },
          ],
        },
        took_place_at: [{ id: AMSTERDAM, type: "Place" }],
      },
    ]);
  });

  it("adds another activity untyped, with who else carried it out", async () => {
    const user = userEvent.setup();
    const doc = person();
    render(doc);
    await user.click(await screen.findByRole("button", { name: "Add other activity" }));
    expect(activities(doc)).toEqual([{ id: "<node>", type: "Activity" }]);
    expect(screen.getByRole("group", { name: "Carried out by (Activity 1)" })).toBeTruthy();
    expect(screen.getByLabelText("Date (Activity 1)")).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Remove Activity 1" }));
    expect(projected(doc).carried_out).toBeUndefined();
  });

  it("reads the LUX and linked.art shapes without writing", async () => {
    const doc = person({
      carried_out: [
        {
          type: "Activity",
          timespan: {
            type: "TimeSpan",
            begin_of_the_begin: "1760-10-31T00:00:00Z",
            end_of_the_end: "1849-05-10T00:00:00Z",
            _seconds_since_epoch_begin_of_the_begin: -6600700800,
          },
          classified_as: [
            {
              id: LUX_ACTIVE,
              type: "Type",
              _label: "Professional Activities",
              equivalent: [{ id: PROFESSIONAL, type: "Type", _label: "Professional Activities" }],
            },
          ],
        },
        {
          type: "Activity",
          _label: "Active Dates",
          classified_as: [
            { id: PROFESSIONAL, type: "Type", _label: "Professional Activities" },
            { id: PAINTER, type: "Type", _label: "Painter" },
          ],
        },
        { type: "Activity", classified_as: [{ id: EXHIBITION, type: "Type" }] },
      ],
    });
    const before = projected(doc);
    let updates = 0;
    doc.on("update", () => {
      updates += 1;
    });
    render(doc);
    const entries = await screen.findAllByTestId("professional-activity-entry");
    expect(entries).toHaveLength(3);
    const [lux, linkedArt, other] = entries as [HTMLElement, HTMLElement, HTMLElement];
    // LUX's own concept names aat:300393177 as an equivalent: a professional activity.
    expect(within(lux).getByLabelText("Active (Professional activity 1)")).toHaveProperty(
      "value",
      "",
    );
    expect(within(linkedArt).getByLabelText("Active (Professional activity 2)")).toBeTruthy();
    expect(within(other).getByRole("group", { name: "Carried out by (Activity 3)" })).toBeTruthy();
    expect(updates).toBe(0);
    expect(projected(doc)).toEqual(before);
  });
});

describe("activityKinds.ts", () => {
  it("recognises an activity by its type or an equivalent of it", () => {
    expect(
      isOfKind(newActivity(PROFESSIONAL_ACTIVITY_KIND), PROFESSIONAL_ACTIVITY_KIND, NOTHING_KNOWN),
    ).toBe(true);
    expect(isOfKind(newActivity(PROFESSIONAL_ACTIVITY_KIND), PUBLICATION_KIND, NOTHING_KNOWN)).toBe(
      false,
    );
    const lux = {
      type: "Activity",
      classified_as: [{ id: LUX_ACTIVE, type: "Type", equivalent: [{ id: PROFESSIONAL }] }],
    };
    expect(isOfKind(lux, PROFESSIONAL_ACTIVITY_KIND, NOTHING_KNOWN)).toBe(true);
    expect(isOfKind({ type: "Activity" }, PROFESSIONAL_ACTIVITY_KIND, NOTHING_KNOWN)).toBe(false);
    expect(isOfKind(null, PROFESSIONAL_ACTIVITY_KIND, NOTHING_KNOWN)).toBe(false);
  });
});
