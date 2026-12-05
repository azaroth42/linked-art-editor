import { cleanup, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { BundleVocabulary, VocabBundle } from "../api/hooks/editing.ts";
import { stubFetch } from "../api/testing.ts";
import { stubLocaleFetch } from "../i18n/testing.ts";
import { eventClass, eventFields } from "./events.ts";
import { EventWidget } from "./EventWidget.tsx";
import { createScopedUndoManager } from "../crdt/useRecordDoc.ts";
import { AAT, BUNDLE, draft, ORIGIN, projected, renderWidget, slot } from "./testing.tsx";

const ACQUISITIONS = slot({
  id: "acquisitions",
  label: { en: "Changes of Ownership" },
  path: "changed_ownership_through[Acquisition]",
  widget: "event",
});

const DESTRUCTION = slot({
  id: "destroyed_by",
  label: { en: "Destruction" },
  path: "destroyed_by",
  widget: "event",
  multiple: false,
});

const ENCOUNTERS = slot({
  id: "encountered_by",
  label: { en: "Find Spot or Collecting Event" },
  path: "encountered_by[Encounter]",
  widget: "event",
});

const RELATIONSHIPS = slot({
  id: "attributed_by",
  label: { en: "Other Relationships" },
  path: "attributed_by[AttributeAssignment]",
  widget: "event",
});

const ACTIVITIES = slot({
  id: "carried_out",
  label: { en: "Activities Carried Out" },
  path: "carried_out[Activity]",
  widget: "event",
});
const PROFESSIONAL = `${AAT}300393177`;
const EXHIBITION = `${AAT}300054766`;
const PAINTER = `${AAT}300025136`;
const OCCUPATION = `${AAT}300263369`;
const ACTIVITY_TYPES: BundleVocabulary = {
  id: "vocab:activity_types",
  version: 1,
  label: { en: "Activity types" },
  mode: "enumerated",
  enforcement: "extensible",
  terms: [
    [PROFESSIONAL, "Professional Activity"],
    [EXHIBITION, "Exhibition"],
  ].map(([uri = "", label = ""]) => ({
    uri,
    label: { en: label },
    default_label: label,
    is_default: false,
    deprecated: false,
  })),
};
const ACTIVITY_BUNDLE: VocabBundle = {
  ...BUNDLE,
  vocabularies: [...BUNDLE.vocabularies, ACTIVITY_TYPES],
  bindings: [
    ...BUNDLE.bindings,
    {
      entity_class: "Person",
      property_path: "carried_out[Activity].classified_as",
      vocabulary_id: ACTIVITY_TYPES.id,
      enforcement: null,
      effective_enforcement: "extensible",
    },
  ],
};

beforeEach(stubLocaleFetch);
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("event fields", () => {
  it("takes the node class from the filter, else from the single-valued property", () => {
    expect(eventClass("changed_ownership_through[Acquisition]")).toBe("Acquisition");
    expect(eventClass("destroyed_by")).toBe("Destruction");
    expect(eventClass("formed_by")).toBe("Formation");
    expect(eventClass("used_for")).toBeNull();
  });

  it("follows the schema: no actors on a destruction or a dissolution", () => {
    expect(eventFields("Destruction")).not.toContain("carried_out_by");
    expect(eventFields("Dissolution")).not.toContain("carried_out_by");
    expect(eventFields("Formation")).toContain("carried_out_by");
    expect(eventFields("Acquisition")).toContain("transferred_title_to");
    expect(eventFields("Right")).toEqual(["classified_as", "identified_by", "possessed_by"]);
    // Issue #198: the find spot first (89% of LUX specimens), then collector, date and type.
    expect(eventFields("Encounter")).toEqual([
      "took_place_at",
      "carried_out_by",
      "timespan",
      "classified_as",
    ]);
    expect(eventFields(null)).toEqual([
      "classified_as",
      "carried_out_by",
      "timespan",
      "took_place_at",
    ]);
  });
});

describe("EventWidget", () => {
  it("adds an acquisition with from, to, date and place", async () => {
    const user = userEvent.setup();
    const doc = draft();
    renderWidget(<EventWidget slot={ACQUISITIONS} base={null} />, doc);
    await user.click(await screen.findByRole("button", { name: "Add to Changes of Ownership" }));
    expect(projected(doc).changed_ownership_through).toEqual([
      { type: "Acquisition", id: "<node>" },
    ]);
    const name = "Changes of Ownership 1";
    for (const field of [
      `Type (${name})`,
      `Ownership from (${name})`,
      `Ownership to (${name})`,
      `Carried out by (${name})`,
      `Place (${name})`,
    ]) {
      expect(screen.getByRole("group", { name: field })).toBeTruthy();
    }
    expect(screen.getByLabelText(`Date (${name})`)).toBeTruthy();
    await user.click(screen.getByRole("button", { name: `Remove ${name}` }));
    expect(projected(doc).changed_ownership_through).toBeUndefined();
  });

  it("adds a find spot or collecting event: an Encounter, in one undo step (issue #198)", async () => {
    const user = userEvent.setup();
    const doc = draft();
    const undo = createScopedUndoManager(doc, ORIGIN);
    renderWidget(<EventWidget slot={ENCOUNTERS} base={null} />, doc);
    await user.click(
      await screen.findByRole("button", { name: "Add find spot or collecting event" }),
    );
    expect(projected(doc).encountered_by).toEqual([{ type: "Encounter", id: "<node>" }]);
    const name = "Find Spot or Collecting Event 1";
    const groups = [`Find spot (${name})`, `Found or collected by (${name})`, `Type (${name})`].map(
      (field) => screen.getByRole("group", { name: field }),
    );
    const date = screen.getByLabelText(`Date (${name})`);
    // In form order: find spot, collector, date, type.
    const follows = (first: Node, second: Node) =>
      (first.compareDocumentPosition(second) & Node.DOCUMENT_POSITION_FOLLOWING) !== 0;
    const [place, collector, type] = groups;
    expect(place && collector && follows(place, collector)).toBe(true);
    expect(collector && follows(collector, date)).toBe(true);
    expect(type && follows(date, type)).toBe(true);
    undo.undo();
    expect(projected(doc).encountered_by).toBeUndefined();
  });

  it("keeps everything else of a LUX collecting event while its collectors change", async () => {
    const user = userEvent.setup();
    const encounter = {
      type: "Encounter",
      _label: "Collecting Event",
      timespan: {
        type: "TimeSpan",
        identified_by: [{ type: "Name", content: "1896-09-19" }],
        begin_of_the_begin: "1896-09-19T00:00:00Z",
        end_of_the_end: "1896-09-19T23:59:59Z",
        _seconds_since_epoch_begin_of_the_begin: -2312582400,
      },
      took_place_at: [
        { id: "https://lux.example/place/vp-05082", type: "Place", _label: "VP.05082" },
      ],
      carried_out_by: [
        { id: "https://lux.example/person/hatcher", type: "Person", _label: "J. B. Hatcher" },
        { id: "https://lux.example/group/peabody", type: "Group", _label: "Peabody Expedition" },
      ],
      used_object_of_type: [{ id: "https://lux.example/concept/net", type: "Type", _label: "net" }],
    };
    const doc = draft({ encountered_by: [encounter] });
    renderWidget(<EventWidget slot={ENCOUNTERS} base={null} />, doc);
    const collectors = await screen.findByRole("group", {
      name: "Found or collected by (Find Spot or Collecting Event 1)",
    });
    await user.click(within(collectors).getByRole("button", { name: "Remove Peabody Expedition" }));
    const [kept] = projected(doc).encountered_by as Record<string, unknown>[];
    const { id, ...rest } = kept ?? {};
    expect(id).toBe("<node>");
    expect(JSON.parse(JSON.stringify(rest).replaceAll(',"id":"<node>"', ""))).toEqual({
      ...encounter,
      carried_out_by: [encounter.carried_out_by[0]],
    });
  });

  it("edits a right's type and holder, not an event's date or place (issue #204)", async () => {
    const user = userEvent.setup();
    const doc = draft();
    const rights = slot({
      id: "subject_to",
      label: { en: "Rights" },
      path: "subject_to[Right]",
      widget: "event",
    });
    renderWidget(<EventWidget slot={rights} base={null} />, doc);
    await user.click(await screen.findByRole("button", { name: "Add to Rights" }));
    expect(projected(doc).subject_to).toEqual([{ type: "Right", id: "<node>" }]);
    expect(screen.getByRole("group", { name: "Type (Rights 1)" })).toBeTruthy();
    expect(screen.getByRole("group", { name: "Held by (Rights 1)" })).toBeTruthy();
    expect(screen.queryByLabelText("Date (Rights 1)")).toBeNull();
    expect(screen.queryByRole("group", { name: "Place (Rights 1)" })).toBeNull();
    expect(screen.getByRole("textbox", { name: "Name (Rights 1)" })).toHaveProperty("value", "");
  });

  it("edits a right's licence from the slot's Value Set and its display name", async () => {
    // Issue #205: an image's rights as the linked.art Rights page and YUAG/LUX write them, a
    // Right typed by a Creative Commons or RightsStatements.org URI with a Name.
    stubFetch({ "GET /api/vocab/entity-labels": () => Response.json([]) });
    const user = userEvent.setup();
    const cc0 = "https://creativecommons.org/publicdomain/zero/1.0/";
    const inCopyright = "http://rightsstatements.org/vocab/InC/1.0/";
    const rightTypes: BundleVocabulary = {
      id: "vocab:right_types",
      version: 1,
      label: { en: "Rights and licences" },
      mode: "enumerated",
      enforcement: "advisory",
      terms: [
        [cc0, "Public Domain (CC0)"],
        ["https://creativecommons.org/publicdomain/mark/1.0/", "Public Domain Mark"],
        ["https://creativecommons.org/licenses/by/4.0/", "CC BY 4.0"],
        ["https://creativecommons.org/licenses/by-sa/4.0/", "CC BY-SA 4.0"],
        ["https://creativecommons.org/licenses/by-nc/4.0/", "CC BY-NC 4.0"],
        ["https://creativecommons.org/licenses/by-nd/4.0/", "CC BY-ND 4.0"],
        [inCopyright, "In Copyright"],
      ].map(([uri = "", label = ""]) => ({
        uri,
        label: { en: label },
        default_label: label,
        is_default: false,
        deprecated: false,
      })),
    };
    const doc = draft({
      type: "VisualItem",
      subject_to: [
        {
          type: "Right",
          _label: "Copyright of Visual Work",
          classified_as: [{ id: cc0, type: "Type", _label: "Public Domain" }],
          identified_by: [{ type: "Name", content: "Public Domain" }],
        },
      ],
    });
    const rights = slot({
      id: "subject_to",
      label: { en: "Rights" },
      path: "subject_to[Right]",
      widget: "event",
      value_set: rightTypes.id,
    });
    renderWidget(<EventWidget slot={rights} base={null} />, doc, {
      bundle: { ...BUNDLE, vocabularies: [...BUNDLE.vocabularies, rightTypes] },
      recordClass: "VisualItem",
    });

    // The licence is on the set's card, not a concept search; the name is a text field.
    const type = await screen.findByRole("group", { name: "Type (Rights 1)" });
    expect(screen.queryByRole("combobox", { name: "Search to add to Type (Rights 1)" })).toBeNull();
    expect(await within(type).findByRole("button", { name: /Remove Public Domain/ })).toBeTruthy();
    const name = screen.getByRole("textbox", { name: "Name (Rights 1)" });
    expect(name).toHaveProperty("value", "Public Domain");

    // Another licence from the list, by keyboard, and a new name.
    await user.click(within(type).getByRole("button", { name: /Remove Public Domain/ }));
    const search = within(type).getByRole("combobox", { name: /Search terms for/ });
    await user.click(search);
    await user.type(search, "In Copy");
    await user.keyboard("{ArrowDown}{Enter}");
    await user.clear(name);
    await user.type(name, "In Copyright");
    expect(projected(doc).subject_to).toEqual([
      {
        type: "Right",
        id: "<node>",
        _label: "Copyright of Visual Work",
        classified_as: [{ id: inCopyright, type: "Type" }],
        identified_by: [{ type: "Name", id: "<node>", content: "In Copyright" }],
      },
    ]);

    // Clearing the name removes it: an empty name would not validate (LAE-RULE-003).
    await user.clear(name);
    expect(projected(doc).subject_to).toEqual([
      {
        type: "Right",
        id: "<node>",
        _label: "Copyright of Visual Work",
        classified_as: [{ id: inCopyright, type: "Type" }],
      },
    ]);
  });

  it("reaches through a single destruction, which has no actors", async () => {
    const doc = draft();
    renderWidget(<EventWidget slot={DESTRUCTION} base={null} />, doc);
    const fieldset = await screen.findByRole("group", { name: "Destruction" });
    expect(within(fieldset).queryByRole("group", { name: /Carried out by/ })).toBeNull();
    expect(within(fieldset).getByRole("group", { name: "Place (Destruction)" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: /^Add to/ })).toBeNull();
  });

  it("edits what an attribute assignment relates and how", async () => {
    const user = userEvent.setup();
    const doc = draft({
      attributed_by: [{ type: "AttributeAssignment", assigned_property: "member_of" }],
    });
    renderWidget(<EventWidget slot={RELATIONSHIPS} base={null} />, doc);
    const property = await screen.findByRole("combobox", {
      name: "Relationship (Other Relationships 1)",
    });
    expect(property).toHaveProperty("value", "member_of");
    await user.selectOptions(property, "shows");
    expect(projected(doc).attributed_by).toEqual([
      { type: "AttributeAssignment", id: "<node>", assigned_property: "shows" },
    ]);
    expect(
      screen.getByRole("combobox", { name: "Search to add to Related to (Other Relationships 1)" }),
    ).toBeTruthy();
    // "Not set" removes the property.
    await user.selectOptions(property, "");
    expect(projected(doc).attributed_by).toEqual([{ type: "AttributeAssignment", id: "<node>" }]);
  });

  it("offers the properties the schema allows on the record's class, and only those", async () => {
    // Owner decision A3: a fixed list, the properties in the schema (`schemaProperties.json`).
    const doc = draft({ attributed_by: [{ type: "AttributeAssignment" }] });
    renderWidget(<EventWidget slot={RELATIONSHIPS} base={null} />, doc);
    const property = await screen.findByRole("combobox", {
      name: "Relationship (Other Relationships 1)",
    });
    const options = within(property)
      .getAllByRole("option")
      .map((option) => option.getAttribute("value"));
    expect(options[0]).toBe("");
    expect(options).toContain("produced_by");
    expect(options).toContain("made_of");
    expect(options).not.toContain("part");
    expect(options).not.toContain("born");
    expect(options).not.toContain("_label");
    // On a person's assignments, a person's properties.
    cleanup();
    renderWidget(
      <EventWidget slot={RELATIONSHIPS} base={null} />,
      draft({ type: "Person", attributed_by: [{ type: "AttributeAssignment" }] }),
      { recordClass: "Person" },
    );
    const personal = await screen.findByRole("combobox", {
      name: "Relationship (Other Relationships 1)",
    });
    const personOptions = within(personal)
      .getAllByRole("option")
      .map((option) => option.getAttribute("value"));
    expect(personOptions).toContain("born");
    expect(personOptions).not.toContain("produced_by");
  });

  it("keeps a relationship outside the list and shows it as such", async () => {
    const doc = draft({
      attributed_by: [{ type: "AttributeAssignment", assigned_property: "part" }],
    });
    renderWidget(<EventWidget slot={RELATIONSHIPS} base={null} />, doc);
    const property = await screen.findByRole("combobox", {
      name: "Relationship (Other Relationships 1)",
    });
    expect(property).toHaveProperty("value", "part");
    expect(
      within(property).getByRole("option", { name: "part (not a property of this class)" }),
    ).toBeTruthy();
    expect(projected(doc).attributed_by).toEqual([
      { type: "AttributeAssignment", id: "<node>", assigned_property: "part" },
    ]);
  });

  it("records an earlier attribution of the object as a production its agents carried out", async () => {
    // The object was formerly said to be produced by a production Rembrandt carried out:
    // assigned_property produced_by, the assigned value an embedded Production.
    const user = userEvent.setup();
    const rembrandt = "https://data.test/id/rembrandt";
    const doc = draft({
      attributed_by: [
        { type: "AttributeAssignment", identified_by: [{ type: "Name", content: "Earlier" }] },
      ],
    });
    renderWidget(<EventWidget slot={RELATIONSHIPS} base={null} />, doc);
    const property = await screen.findByRole("combobox", {
      name: "Relationship (Other Relationships 1)",
    });
    expect(
      screen.queryByRole("combobox", { name: "Search to add to Made by (Other Relationships 1)" }),
    ).toBeNull();
    expect(screen.getByRole("textbox", { name: "Name (Other Relationships 1)" })).toHaveProperty(
      "value",
      "Earlier",
    );
    await user.selectOptions(property, "produced_by");
    const agents = await screen.findByRole("combobox", {
      name: "Search to add to Made by (Other Relationships 1)",
    });
    await user.type(agents, rembrandt);
    await user.click(await screen.findByRole("option", { name: `Link to ${rembrandt} as Person` }));
    const assignment = (projected(doc).attributed_by as Record<string, unknown>[])[0];
    expect(assignment).toEqual({
      type: "AttributeAssignment",
      id: "<node>",
      identified_by: [{ type: "Name", id: "<node>", content: "Earlier" }],
      assigned_property: "produced_by",
      assigned: [
        {
          type: "Production",
          id: "<node>",
          carried_out_by: [{ id: rembrandt, type: "Person" }],
        },
      ],
    });
    // Removing the only agent removes the production it was all of, in the same undo step.
    await user.click(screen.getByRole("button", { name: `Remove ${rembrandt}` }));
    expect((projected(doc).attributed_by as Record<string, unknown>[])[0]).toEqual({
      type: "AttributeAssignment",
      id: "<node>",
      identified_by: [{ type: "Name", id: "<node>", content: "Earlier" }],
      assigned_property: "produced_by",
    });
  });

  it("shows an Occupation card next to the activity types when occupation is bound too", async () => {
    // Issue #213 as seeded: `vocab:occupation` shares the path, so an occupation typed as one
    // is on the Occupation card and an unknown value under Other classifications.
    stubFetch({ "GET /api/vocab/entity-labels": () => Response.json([]) });
    const occupation: BundleVocabulary = {
      id: "vocab:occupation",
      version: 1,
      label: { en: "Occupation" },
      mode: "rule",
      enforcement: "extensible",
      rule: { metatype_uris: [OCCUPATION], broader_roots: [], exclusions: [], classes: [] },
      terms: [],
    };
    const bundle: VocabBundle = {
      ...ACTIVITY_BUNDLE,
      vocabularies: [...ACTIVITY_BUNDLE.vocabularies, occupation],
      bindings: [
        ...ACTIVITY_BUNDLE.bindings,
        {
          entity_class: "Person",
          property_path: "carried_out[Activity].classified_as",
          vocabulary_id: occupation.id,
          enforcement: null,
          effective_enforcement: "extensible",
        },
      ],
    };
    const unknown = "https://example.org/concept/unknown";
    const doc = draft({
      type: "Person",
      carried_out: [
        {
          type: "Activity",
          classified_as: [
            { id: PROFESSIONAL, type: "Type" },
            { id: PAINTER, type: "Type", classified_as: [{ id: OCCUPATION, type: "Type" }] },
            { id: unknown, type: "Type" },
          ],
        },
      ],
    });
    renderWidget(<EventWidget slot={ACTIVITIES} base={null} />, doc, {
      bundle,
      recordClass: "Person",
    });
    const name = "Activities Carried Out 1";
    const type = await screen.findByRole("group", { name: `Type (${name})` });
    expect(within(type).getByRole("button", { name: "Professional Activity" })).toHaveProperty(
      "ariaPressed",
      "true",
    );
    const card = screen.getByRole("group", { name: "Occupation" });
    expect(await within(card).findByRole("button", { name: `Remove ${PAINTER}` })).toBeTruthy();
    const other = await screen.findByRole("group", { name: "Other classifications" });
    expect(within(other).getByRole("button", { name: `Remove ${unknown}` })).toBeTruthy();
  });

  it("offers the activity types bound to the node's type, not a concept search", async () => {
    // `vocab:activity_types` alone on Person `carried_out[Activity].classified_as` claims every
    // value there (ADR-0048).
    const requests = stubFetch({ "GET /api/vocab/entity-labels": () => Response.json([]) });
    const user = userEvent.setup();
    const doc = draft({
      type: "Person",
      carried_out: [{ type: "Activity", classified_as: [{ id: PAINTER, type: "Type" }] }],
    });
    renderWidget(<EventWidget slot={ACTIVITIES} base={null} />, doc, {
      bundle: ACTIVITY_BUNDLE,
      recordClass: "Person",
    });
    const name = "Activities Carried Out 1";
    const card = await screen.findByRole("group", { name: `Type (${name})` });
    expect(screen.queryByRole("combobox", { name: `Search to add to Type (${name})` })).toBeNull();
    // A value outside the set is on the set's card (validation flags it there), not elsewhere.
    expect(await within(card).findByRole("button", { name: PAINTER })).toHaveProperty(
      "ariaPressed",
      "true",
    );
    expect(screen.queryByRole("group", { name: "Other classifications" })).toBeNull();
    await user.click(within(card).getByRole("button", { name: "Professional Activity" }));
    expect(projected(doc).carried_out).toEqual([
      {
        type: "Activity",
        id: "<node>",
        classified_as: [
          { id: PAINTER, type: "Type" },
          { id: PROFESSIONAL, type: "Type" },
        ],
      },
    ]);
    expect(requests.some((request) => request.url.includes(encodeURIComponent(PAINTER)))).toBe(
      true,
    );
  });

  it("keeps a concept search for an event type without a Value Set", async () => {
    const doc = draft({ type: "Person", carried_out: [{ type: "Activity" }] });
    renderWidget(<EventWidget slot={ACTIVITIES} base={null} />, doc, { recordClass: "Person" });
    expect(
      await screen.findByRole("combobox", {
        name: "Search to add to Type (Activities Carried Out 1)",
      }),
    ).toBeTruthy();
  });
});
