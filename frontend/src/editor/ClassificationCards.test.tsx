import { cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { UiProfile } from "../api/hooks/editing.ts";
import { type Handler, stubFetch } from "../api/testing.ts";
import type { EntityLabelFacts } from "../vocab/useEntityLabels.ts";
import { classificationGroups } from "../widgets/classifications.ts";
import { AAT, BUNDLE, draft, projected, renderWidget, slot } from "../widgets/testing.tsx";
import { ClassificationCards } from "./ClassificationCards.tsx";

const PAINTING = `${AAT}300033618`;
const ARTWORK = `${AAT}300133025`;
const TYPE_OF_WORK = `${AAT}300435443`;
const ROCOCO = `${AAT}300021143`;
const ETCHING = `${AAT}300053241`;
const UNKNOWN = "https://example.org/concept/unbound";
const POPLAR = `${AAT}300012363`;
const CANVAS = `${AAT}300014078`;

const TYPE_OF_WORK_SLOT = slot({
  id: "type_of_work",
  label: { en: "Type of Work" },
  path: "classified_as",
  widget: "classification",
  value_set: "vocab:type_of_work",
});
const MATERIALS_SLOT = slot({
  id: "materials",
  label: { en: "Materials" },
  path: "made_of",
  widget: "classification",
  value_set: "vocab:material",
});
const PROFILE = {
  class: "HumanMadeObject",
  version: 1,
  sections: [
    {
      id: "all",
      label: { en: "All" },
      advanced: false,
      slots: [TYPE_OF_WORK_SLOT, MATERIALS_SLOT],
    },
  ],
} as UiProfile;
const GROUPS = classificationGroups(PROFILE, BUNDLE);

const FACTS = "GET /api/vocab/entity-labels";
const TERMS = "GET /api/vocab/vocab%3Atype_of_work/terms";

function facts(uri: string, fields: Partial<EntityLabelFacts> = {}): EntityLabelFacts {
  return { uri, type: "Type", label: uri, vocab_ids: [], metatype_uris: [], ...fields };
}

/** Answer `GET /api/vocab/entity-labels` with the rows of the URIs asked for. */
function factsHandler(rows: EntityLabelFacts[]): Handler {
  return (request) => {
    const asked = new URL(request.url).searchParams.getAll("uri");
    return Response.json(rows.filter((row) => asked.includes(row.uri)));
  };
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("ClassificationCards", () => {
  it("routes each value to its card and the rest to Other classifications", async () => {
    const user = userEvent.setup();
    const requests = stubFetch({
      [FACTS]: factsHandler([
        facts(ROCOCO, { label: "Rococo", vocab_ids: ["vocab:style"] }),
        facts(ETCHING, { label: "etching", metatype_uris: [TYPE_OF_WORK] }),
        facts(ARTWORK, { label: "artwork", metatype_uris: [TYPE_OF_WORK] }),
      ]),
    });
    const doc = draft({
      classified_as: [
        { id: PAINTING, type: "Type" },
        { id: ROCOCO, type: "Type" },
        { id: ETCHING, type: "Type" },
        { id: ARTWORK, type: "Type", _label: "Artwork" },
        { id: UNKNOWN, type: "Type" },
        // Typed inline as a Type of Work in this draft: claimed before any publish.
        { id: `${AAT}9`, type: "Type", classified_as: [{ id: TYPE_OF_WORK, type: "Type" }] },
      ],
    });
    renderWidget(<ClassificationCards slot={TYPE_OF_WORK_SLOT} base={null} />, doc, {
      classificationGroups: GROUPS,
    });
    const other = await screen.findByRole("group", { name: "Other classifications" });
    const chipsOf = (group: HTMLElement) =>
      within(group)
        .queryAllByRole("button", { name: /^Remove / })
        .map((chip) => chip.getAttribute("aria-label"));
    const work = screen.getByRole("group", { name: "Type of Work" });
    expect(chipsOf(work)).toEqual(["Remove painting", "Remove etching", `Remove ${AAT}9`]);
    const style = screen.getByRole("group", { name: "Style" });
    expect(chipsOf(style)).toEqual(["Remove Rococo"]);
    // An excluded concept and an unknown URI: removable, never dropped.
    expect(chipsOf(other)).toEqual(["Remove Artwork", `Remove ${UNKNOWN}`]);
    const asked = new URL(requests.find((r) => r.url.includes("entity-labels"))?.url ?? "");
    expect(asked.searchParams.getAll("uri")).toHaveLength(6);

    within(other).getByRole("button", { name: "Remove Artwork" }).focus();
    await user.keyboard("{Delete}");
    expect(projected(doc).classified_as).toEqual([
      { id: PAINTING, type: "Type" },
      { id: ROCOCO, type: "Type" },
      { id: ETCHING, type: "Type" },
      { id: UNKNOWN, type: "Type" },
      { id: `${AAT}9`, type: "Type", classified_as: [{ id: TYPE_OF_WORK, type: "Type" }] },
    ]);
  });

  it("keeps a value out of Other classifications until its facts arrive", async () => {
    let answer: (response: Response) => void = () => undefined;
    stubFetch({
      [FACTS]: () =>
        new Promise<Response>((resolve) => {
          answer = resolve;
        }),
    });
    const doc = draft({
      classified_as: [
        { id: PAINTING, type: "Type" },
        { id: ROCOCO, type: "Type" },
      ],
    });
    renderWidget(<ClassificationCards slot={TYPE_OF_WORK_SLOT} base={null} />, doc, {
      classificationGroups: GROUPS,
    });
    const work = await screen.findByRole("group", { name: "Type of Work" });
    expect(within(work).getByRole("button", { name: "Remove painting" })).toBeTruthy();
    expect(screen.queryByRole("group", { name: "Other classifications" })).toBeNull();
    answer(Response.json([facts(ROCOCO, { label: "Rococo", vocab_ids: ["vocab:style"] })]));
    const style = screen.getByRole("group", { name: "Style" });
    expect(await within(style).findByRole("button", { name: "Remove Rococo" })).toBeTruthy();
    expect(screen.queryByRole("group", { name: "Other classifications" })).toBeNull();
  });

  it("adds a searched term to its card with the rule's class", async () => {
    const user = userEvent.setup();
    stubFetch({
      [FACTS]: factsHandler([]),
      [TERMS]: () =>
        Response.json([
          {
            uri: ETCHING,
            label: "etching",
            scope_note: null,
            deprecated: false,
            pinned: false,
            usage_count: 4,
            source: "aat",
          },
        ]),
    });
    const doc = draft();
    renderWidget(<ClassificationCards slot={TYPE_OF_WORK_SLOT} base={null} />, doc, {
      classificationGroups: GROUPS,
    });
    const input = await screen.findByRole("combobox", { name: "Search terms for Type of Work" });
    await user.type(input, "etc");
    await screen.findByRole("option", { name: "etching" });
    await user.keyboard("{ArrowDown}{Enter}");
    expect(projected(doc).classified_as).toEqual([{ id: ETCHING, type: "Type" }]);
    // The server has no row for it: the picker's Value Set is remembered, so it stays on the
    // card rather than moving to Other classifications.
    const work = screen.getByRole("group", { name: "Type of Work" });
    await waitFor(() =>
      expect(within(work).getByRole("button", { name: `Remove ${ETCHING}` })).toBeTruthy(),
    );
    expect(screen.queryByRole("group", { name: "Other classifications" })).toBeNull();
  });

  it("shows every value of a single-binding path on its card (ADR-0048)", async () => {
    const user = userEvent.setup();
    stubFetch({
      [FACTS]: factsHandler([
        facts(POPLAR, { type: "Material", label: "poplar" }),
        facts(PAINTING, { type: "Type", label: "painting" }),
      ]),
    });
    // Poplar is not (yet) a member of vocab:material, and painting is a Type: made_of has the
    // single binding vocab:material, which claims both, as validation flags both there.
    const doc = draft({
      made_of: [
        { id: POPLAR, type: "Material" },
        { id: PAINTING, type: "Material" },
      ],
    });
    renderWidget(<ClassificationCards slot={MATERIALS_SLOT} base={null} />, doc, {
      classificationGroups: GROUPS,
    });
    const card = await screen.findByRole("group", { name: "Materials" });
    expect(await within(card).findByRole("button", { name: "Remove poplar" })).toBeTruthy();
    expect(within(card).getByRole("button", { name: "Remove painting" })).toBeTruthy();
    expect(screen.queryByRole("group", { name: "Other classifications" })).toBeNull();
    const input = screen.getByRole("combobox", { name: "Search terms for Materials" });
    await user.type(input, "can");
    await user.keyboard("{ArrowDown}{Enter}");
    expect(projected(doc).made_of).toEqual([
      { id: POPLAR, type: "Material" },
      { id: PAINTING, type: "Material" },
      { id: CANVAS, type: "Material" },
    ]);
    expect(within(card).getByRole("button", { name: "Remove canvas" })).toBeTruthy();
  });
});
