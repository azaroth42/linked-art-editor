import { cleanup, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { createScopedUndoManager } from "../crdt/useRecordDoc.ts";
import { stubLocaleFetch } from "../i18n/testing.ts";
import { eventFields, eventLabelKey } from "./events.ts";
import { EventWidget } from "./EventWidget.tsx";
import { draft, ORIGIN, projected, renderWidget, slot } from "./testing.tsx";

// Issues #199 and #200 (docs/pattern-ranking.md, Wave 3 item 11): birth and death, formation and
// dissolution, each one date-and-place widget: the `event` widget on the single-valued property,
// whose sub-fields write the paths of the separate date and place slots it replaces.

const EDTF = "http://id.loc.gov/datatypes/edtf";
const LEIDEN = "https://data.test/id/place-leiden";
const TRUMBULL = "https://data.test/id/person-trumbull";

const BIRTH = slot({
  id: "birth",
  label: { en: "Birth" },
  path: "born",
  widget: "event",
  multiple: false,
});
const FORMATION = slot({
  id: "formation",
  label: { en: "Formation" },
  path: "formed_by",
  widget: "event",
  multiple: false,
});
const DISSOLUTION = slot({
  id: "dissolution",
  label: { en: "Dissolution" },
  path: "dissolved_by",
  widget: "event",
  multiple: false,
});

beforeEach(stubLocaleFetch);
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

/** The names of the fieldset's sub-fields (labels and legends), in document order, once each. */
function fieldNames(fieldset: HTMLElement): string[] {
  const texts = Array.from(fieldset.querySelectorAll("label, legend"))
    .map((node) => node.textContent.trim())
    .filter((text) => /^\w[\w ,]*\((Birth|Death|Formation|Dissolution)\)$/.test(text))
    .filter((text) => !text.startsWith("Search to add to"));
  return [...new Set(texts)];
}

describe("life event fields", () => {
  it("lists the date first, then the place, the founders of a formation, then the type", () => {
    expect(eventFields("Birth")).toEqual(["timespan", "took_place_at", "classified_as"]);
    expect(eventFields("Death")).toEqual(["timespan", "took_place_at", "classified_as"]);
    expect(eventFields("Dissolution")).toEqual(["timespan", "took_place_at", "classified_as"]);
    expect(eventFields("Formation")).toEqual([
      "timespan",
      "took_place_at",
      "carried_out_by",
      "influenced_by",
      "classified_as",
    ]);
    expect(eventLabelKey("Formation", "carried_out_by")).toBe(
      "widgets.event.formation.carried_out_by",
    );
    expect(eventLabelKey("Formation", "timespan")).toBe("widgets.event.timespan");
  });
});

describe("the birth widget", () => {
  it("writes a date into the birth that is there, in one undo step, keeping its place", async () => {
    const user = userEvent.setup();
    const doc = draft({
      type: "Person",
      born: {
        type: "Birth",
        _label: "Birth of Rembrandt",
        took_place_at: [{ id: LEIDEN, type: "Place", _label: "Leiden" }],
      },
    });
    const undo = createScopedUndoManager(doc, ORIGIN);
    renderWidget(<EventWidget slot={BIRTH} base={null} />, doc, { recordClass: "Person" });
    const fieldset = await screen.findByRole("group", { name: "Birth" });
    expect(fieldNames(fieldset)).toEqual(["Date (Birth)", "Place (Birth)", "Type (Birth)"]);
    expect(within(fieldset).queryByText(/Carried out by/)).toBeNull();
    expect(within(fieldset).getByRole("button", { name: "Remove Leiden" })).toBeTruthy();

    const input = within(fieldset).getByLabelText("Date (Birth)");
    await user.click(input);
    await user.paste("1606-07-15");
    expect(projected(doc).born).toEqual({
      type: "Birth",
      id: "<node>",
      _label: "Birth of Rembrandt",
      took_place_at: [{ id: LEIDEN, type: "Place", _label: "Leiden" }],
      timespan: {
        type: "TimeSpan",
        id: "<node>",
        begin_of_the_begin: "1606-07-15T00:00:00Z",
        end_of_the_end: "1606-07-15T23:59:59Z",
        identified_by: [
          {
            type: "Name",
            id: "<node>",
            content: "1606-07-15",
            classified_as: [{ id: EDTF, type: "Type" }],
          },
        ],
      },
    });
    undo.undo();
    expect(projected(doc).born).toEqual({
      type: "Birth",
      id: "<node>",
      _label: "Birth of Rembrandt",
      took_place_at: [{ id: LEIDEN, type: "Place", _label: "Leiden" }],
    });
  });

  it("creates the birth with its first place", async () => {
    const user = userEvent.setup();
    const doc = draft({ type: "Person" });
    renderWidget(<EventWidget slot={BIRTH} base={null} />, doc, { recordClass: "Person" });
    const search = await screen.findByRole("combobox", {
      name: "Search to add to Place (Birth)",
    });
    await user.type(search, LEIDEN);
    await user.click(await screen.findByRole("option", { name: `Link to ${LEIDEN} as Place` }));
    expect(projected(doc).born).toEqual({
      type: "Birth",
      id: "<node>",
      took_place_at: [{ id: LEIDEN, type: "Place" }],
    });
  });
});

describe("the formation and dissolution widgets", () => {
  it("label a formation's agents as who formed the group", async () => {
    const user = userEvent.setup();
    const doc = draft({ type: "Group" });
    renderWidget(<EventWidget slot={FORMATION} base={null} />, doc, { recordClass: "Group" });
    const fieldset = await screen.findByRole("group", { name: "Formation" });
    expect(fieldNames(fieldset)).toEqual([
      "Date (Formation)",
      "Place (Formation)",
      "Formed by (Formation)",
      "Workshop, studio or followers of (Formation)",
      "Type (Formation)",
    ]);
    const search = within(fieldset).getByRole("combobox", {
      name: "Search to add to Formed by (Formation)",
    });
    await user.type(search, TRUMBULL);
    await user.click(await screen.findByRole("option", { name: `Link to ${TRUMBULL} as Person` }));
    expect(projected(doc).formed_by).toEqual({
      type: "Formation",
      id: "<node>",
      carried_out_by: [{ id: TRUMBULL, type: "Person" }],
    });
  });

  it("connect a workshop to its master as linked.art models 'workshop of'", async () => {
    // The Production page, "Attribution of a Group Related to an Artist": the workshop is a
    // Group whose formation was influenced by the master.
    const user = userEvent.setup();
    const doc = draft({ type: "Group" });
    renderWidget(<EventWidget slot={FORMATION} base={null} />, doc, { recordClass: "Group" });
    const search = await screen.findByRole("combobox", {
      name: "Search to add to Workshop, studio or followers of (Formation)",
    });
    await user.type(search, TRUMBULL);
    await user.click(await screen.findByRole("option", { name: `Link to ${TRUMBULL} as Person` }));
    expect(projected(doc).formed_by).toEqual({
      type: "Formation",
      id: "<node>",
      influenced_by: [{ id: TRUMBULL, type: "Person" }],
    });
  });

  it("give a dissolution no agents", async () => {
    renderWidget(<EventWidget slot={DISSOLUTION} base={null} />, draft({ type: "Group" }), {
      recordClass: "Group",
    });
    const fieldset = await screen.findByRole("group", { name: "Dissolution" });
    expect(fieldNames(fieldset)).toEqual([
      "Date (Dissolution)",
      "Place (Dissolution)",
      "Type (Dissolution)",
    ]);
  });
});
