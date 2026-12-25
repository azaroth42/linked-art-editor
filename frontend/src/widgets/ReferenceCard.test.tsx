import { cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { type Handler, stubFetch } from "../api/testing.ts";
import { hydrate } from "../crdt/hydrate.ts";
import { cardPosition, MARGIN } from "./cardPosition.ts";
import { EntityRefAutocomplete } from "./EntityRefAutocomplete.tsx";
import { AAT, RECORD_URI, renderWidget, slot } from "./testing.tsx";
import type { EntityCard } from "./useEntityCard.ts";
import { ValueChips } from "./ValueChips.tsx";

// The card about a referenced record (issue #348).

type Equivalent = NonNullable<EntityCard["equivalents"]>[number];

const ID = "01a2a4c6-8468-720b-abc3-1a1b7c4c4e3c";
const COGNITION = `https://data.test/id/${ID}`;
const BONE = `${AAT}300011798`;
const OUTSIDE = "https://elsewhere.test/data/concept/af07aba1";
const PAINTING = `${AAT}300033618`;
const CARD = "GET /api/entities/card";

const CARDS: Record<string, EntityCard> = {
  [COGNITION]: {
    uri: COGNITION,
    kind: "record",
    type: "Type",
    label: "Cognition",
    context: "Knowledge",
    source: "local",
    record_id: ID,
    classifications: [
      { uri: PAINTING, label: null },
      { uri: null, label: "a made-up type" },
    ],
    identifiers: [{ content: "sh85027742", type: { uri: null, label: "LCSH number" } }],
    description: "Mental processes by which knowledge is acquired.",
    image: "https://iiif.test/image/1/full/200,/0/default.jpg",
  },
  [BONE]: {
    uri: BONE,
    kind: "authority",
    type: "Type",
    label: "bone",
    source: "aat",
    equivalents: [{ authority: "aat", identifier: "300011798", uri: BONE }],
  },
  [OUTSIDE]: { uri: OUTSIDE, kind: "unknown" },
};

const answer: Handler = (request) =>
  Response.json(CARDS[new URL(request.url).searchParams.get("uri") ?? ""]);

const BROADER = slot({
  id: "broader",
  label: { en: "Broader Concepts" },
  path: "broader",
  widget: "entity_ref",
  allowed_classes: ["Type"],
});

function concept() {
  return hydrate({
    id: RECORD_URI,
    type: "Type",
    broader: [COGNITION, BONE, OUTSIDE].map((id) => ({ id, type: "Type" })),
  });
}

async function show(handler: Handler = answer, permissions?: string[]) {
  const requests = stubFetch({
    [CARD]: handler,
    "GET /api/vocab/entity-labels": () => Response.json([]),
  });
  const doc = concept();
  const refLabels = new Map([
    [COGNITION, "Cognition"],
    [BONE, "bone"],
  ]);
  const field = <EntityRefAutocomplete slot={BROADER} base={null} />;
  renderWidget(field, doc, { refLabels }, permissions);
  const about = await screen.findByRole("button", { name: "About Cognition" });
  return { doc, about, asked: () => requests.filter((r) => r.url.includes("/entities/card")) };
}

const hrefs = (card: HTMLElement) =>
  within(card)
    .queryAllByRole("link")
    .map((link) => [
      link.getAttribute("aria-label") ?? link.textContent,
      link.getAttribute("href"),
    ]);

/** The card of the first reference, once `text` is in it, when the server answers `card`. */
async function cardOf(card: Partial<EntityCard>, text: string, permissions?: string[]) {
  const user = userEvent.setup();
  const { about } = await show(() => Response.json({ uri: COGNITION, ...card }), permissions);
  await user.click(about);
  const dialog = screen.getByRole("dialog");
  await within(dialog).findByText(text);
  return dialog;
}

const VIEW = ["View record Cognition (opens in a new tab)", `/id/${ID}`];
const EDIT = ["Edit Cognition (opens in a new tab)", `/edit/${ID}`];

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("the card of a reference", () => {
  it("shows the details of a record here, with a link to read it and a button to edit it", async () => {
    const user = userEvent.setup();
    const { about } = await show();
    expect(about.getAttribute("aria-expanded")).toBe("false");
    await user.click(about);
    const card = screen.getByRole("dialog", { name: "About Cognition" });
    expect(about.getAttribute("aria-expanded")).toBe("true");
    await within(card).findByText("Mental processes by which knowledge is acquired.");
    for (const text of [
      "Cognition",
      "Concept",
      "Record here",
      "Knowledge",
      "painting, a made-up type",
      "LCSH number",
      "sh85027742",
      COGNITION,
    ]) {
      expect(within(card).getByText(text)).toBeTruthy();
    }
    const image = card.querySelector("img");
    expect(image?.getAttribute("referrerpolicy")).toBe("no-referrer");
    expect(hrefs(card)).toEqual([VIEW, EDIT]);
    // What is seen is part of what is heard (WCAG 2.5.3).
    expect(within(card).getByText("View record")).toBeTruthy();
    expect(within(card).getByText("Edit")).toBeTruthy();
    for (const link of within(card).getAllByRole("link")) {
      expect(link.getAttribute("rel")).toBe("noopener noreferrer");
      expect(link.getAttribute("target")).toBe("_blank");
    }
  });

  it("says where an authority's term is from, and what is not known here", async () => {
    const user = userEvent.setup();
    await show();
    await user.click(screen.getByRole("button", { name: "About bone" }));
    const bone = await screen.findByRole("dialog", { name: "About bone" });
    expect(await within(bone).findByText("Getty AAT")).toBeTruthy();
    // Its own address, once.
    expect(hrefs(bone)).toEqual([["AAT 300011798 (opens in a new tab)", BONE]]);

    await user.click(screen.getByRole("button", { name: `About ${OUTSIDE}` }));
    const outside = await screen.findByRole("dialog", { name: `About ${OUTSIDE}` });
    // One card at a time.
    expect(screen.getAllByRole("dialog")).toHaveLength(1);
    expect(await within(outside).findByText("Not known here")).toBeTruthy();
    expect(hrefs(outside)).toEqual([["Open its web address (opens in a new tab)", OUTSIDE]]);
  });

  it("offers no editing to a user who may not edit", async () => {
    const card = await cardOf(CARDS[COGNITION] ?? {}, "Knowledge", []);
    expect(hrefs(card)).toEqual([VIEW]);
  });

  it("has no link to read a record that was never published", async () => {
    const draft = { kind: "draft", type: "Type", label: "Cognition", record_id: ID } as const;
    const help = "This record has never been published, so there is no page to view yet.";
    expect(hrefs(await cardOf(draft, help))).toEqual([EDIT]);
    cleanup();
    expect(hrefs(await cardOf(draft, help, []))).toEqual([]);
  });

  it("has no way to a deleted record", async () => {
    const card = await cardOf({ kind: "deleted", type: "Type" }, "Deleted");
    expect(hrefs(card)).toEqual([]);
  });

  it("leads to the record another was merged into, by its name", async () => {
    const target = "01a2a4c6-8468-720b-abc3-1a1b7c4c4e3d";
    const card = await cardOf(
      {
        uri: `https://data.test/id/${target}`,
        kind: "record",
        type: "Type",
        label: "Knowing",
        record_id: target,
      },
      "This reference uses an earlier address of the record.",
    );
    expect(hrefs(card)).toEqual([
      ["View record Knowing (opens in a new tab)", `/id/${target}`],
      ["Edit Knowing (opens in a new tab)", `/edit/${target}`],
    ]);
  });

  it("offers both for a class without a form, and names a record without a label", async () => {
    const card = await cardOf({ kind: "record", type: "Language", record_id: ID }, "Language");
    expect(hrefs(card)).toEqual([VIEW, EDIT]);
  });

  it("links to the entity's records in the authorities, and to nothing else", async () => {
    const user = userEvent.setup();
    const link = (authority: Equivalent["authority"], identifier: string, uri: string) => ({
      authority,
      identifier,
      uri,
    });
    const loc = "http://id.loc.gov/authorities";
    const equivalents: Equivalent[] = [
      link("aat", "300011798", BONE),
      link("ulan", "500011051", "http://vocab.getty.edu/ulan/500011051"),
      link("tgn", "7011781", "https://vocab.getty.edu/tgn/7011781"),
      link("lcsh", "sh85027742", `${loc}/subjects/sh85027742`),
      link("lcnaf", "n79021164", `${loc}/names/n79021164`),
      link("aat", "1", "javascript:alert(1)"),
    ];
    const { about } = await show(() => Response.json({ ...CARDS[COGNITION], equivalents }));
    await user.click(about);
    const card = screen.getByRole("dialog");
    expect(await within(card).findByText("Authority records")).toBeTruthy();
    const suffix = "(opens in a new tab)";
    expect(hrefs(card).slice(0, -2)).toEqual([
      [`AAT 300011798 ${suffix}`, BONE],
      [`ULAN 500011051 ${suffix}`, "http://vocab.getty.edu/ulan/500011051"],
      [`TGN 7011781 ${suffix}`, "https://vocab.getty.edu/tgn/7011781"],
      [`LCSH sh85027742 ${suffix}`, `${loc}/subjects/sh85027742`],
      [`LCNAF n79021164 ${suffix}`, `${loc}/names/n79021164`],
    ]);
    for (const anchor of within(card).getAllByRole("link")) {
      expect(anchor.getAttribute("rel")).toBe("noopener noreferrer");
      expect(anchor.getAttribute("target")).toBe("_blank");
    }
  });

  it("asks again when the user's languages have changed", async () => {
    const user = userEvent.setup();
    const { about, asked } = await show();
    const languages = vi.spyOn(navigator, "languages", "get");
    for (const wanted of [["en"], ["fr"], ["en"]]) {
      languages.mockReturnValue(wanted);
      await user.click(about);
      await screen.findByText("Knowledge");
      await user.click(about);
    }
    languages.mockRestore();
    expect(asked()).toHaveLength(2);
  });

  it("opens and closes by keyboard, and gives the focus back", async () => {
    const user = userEvent.setup();
    const { about } = await show();
    about.focus();
    await user.keyboard("{Enter}");
    const card = screen.getByRole("dialog");
    expect(document.activeElement).toBe(card);
    await within(card).findByText("Knowledge");
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.activeElement).toBe(about);

    // Tab goes through the card's links and on: the focus is not trapped, and the card closes.
    await user.keyboard(" ");
    await user.tab();
    await user.tab();
    expect(screen.getByRole("dialog").contains(document.activeElement)).toBe(true);
    await user.tab();
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.activeElement).not.toBe(document.body);
  });

  it("closes on a click elsewhere, not on one inside", async () => {
    const user = userEvent.setup();
    const { about } = await show();
    await user.click(about);
    await user.click(await screen.findByText("Knowledge"));
    expect(screen.getByRole("dialog")).toBeTruthy();
    await user.click(screen.getByText("Broader Concepts"));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("asks once per entity", async () => {
    const user = userEvent.setup();
    const { about, asked } = await show();
    expect(asked()).toEqual([]);
    for (let round = 0; round < 2; round += 1) {
      await user.click(about);
      await screen.findByText("Knowledge");
      await user.click(about);
    }
    expect(asked()).toHaveLength(1);
  });

  it("says when the details cannot be loaded, and tries again", async () => {
    const user = userEvent.setup();
    let working = false;
    const { about } = await show((request) =>
      working ? answer(request) : new Response(null, { status: 500 }),
    );
    await user.click(about);
    expect(await screen.findByText("The details could not be loaded.")).toBeTruthy();
    working = true;
    await user.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Knowledge")).toBeTruthy();
    expect(screen.getByRole("dialog").contains(document.activeElement)).toBe(true);
  });

  it("leaves the keys and the removal of a chip as they were", async () => {
    const user = userEvent.setup();
    stubFetch({ [CARD]: answer });
    const removed: string[] = [];
    const chip = (id: string, name: string) => ({
      key: id,
      id,
      name,
      scopeNote: "",
      deprecated: false,
    });
    const values = [chip(BONE, "bone"), chip(COGNITION, "Cognition")];
    const label = "Types";
    renderWidget(
      <ValueChips
        label={label}
        values={values}
        disabled={false}
        onRemove={(value) => removed.push(value.id)}
      />,
      concept(),
    );
    const bone = await screen.findByRole("button", { name: "Remove bone" });
    bone.focus();
    await user.keyboard("{ArrowRight}");
    const cognition = screen.getByRole("button", { name: "Remove Cognition" });
    await waitFor(() => expect(document.activeElement).toBe(cognition));
    // In the card, Delete is not for the chip.
    await user.click(screen.getByRole("button", { name: "About bone" }));
    await user.keyboard("{Delete}");
    expect(removed).toEqual([]);
    await user.click(bone);
    expect(removed).toEqual([BONE]);
  });
});

describe("cardPosition", () => {
  const view = { width: 800, height: 600 };
  const size = { width: 350, height: 200 };

  it("puts the card under its control, above it near the bottom, and always on screen", () => {
    expect(cardPosition({ top: 100, bottom: 124, left: 50 }, size, view)).toEqual({
      top: 128,
      left: 50,
    });
    expect(cardPosition({ top: 500, bottom: 524, left: 50 }, size, view).top).toBe(296);
    expect(cardPosition({ top: 100, bottom: 124, left: 780 }, size, view).left).toBe(442);
    expect(cardPosition({ top: -400, bottom: -376, left: -90 }, size, view)).toEqual({
      top: MARGIN,
      left: MARGIN,
    });
    // Neither above nor below has room, and a window smaller than the card.
    expect(
      cardPosition({ top: 100, bottom: 124, left: 0 }, size, { width: 320, height: 240 }),
    ).toEqual({ top: 32, left: MARGIN });
  });
});
