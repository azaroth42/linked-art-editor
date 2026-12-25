import { cleanup, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as Y from "yjs";

import type { VocabBundle } from "../api/hooks/editing.ts";
import { stubFetch } from "../api/testing.ts";
import { hydrate } from "../crdt/hydrate.ts";
import { project, recordMap } from "../crdt/project.ts";
import { stubLocaleFetch } from "../i18n/testing.ts";
import {
  isProvenanceActivity,
  partSummaries,
  PROVENANCE_ACTIVITY,
  provenanceEventFor,
} from "./provenance.ts";
import { ProvenanceWidget } from "./ProvenanceWidget.tsx";
import { AAT, BUNDLE, ORIGIN, projected, RECORD_URI, renderWidget, slot } from "./testing.tsx";
import { NOTHING_KNOWN } from "../vocab/concepts.ts";

// Issue #209: a provenance event's acquisitions, payments and transfers of custody, as the
// linked.art Acquisition and Custody pages model them.

const SPRING = "https://linked.art/example/object/spring";
const MANET = "https://linked.art/example/person/manet";
const PROUST = "https://linked.art/example/person/proust";
const GETTY = "https://linked.art/example/group/getty";
const AIC = "https://linked.art/example/group/aic";
const FRANCS = `${AAT}300412016`;
const DOLLARS = `${AAT}300411994`;
const LOAN = `${AAT}300417645`;
const PURCHASE = `${AAT}300077989`;

const PART = slot({
  id: "part",
  label: { en: "Acquisitions, Payments and Transfers of Custody" },
  path: "part",
  widget: "provenance",
  value_set: "vocab:provenance_part_types",
});

function term(uri: string, label: string) {
  return { uri, label: { en: label }, default_label: label, is_default: false, deprecated: false };
}

/** The test bundle plus the currencies and the kinds of parts (named, not bound). */
const WITH_PROVENANCE: VocabBundle = {
  ...BUNDLE,
  vocabularies: [
    ...BUNDLE.vocabularies,
    {
      id: "vocab:currencies",
      version: 1,
      label: { en: "Currencies" },
      mode: "enumerated",
      enforcement: "advisory",
      terms: [term(DOLLARS, "US Dollars"), term(FRANCS, "French Francs")],
    },
    {
      id: "vocab:provenance_part_types",
      version: 1,
      label: { en: "Kinds of parts" },
      mode: "enumerated",
      enforcement: "advisory",
      terms: [term(PURCHASE, "Purchase"), term(LOAN, "Loan")],
    },
  ],
};

const PROVENANCE_TYPE = { id: PROVENANCE_ACTIVITY, type: "Type" };

function activity(content: Record<string, unknown> = {}): Y.Doc {
  return hydrate({
    id: RECORD_URI,
    type: "Activity",
    classified_as: [PROVENANCE_TYPE],
    ...content,
  });
}

function render(doc: Y.Doc) {
  return renderWidget(<ProvenanceWidget slot={PART} base={null} />, doc, {
    recordClass: "Activity",
    bundle: WITH_PROVENANCE,
    refLabels: new Map([[SPRING, "Spring"]]),
  });
}

function undoManager(doc: Y.Doc): Y.UndoManager {
  return new Y.UndoManager(recordMap(doc), {
    trackedOrigins: new Set([ORIGIN]),
    captureTimeout: 0,
  });
}

function parts(doc: Y.Doc): Record<string, unknown>[] {
  return (projected(doc).part ?? []) as Record<string, unknown>[];
}

/** Link `uri` as `cls` in the reference field named `name`. */
async function link(
  user: ReturnType<typeof userEvent.setup>,
  name: string,
  uri: string,
  cls: string,
) {
  await user.type(screen.getByRole("combobox", { name: `Search to add to ${name}` }), uri);
  await user.click(await screen.findByRole("option", { name: `Link to ${uri} as ${cls}` }));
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

describe("ProvenanceWidget (issue #209)", () => {
  it("adds an acquisition, a payment and a transfer of custody, one undo step each", async () => {
    const user = userEvent.setup();
    const doc = activity();
    const undo = undoManager(doc);
    render(doc);
    (await screen.findByRole("button", { name: "Add acquisition" })).focus();
    await user.keyboard("{Enter}");
    screen.getByRole("button", { name: "Add payment" }).focus();
    await user.keyboard("{Enter}");
    screen.getByRole("button", { name: "Add transfer of custody" }).focus();
    await user.keyboard("{Enter}");
    expect(parts(doc)).toEqual([
      { id: "<node>", type: "Acquisition" },
      { id: "<node>", type: "Payment" },
      { id: "<node>", type: "TransferOfCustody" },
    ]);
    expect(undo.undoStack).toHaveLength(3);
    // Each part is named by its class and number, and has its own fields.
    expect(screen.getByRole("group", { name: "Object (Acquisition 1)" })).toBeTruthy();
    expect(screen.getByRole("group", { name: "Ownership from (Acquisition 1)" })).toBeTruthy();
    expect(screen.getByRole("textbox", { name: "Amount (Payment 1)" })).toBeTruthy();
    expect(screen.getByRole("combobox", { name: "Currency (Payment 1)" })).toBeTruthy();
    expect(screen.getByRole("group", { name: "Paid by (Payment 1)" })).toBeTruthy();
    expect(screen.getByRole("group", { name: "Custody to (Transfer of custody 1)" })).toBeTruthy();
    undo.undo();
    expect(parts(doc).map((part) => part.type)).toEqual(["Acquisition", "Payment"]);
  });

  it("writes an acquisition with a payment as the linked.art Acquisition page does", async () => {
    const user = userEvent.setup();
    const doc = activity();
    render(doc);
    await user.click(await screen.findByRole("button", { name: "Add acquisition" }));
    await link(user, "Object (Acquisition 1)", SPRING, "Human-Made Object");
    await link(user, "Ownership from (Acquisition 1)", MANET, "Person");
    await link(user, "Ownership to (Acquisition 1)", PROUST, "Person");
    await user.click(screen.getByRole("button", { name: "Add payment" }));
    await user.type(screen.getByRole("textbox", { name: "Amount (Payment 1)" }), "3000");
    await user.selectOptions(
      screen.getByRole("combobox", { name: "Currency (Payment 1)" }),
      "French Francs",
    );
    await link(user, "Paid by (Payment 1)", PROUST, "Person");
    await link(user, "Paid to (Payment 1)", MANET, "Person");
    expect(parts(doc)).toEqual([
      {
        id: "<node>",
        type: "Acquisition",
        transferred_title_of: [{ id: SPRING, type: "HumanMadeObject" }],
        transferred_title_from: [{ id: MANET, type: "Person" }],
        transferred_title_to: [{ id: PROUST, type: "Person" }],
      },
      {
        id: "<node>",
        type: "Payment",
        paid_amount: {
          id: "<node>",
          type: "MonetaryAmount",
          value: 3000,
          currency: { id: FRANCS, type: "Currency" },
        },
        paid_from: [{ id: PROUST, type: "Person" }],
        paid_to: [{ id: MANET, type: "Person" }],
      },
    ]);
  });

  it("removes an amount left with nothing but its type", async () => {
    const user = userEvent.setup();
    const doc = activity({
      part: [
        {
          type: "Payment",
          paid_amount: {
            type: "MonetaryAmount",
            value: 900,
            currency: { id: DOLLARS, type: "Currency" },
          },
        },
      ],
    });
    const undo = undoManager(doc);
    render(doc);
    const amount = await screen.findByRole("textbox", { name: "Amount (Payment 1)" });
    expect(amount).toHaveProperty("value", "900");
    await user.selectOptions(screen.getByRole("combobox", { name: "Currency (Payment 1)" }), "");
    expect(parts(doc)[0]?.paid_amount).toEqual({
      id: "<node>",
      type: "MonetaryAmount",
      value: 900,
    });
    await user.clear(amount);
    expect(parts(doc)).toEqual([{ id: "<node>", type: "Payment" }]);
    // Clearing the value and removing the empty amount are one undo step.
    undo.undo();
    expect(parts(doc)[0]?.paid_amount).toEqual({
      id: "<node>",
      type: "MonetaryAmount",
      value: 900,
    });
  });

  it("types a transfer of custody from the kinds of parts", async () => {
    const user = userEvent.setup();
    const doc = activity();
    render(doc);
    await user.click(await screen.findByRole("button", { name: "Add transfer of custody" }));
    await link(user, "Object (Transfer of custody 1)", SPRING, "Human-Made Object");
    await link(user, "Custody from (Transfer of custody 1)", GETTY, "Group");
    await link(user, "Custody to (Transfer of custody 1)", AIC, "Group");
    const type = screen.getByRole("group", { name: "Type (Transfer of custody 1)" });
    await user.click(await within(type).findByRole("button", { name: "Loan" }));
    expect(parts(doc)).toEqual([
      {
        id: "<node>",
        type: "TransferOfCustody",
        transferred_custody_of: [{ id: SPRING, type: "HumanMadeObject" }],
        transferred_custody_from: [{ id: GETTY, type: "Group" }],
        transferred_custody_to: [{ id: AIC, type: "Group" }],
        classified_as: [{ id: LOAN, type: "Type" }],
      },
    ]);
  });

  it("keeps parts it does not edit, and opening writes nothing", async () => {
    const record = {
      id: RECORD_URI,
      type: "Activity",
      classified_as: [PROVENANCE_TYPE],
      part: [
        {
          type: "RightAcquisition",
          establishes: [
            { type: "Right", classified_as: [{ id: `${AAT}300055598`, type: "Type" }] },
          ],
        },
        {
          type: "Payment",
          _label: "3000 Francs to Manet",
          paid_amount: {
            type: "MonetaryAmount",
            _label: "3000 francs",
            value: 3000,
            currency: { id: FRANCS, type: "Currency", _label: "French Francs", notation: "FRF" },
          },
        },
      ],
    };
    const doc = hydrate(record);
    const before = JSON.stringify(project(doc));
    const updates: Uint8Array[] = [];
    doc.on("update", (update: Uint8Array) => updates.push(update));
    render(doc);
    expect(await screen.findByRole("group", { name: "Right acquisition 1" })).toBeTruthy();
    expect(
      screen.getByText("The editor does not edit this kind of part yet", { exact: false }),
    ).toBeTruthy();
    expect(screen.getByRole("textbox", { name: "Amount (Payment 1)" })).toHaveProperty(
      "value",
      "3000",
    );
    expect(updates).toEqual([]);
    expect(JSON.stringify(project(doc))).toBe(before);
  });

  it("offers to make another activity a provenance event, in one undo step", async () => {
    const user = userEvent.setup();
    const doc = hydrate({ id: RECORD_URI, type: "Activity" });
    const undo = undoManager(doc);
    render(doc);
    expect(screen.queryByRole("button", { name: "Add acquisition" })).toBeNull();
    await user.click(await screen.findByRole("button", { name: "Make this a provenance event" }));
    expect(projected(doc).classified_as).toEqual([PROVENANCE_TYPE]);
    expect(undo.undoStack).toHaveLength(1);
    expect(await screen.findByRole("button", { name: "Add acquisition" })).toBeTruthy();
  });
});

describe("provenance.ts", () => {
  it("tells a provenance event by its type", () => {
    expect(
      isProvenanceActivity({ type: "Activity", classified_as: [PROVENANCE_TYPE] }, NOTHING_KNOWN),
    ).toBe(true);
    expect(isProvenanceActivity({ type: "Activity", classified_as: [] }, NOTHING_KNOWN)).toBe(
      false,
    );
    expect(
      isProvenanceActivity({ type: "Set", classified_as: [PROVENANCE_TYPE] }, NOTHING_KNOWN),
    ).toBe(false);
  });

  it("starts an object's provenance event with an acquisition of the object", () => {
    expect(provenanceEventFor({ id: SPRING, label: "Spring" })).toEqual({
      identified_by: [
        {
          type: "Name",
          content: "",
          classified_as: [{ id: `${AAT}300404670`, type: "Type", _label: "Primary Name" }],
        },
      ],
      classified_as: [{ ...PROVENANCE_TYPE, _label: "Provenance Activity" }],
      part: [
        {
          type: "Acquisition",
          transferred_title_of: [{ id: SPRING, type: "HumanMadeObject", _label: "Spring" }],
        },
      ],
    });
  });

  it("summarises each part for a Grid cell", () => {
    const label = (value: unknown) =>
      typeof value === "object" && value !== null && "_label" in value
        ? String((value as { _label: unknown })._label)
        : null;
    const ref = (id: string, name: string) => ({ id, _label: name });
    expect(
      partSummaries(
        [
          {
            type: "Acquisition",
            transferred_title_of: [ref(SPRING, "Spring")],
            transferred_title_from: [ref(MANET, "Manet")],
            transferred_title_to: [ref(PROUST, "Proust")],
          },
          {
            type: "Payment",
            paid_amount: { value: 3000, currency: ref(FRANCS, "French Francs") },
            paid_from: [ref(PROUST, "Proust")],
          },
          { type: "Move" },
        ],
        label,
      ),
    ).toEqual([
      { type: "Acquisition", objects: ["Spring"], from: ["Manet"], to: ["Proust"], amount: null },
      {
        type: "Payment",
        objects: [],
        from: ["Proust"],
        to: [],
        amount: { value: 3000, currency: "French Francs" },
      },
      { type: "Move", objects: [], from: [], to: [], amount: null },
    ]);
  });
});
