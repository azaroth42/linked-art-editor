/** Existing values before empty entry fields (issue #361). */
import { act, cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import * as Y from "yjs";

import type { ProfileSlot, UiProfile } from "../api/hooks/editing.ts";
import { type Handler, stubFetch } from "../api/testing.ts";
import { hydrate } from "../crdt/hydrate.ts";
import { addNode, addReference } from "../crdt/paths.ts";
import { recordMap } from "../crdt/project.ts";
import { AAT, BUNDLE, draft, ORIGIN, RECORD_URI, renderWidget, slot } from "../widgets/testing.tsx";
import { ProfileRenderer } from "./ProfileRenderer.tsx";
import { slotHasValue } from "./valuesFirst.ts";
import { NOTHING_KNOWN } from "../vocab/concepts.ts";

const PAINTING = { id: `${AAT}300033618`, type: "Type" };
const BAROQUE = { id: `${AAT}300021140`, type: "Type" };
const JOURNALS = { id: "https://lux.example/concept/journals", type: "Type", _label: "Journals" };
const FACTS = "GET /api/vocab/entity-labels";
const REMOTE = { test: "remote" };

const NAMES = slot({ id: "names", path: "identified_by[Name]", widget: "langtext" });
const IDENTIFIERS = slot({
  id: "identifiers",
  path: "identified_by[Identifier]",
  widget: "identifier",
});
const TYPE_OF_WORK = slot({
  id: "type_of_work",
  label: { en: "Type of Work" },
  path: "classified_as",
  widget: "classification",
  value_set: "vocab:type_of_work",
});
const PLACE = slot({ id: "place", path: "current_location", widget: "entity_ref" });
const OWNER = slot({ id: "owner", path: "current_owner", widget: "entity_ref" });
const KEEPER = slot({ id: "keeper", path: "current_custodian", widget: "entity_ref" });

function profile(sections: Record<string, ProfileSlot[]>, advanced: string[] = []): UiProfile {
  return {
    class: "HumanMadeObject",
    version: 1,
    sections: Object.entries(sections).map(([id, slots]) => ({
      id,
      label: { en: id },
      advanced: advanced.includes(id),
      slots,
    })),
  } as UiProfile;
}

function form(uiProfile: UiProfile, doc: Y.Doc, ready = true, disabled = false) {
  return (
    <ProfileRenderer
      profile={uiProfile}
      known={NOTHING_KNOWN}
      doc={doc}
      origin={ORIGIN}
      disabled={disabled}
      ready={ready}
      bundle={BUNDLE}
      refLabels={new Map()}
    />
  );
}

/** The ids of the slots in DOM order, with `--` for the divider. */
function slotsShown(): (string | undefined)[] {
  return [...document.querySelectorAll<HTMLElement>("[data-slot], [data-testid=more-fields]")].map(
    (element) => element.dataset.slot ?? "--",
  );
}

/** The headings of a section's cards in DOM order, with the divider's text. */
function cardsShown(section: string): string[] {
  const found = document.querySelector(`[data-section="${section}"]`);
  return [...(found?.querySelectorAll("legend, [data-testid=more-fields]") ?? [])].map(
    (element) => element.textContent ?? "",
  );
}

const noFacts: Handler = () => Response.json([]);

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("the slots of a section", () => {
  const SLOTS = profile({ holding: [PLACE, OWNER, KEEPER], naming: [NAMES, IDENTIFIERS] });

  it("puts those with a value first, in the profile's order, and leaves the sections", async () => {
    stubFetch({});
    const doc = draft({
      current_owner: [{ id: "https://example.org/a", type: "Group" }],
      current_custodian: [{ id: "https://example.org/b", type: "Group" }],
      identified_by: [{ type: "Identifier", content: "1.2" }],
    });
    renderWidget(form(SLOTS, doc), doc);
    await waitFor(() =>
      expect(slotsShown()).toEqual([
        "owner",
        "keeper",
        "--",
        "place",
        "identifiers",
        "--",
        "names",
      ]),
    );
    expect(
      [...document.querySelectorAll<HTMLElement>("[data-section]")].map((s) => s.dataset.section),
    ).toEqual(["holding", "naming"]);
  });

  it("does so for someone who may only read the draft", async () => {
    stubFetch({});
    const doc = draft({ identified_by: [{ type: "Identifier", content: "1.2" }] });
    renderWidget(form(profile({ naming: [NAMES, IDENTIFIERS] }), doc, true, true), doc);
    await waitFor(() => expect(slotsShown()).toEqual(["identifiers", "--", "names"]));
  });

  it("keeps the profile's order for an empty record and for a full section", async () => {
    stubFetch({});
    const doc = draft({
      identified_by: [
        { type: "Identifier", content: "1.2" },
        { type: "Name", content: "A vase" },
      ],
    });
    renderWidget(form(SLOTS, doc), doc);
    await screen.findByText("naming");
    expect(slotsShown()).toEqual(["place", "owner", "keeper", "names", "identifiers"]);
  });

  it("moves nothing while someone types, nor when a field is emptied", async () => {
    stubFetch({});
    const user = userEvent.setup();
    const doc = draft({ identified_by: [{ type: "Identifier", content: "1.2" }] });
    renderWidget(form(SLOTS, doc), doc);
    const order = ["place", "owner", "keeper", "identifiers", "--", "names"];
    await waitFor(() => expect(slotsShown()).toEqual(order));

    await user.click(screen.getByRole("button", { name: "Add to Names" }));
    await user.type(await screen.findByLabelText("Names 1"), "A vase");
    expect(slotHasValue(doc, NAMES)).toBe(true);
    expect(slotsShown()).toEqual(order);
    expect(document.activeElement).toBe(screen.getByLabelText("Names 1"));

    await user.click(screen.getByRole("button", { name: "Remove Identifiers 1" }));
    expect(slotHasValue(doc, IDENTIFIERS)).toBe(false);
    expect(slotsShown()).toEqual(order);
  });

  it("shows a collaborator's value in place, and first once the record is opened again", async () => {
    stubFetch({});
    const doc = draft({ current_owner: [{ id: "https://example.org/a", type: "Group" }] });
    const view = renderWidget(form(SLOTS, doc), doc);
    const order = ["owner", "--", "place", "keeper", "names", "identifiers"];
    await waitFor(() => expect(slotsShown()).toEqual(order));

    const other = new Y.Doc();
    Y.applyUpdate(other, Y.encodeStateAsUpdate(doc));
    addNode(other, "identified_by[Identifier]", { type: "Identifier", content: "9.9" }, {});
    addReference(other, "current_custodian", "https://example.org/b", { type: "Group" });
    act(() => Y.applyUpdate(doc, Y.encodeStateAsUpdate(other), REMOTE));
    expect(await screen.findByDisplayValue("9.9")).toBeTruthy();
    expect(slotsShown()).toEqual(order);

    view.unmount();
    renderWidget(form(SLOTS, doc), doc);
    await waitFor(() =>
      expect(slotsShown()).toEqual([
        "owner",
        "keeper",
        "--",
        "place",
        "identifiers",
        "--",
        "names",
      ]),
    );
  });

  it("decides when the draft has loaded, not on the empty document before", async () => {
    stubFetch({});
    const doc = new Y.Doc();
    const uiProfile = profile({ naming: [NAMES, IDENTIFIERS] });
    // Rendered by a parent that turns ready, as the editor page does.
    let load: () => void = () => undefined;
    function Page() {
      const [ready, setReady] = useState(false);
      load = () => setReady(true);
      return form(uiProfile, doc, ready);
    }
    renderWidget(<Page />, doc);
    await screen.findByText("naming");
    expect(slotsShown()).toEqual(["names", "identifiers"]);
    act(() => {
      hydrate(
        {
          id: RECORD_URI,
          type: "HumanMadeObject",
          identified_by: [{ type: "Identifier", content: "1.2" }],
        },
        undefined,
        { doc },
      );
      load();
    });
    await waitFor(() => expect(slotsShown()).toEqual(["identifiers", "--", "names"]));
  });

  it("moves nothing when the user started before the value lists arrived", async () => {
    stubFetch({});
    const user = userEvent.setup();
    const doc = draft({ identified_by: [{ type: "Identifier", content: "1.2" }] });
    let load: () => void = () => undefined;
    function Page() {
      const [ready, setReady] = useState(false);
      load = () => setReady(true);
      return form(profile({ naming: [NAMES, IDENTIFIERS] }), doc, ready);
    }
    renderWidget(<Page />, doc);
    await user.click(await screen.findByDisplayValue("1.2"));
    act(() => load());
    expect(slotsShown()).toEqual(["names", "identifiers"]);
    expect(document.activeElement).toBe(screen.getByDisplayValue("1.2"));
  });

  it("orders the details behind the button each time they are opened", async () => {
    stubFetch({});
    const user = userEvent.setup();
    const doc = draft({ current_owner: [{ id: "https://example.org/a", type: "Group" }] });
    renderWidget(form(profile({ more: [PLACE, OWNER, KEEPER] }, ["more"]), doc), doc);
    await user.click(await screen.findByRole("button", { name: "Add details (1 with a value)" }));
    await waitFor(() => expect(slotsShown()).toEqual(["owner", "--", "place", "keeper"]));
    act(() => {
      addReference(doc, "current_custodian", "https://example.org/b", { type: "Group" });
    });
    expect(slotsShown()).toEqual(["owner", "--", "place", "keeper"]);
    await user.click(screen.getByRole("button", { name: "Hide details" }));
    await user.click(screen.getByRole("button", { name: "Add details (2 with values)" }));
    await waitFor(() => expect(slotsShown()).toEqual(["owner", "keeper", "--", "place"]));
  });
});

describe("the count on Add details (issue #373)", () => {
  const REF = { id: "https://example.org/a", type: "Group" };
  const GENDER_LIKE = slot({
    id: "style",
    label: { en: "Style" },
    path: "classified_as",
    widget: "classification",
    value_set: "vocab:style",
    advanced: true,
  });

  /** The accessible names of the buttons that open or close details, in DOM order. */
  const buttons = () =>
    screen.getAllByRole("button", { name: /details/ }).map((button) => button.textContent);

  it("is not there when nothing behind the button holds a value", async () => {
    stubFetch({});
    const doc = draft({ identified_by: [{ type: "Name", content: "A vase" }] });
    renderWidget(form(profile({ naming: [NAMES], more: [PLACE, OWNER] }, ["more"]), doc), doc);
    expect(await screen.findByRole("button", { name: "Add details" })).toBeTruthy();
    expect(buttons()).toEqual(["Add details"]);
  });

  it("counts fields, not values, for each section, also in a read-only draft", async () => {
    stubFetch({});
    const doc = draft({
      current_owner: [REF, { id: "https://example.org/b", type: "Group" }],
      identified_by: [
        { type: "Name", content: "A vase" },
        { type: "Identifier", content: "1.2" },
      ],
    });
    const uiProfile = profile({ holding: [PLACE, OWNER, KEEPER], naming: [NAMES, IDENTIFIERS] }, [
      "holding",
      "naming",
    ]);
    renderWidget(form(uiProfile, doc, true, true), doc);
    expect(
      await screen.findByRole("button", { name: "Add details (1 with a value)" }),
    ).toBeTruthy();
    expect(buttons()).toEqual(["Add details (1 with a value)", "Add details (2 with values)"]);
  });

  it("follows the document, a collaborator's change included, and opens nothing", async () => {
    stubFetch({});
    const user = userEvent.setup();
    const doc = draft();
    renderWidget(form(profile({ more: [PLACE, OWNER, KEEPER] }, ["more"]), doc), doc);
    const button = await screen.findByRole("button", { name: "Add details" });

    const other = new Y.Doc();
    Y.applyUpdate(other, Y.encodeStateAsUpdate(doc));
    addReference(other, "current_custodian", REF.id, { type: "Group" });
    act(() => Y.applyUpdate(doc, Y.encodeStateAsUpdate(other), REMOTE));
    expect(buttons()).toEqual(["Add details (1 with a value)"]);
    act(() => {
      addReference(doc, "current_owner", REF.id, { type: "Group" });
    });
    expect(buttons()).toEqual(["Add details (2 with values)"]);
    expect(screen.getByRole("button", { name: "Add details (2 with values)" })).toBe(button);
    expect(button.getAttribute("aria-expanded")).toBe("false");
    act(() => {
      recordMap(doc).forEach((_value, key) => {
        if (key.includes("current_")) {
          recordMap(doc).delete(key);
        }
      });
    });
    expect(buttons()).toEqual(["Add details"]);

    await user.click(button);
    expect(await screen.findByRole("button", { name: "Hide details" })).toBe(button);
  });

  it("counts an advanced classification by its own values, once their facts are here", async () => {
    // As a person's Gender: hidden, on a path whose other values are shown above the button.
    const answers: ((response: Response) => void)[] = [];
    stubFetch({
      [FACTS]: () =>
        new Promise<Response>((resolve) => {
          answers.push(resolve);
        }),
    });
    const uiProfile = profile({ Classifications: [TYPE_OF_WORK, GENDER_LIKE] });
    const doc = draft({ classified_as: [JOURNALS, PAINTING] });
    renderWidget(form(uiProfile, doc), doc);
    await screen.findByRole("button", { name: "Add details" });
    await waitFor(() => expect(answers.length).toBeGreaterThan(0));
    const answerAll = () => answers.splice(0).forEach((answer) => answer(Response.json([])));
    answerAll();
    await screen.findByRole("group", { name: "Other classifications" });
    expect(buttons()).toEqual(["Add details"]);

    act(() => {
      addReference(doc, "classified_as", BAROQUE.id, { type: "Type" });
    });
    await waitFor(() => expect(answers.length).toBeGreaterThan(0));
    expect(buttons()).toEqual(["Add details"]);
    answerAll();
    expect(
      await screen.findByRole("button", { name: "Add details (1 with a value)" }),
    ).toBeTruthy();
  });
});

describe("the classification cards", () => {
  const CLASSIFIED = profile({ Classifications: [TYPE_OF_WORK] });

  it("puts Other classifications with a value before the empty cards (the owner's example)", async () => {
    stubFetch({ [FACTS]: noFacts });
    const user = userEvent.setup();
    const doc = draft({ classified_as: [JOURNALS] });
    renderWidget(form(CLASSIFIED, doc), doc);
    const order = ["Other classifications", "More fields", "Type of Work", "Style"];
    await waitFor(() => expect(cardsShown("Classifications")).toEqual(order));

    // Tab order follows: the value's controls, then the empty pickers.
    const work = screen.getByRole("combobox", { name: "Search terms for Type of Work" });
    const remove = screen.getByRole("button", { name: "Remove Journals" });
    expect(remove.compareDocumentPosition(work) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

    // A collaborator's style appears on its card, in place.
    act(() => {
      doc.transact(() => addReference(doc, "classified_as", BAROQUE.id, { type: "Type" }), REMOTE);
    });
    const style = screen.getByRole("group", { name: "Style" });
    expect(await within(style).findByRole("button", { name: "Remove Baroque" })).toBeTruthy();
    expect(cardsShown("Classifications")).toEqual(order);

    // With the first card gone, no divider is left on top.
    await user.click(remove);
    await waitFor(() => expect(cardsShown("Classifications")).toEqual(["Type of Work", "Style"]));
  });

  it("stops waiting for the facts once the user is in the section", async () => {
    // The facts of the values, and once the list is open those of the terms it offers.
    const answers: ((response: Response) => void)[] = [];
    stubFetch({
      [FACTS]: () =>
        new Promise<Response>((resolve) => {
          answers.push(resolve);
        }),
    });
    const user = userEvent.setup();
    const doc = draft({ classified_as: [JOURNALS] });
    renderWidget(form(CLASSIFIED, doc), doc);
    const work = await screen.findByRole("combobox", { name: "Search terms for Type of Work" });
    await user.click(work);
    answers.forEach((answer) => answer(Response.json([])));
    await screen.findByRole("group", { name: "Other classifications" });
    expect(cardsShown("Classifications")).toEqual([
      "Type of Work",
      "Style",
      "Other classifications",
    ]);
    expect(document.activeElement).toBe(work);
  });

  it("moves Other classifications to the slot that keeps it above every empty one", async () => {
    // As a person's Occupation and Nationality: two slots on one path; the last is the owner.
    stubFetch({ [FACTS]: noFacts });
    const style = slot({
      id: "style",
      label: { en: "Style" },
      path: "classified_as",
      widget: "classification",
      value_set: "vocab:style",
    });
    const both = profile({ Classifications: [TYPE_OF_WORK, style] });
    const only = draft({ classified_as: [JOURNALS] });
    const view = renderWidget(form(both, only), only);
    await waitFor(() =>
      expect(cardsShown("Classifications")).toEqual([
        "Other classifications",
        "More fields",
        "Type of Work",
        "Style",
      ]),
    );
    view.unmount();

    const work = draft({ classified_as: [JOURNALS, PAINTING] });
    renderWidget(form(both, work), work);
    await waitFor(() =>
      expect(cardsShown("Classifications")).toEqual([
        "Type of Work",
        "Other classifications",
        "More fields",
        "Style",
      ]),
    );
  });

  it("puts a slot with both kinds of card after the other slots with a value", async () => {
    stubFetch({ [FACTS]: noFacts });
    const doc = draft({
      classified_as: [JOURNALS],
      current_owner: [{ id: "https://example.org/a", type: "Group" }],
    });
    renderWidget(form(profile({ mixed: [TYPE_OF_WORK, PLACE, OWNER] }), doc), doc);
    await waitFor(() => expect(slotsShown()).toEqual(["owner", "type_of_work", "--", "place"]));
  });
});

describe("slotHasValue", () => {
  const production = slot({ id: "production", path: "produced_by", widget: "production" });
  const date = slot({ id: "date", path: "produced_by.timespan", widget: "edtf" });

  it("counts for Production what its widget shows, not the date's own slot", () => {
    const doc = draft({
      produced_by: {
        type: "Production",
        timespan: { type: "TimeSpan", begin_of_the_begin: "1642-01-01T00:00:00Z" },
      },
    });
    expect(slotHasValue(doc, production)).toBe(false);
    expect(slotHasValue(doc, date)).toBe(true);
  });

  it("does not count an embedded node that says nothing", () => {
    const doc = draft({ produced_by: { type: "Production", timespan: { type: "TimeSpan" } } });
    expect(slotHasValue(doc, date)).toBe(false);
  });
});
