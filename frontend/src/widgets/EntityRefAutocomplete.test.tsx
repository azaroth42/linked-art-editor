import { cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { stubFetch } from "../api/testing.ts";
import { EntityRefAutocomplete } from "./EntityRefAutocomplete.tsx";
import { draft, projected, renderWidget, slot } from "./testing.tsx";

const CREATOR = slot({
  id: "creator",
  label: { en: "Creator" },
  path: "produced_by.carried_out_by",
  widget: "entity_ref",
  allowed_classes: ["Person", "Group"],
});

const LEONARDO = "http://vocab.getty.edu/ulan/500010879";
const DOURIS = "https://data.test/id/01937a4e-0000-7000-8000-00000000e2e2";
const DOURIS_GROUP = "https://data.test/id/01937a4e-0000-7000-8000-00000000e2e9";
const CREATED = "https://data.test/id/01937a4e-0000-7000-8000-00000000e2ea";

function leonardo() {
  return draft({
    produced_by: {
      type: "Production",
      carried_out_by: [{ id: LEONARDO, type: "Person" }],
    },
  });
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("EntityRefAutocomplete", () => {
  it("lists references with their transcluded labels and removes one", async () => {
    const user = userEvent.setup();
    stubFetch({});
    const doc = leonardo();
    renderWidget(<EntityRefAutocomplete slot={CREATOR} base={null} />, doc, {
      refLabels: new Map([[LEONARDO, "Leonardo da Vinci"]]),
    });
    expect(await screen.findByText("Leonardo da Vinci")).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Remove Leonardo da Vinci" }));
    expect(projected(doc).produced_by).toEqual({ type: "Production", id: "<node>" });
  });

  it("searches the slot's classes, shows context and dataset, and inserts the picked reference", async () => {
    const user = userEvent.setup();
    const requests = stubFetch({
      "GET /api/search/autocomplete": () =>
        Response.json([
          { id: DOURIS, type: "Person", label: "Douris", context: "Athens", source: "ulan" },
          {
            id: DOURIS_GROUP,
            type: "Group",
            label: "Douris workshop",
            context: null,
            source: "local",
          },
        ]),
    });
    const doc = leonardo();
    renderWidget(<EntityRefAutocomplete slot={CREATOR} base={null} />, doc);
    const input = await screen.findByRole("combobox", { name: "Search to add to Creator" });
    await user.type(input, "Dou");
    const listbox = await screen.findByRole("listbox", { name: "Suggestions for Creator" });
    const option = await within(listbox).findByRole("option", {
      name: /Douris\s*Person: Athens · Getty ULAN/,
    });
    expect(within(listbox).getByRole("option", { name: /Douris workshop\s*Group$/ })).toBeTruthy();
    expect(within(listbox).getByRole("option", { name: "Create new Person “Dou”…" })).toBeTruthy();

    const search = new URL(requests.at(-1)?.url ?? "").searchParams;
    expect(search.get("q")).toBe("Dou");
    expect(search.get("types")).toBe("Person,Group");

    // Keyboard: the first option is Douris.
    await user.keyboard("{ArrowDown}");
    expect(input.getAttribute("aria-activedescendant")).toBe(option.id);
    await user.keyboard("{Enter}");
    expect(projected(doc).produced_by).toEqual({
      type: "Production",
      id: "<node>",
      carried_out_by: [
        { id: LEONARDO, type: "Person" },
        { id: DOURIS, type: "Person", _label: "Douris" },
      ],
    });
    expect(input).toHaveProperty("value", "");
    expect(screen.getByRole("listbox", { hidden: true }).hidden).toBe(true);
  });

  it("creates a stub record through the dialog and references it", async () => {
    const user = userEvent.setup();
    const requests = stubFetch({
      "GET /api/search/autocomplete": () => Response.json([]),
      "POST /api/records": () =>
        Response.json(
          { id: CREATED.split("/").at(-1), uri: CREATED, draft_epoch: 1 },
          { status: 201 },
        ),
    });
    const doc = draft();
    renderWidget(<EntityRefAutocomplete slot={CREATOR} base={null} />, doc);
    await user.type(await screen.findByRole("combobox"), "Anonymous Master");
    await user.click(await screen.findByRole("option", { name: /^Create new Group/ }));
    const dialog = await screen.findByRole("dialog", { name: "Create a new Group" });
    const name = within(dialog).getByLabelText("Name");
    expect(name).toHaveProperty("value", "Anonymous Master");
    await user.clear(name);
    await user.type(name, "Master of the Anonymous");
    await user.click(within(dialog).getByRole("button", { name: "Create and add" }));
    await screen.findByText("Master of the Anonymous");

    const post = requests.find((request) => request.method === "POST");
    expect(await post?.json()).toEqual({
      type: "Group",
      template: { identified_by: [{ type: "Name", content: "Master of the Anonymous" }] },
    });
    expect(projected(doc).produced_by).toEqual({
      type: "Production",
      id: "<node>",
      carried_out_by: [{ id: CREATED, type: "Group", _label: "Master of the Anonymous" }],
    });
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("replaces the reference of a single-valued slot", async () => {
    const user = userEvent.setup();
    stubFetch({
      "GET /api/search/autocomplete": () =>
        Response.json([
          { id: DOURIS, type: "Person", label: "Douris", context: null, source: "index" },
        ]),
    });
    const doc = leonardo();
    renderWidget(<EntityRefAutocomplete slot={{ ...CREATOR, multiple: false }} base={null} />, doc);
    await user.type(await screen.findByRole("combobox"), "Dou");
    await user.click(await screen.findByRole("option", { name: /^Douris/ }));
    expect((projected(doc).produced_by as { carried_out_by: unknown }).carried_out_by).toEqual([
      { id: DOURIS, type: "Person", _label: "Douris" },
    ]);
  });
  it("offers Create new only for classes that have a UI Profile", async () => {
    const user = userEvent.setup();
    stubFetch({ "GET /api/search/autocomplete": () => Response.json([]) });
    const members = slot({
      id: "member_of",
      label: { en: "Sets" },
      path: "member_of",
      widget: "entity_ref",
      allowed_classes: ["Set", "Group"],
    });
    renderWidget(<EntityRefAutocomplete slot={members} base={null} />, draft());
    await user.type(await screen.findByRole("combobox"), "Prints");
    const listbox = await screen.findByRole("listbox", { name: "Suggestions for Sets" });
    expect(await within(listbox).findByRole("option", { name: /^Create new Group/ })).toBeTruthy();
    expect(within(listbox).queryByRole("option", { name: /^Create new Set/ })).toBeNull();
  });

  it("offers no Create new while the profiled classes are unknown", async () => {
    const user = userEvent.setup();
    stubFetch({ "GET /api/search/autocomplete": () => Response.json([]) });
    renderWidget(<EntityRefAutocomplete slot={CREATOR} base={null} />, draft(), {
      profileClasses: null,
    });
    await user.type(await screen.findByRole("combobox"), "Anon");
    expect(await screen.findByText("No matching records.")).toBeTruthy();
    expect(screen.queryByRole("option")).toBeNull();
  });

  it("links to a pasted URL without searching for it", async () => {
    const user = userEvent.setup();
    const requests = stubFetch({});
    const doc = draft();
    const same = slot({
      id: "equivalent",
      label: { en: "Same As" },
      path: "equivalent",
      widget: "entity_ref",
      allowed_classes: ["HumanMadeObject"],
    });
    renderWidget(<EntityRefAutocomplete slot={same} base={null} />, doc);
    const input = await screen.findByRole("combobox", { name: "Search to add to Same As" });
    await user.type(input, "https://www.wikidata.org/entity/Q12418");
    const option = await screen.findByRole("option", {
      name: "Link to https://www.wikidata.org/entity/Q12418 as Human-Made Object",
    });
    expect(option).toBeTruthy();
    await user.keyboard("{ArrowDown}{Enter}");
    expect(projected(doc).equivalent).toEqual([
      { id: "https://www.wikidata.org/entity/Q12418", type: "HumanMadeObject" },
    ]);
    expect(requests.filter((request) => request.url.includes("autocomplete"))).toEqual([]);
  });

  it("searches abstract works and offers to create one, and links to a URL", async () => {
    // Issue #205 made `PropositionalObject` link-only; since issue #208 (ADR-0066) it is a
    // record class with a profile: the concept of an exhibition, searched and created like any.
    const user = userEvent.setup();
    const requests = stubFetch({ "GET /api/search/autocomplete": () => Response.json([]) });
    const doc = draft({ type: "VisualItem" });
    const work = slot({
      id: "conceptually_part_of",
      label: { en: "Part of Abstract Work" },
      path: "conceptually_part_of",
      widget: "entity_ref",
      allowed_classes: ["PropositionalObject"],
    });
    renderWidget(<EntityRefAutocomplete slot={work} base={null} />, doc, {
      profileClasses: new Set(["PropositionalObject"]),
    });
    const input = await screen.findByRole("combobox", {
      name: "Search to add to Part of Abstract Work",
    });
    await user.type(input, "Night Watch series");
    expect(
      await screen.findByRole("option", { name: /Create new Propositional Object/ }),
    ).toBeTruthy();
    await waitFor(() => {
      const searched = requests.filter((request) => request.url.includes("autocomplete"));
      expect(searched.length).toBeGreaterThan(0);
      expect(new URL(searched.at(-1)?.url ?? "").searchParams.get("types")).toBe(
        "PropositionalObject",
      );
    });
    await user.clear(input);
    await user.type(input, "https://example.org/work/1");
    await user.keyboard("{ArrowDown}{Enter}");
    expect(projected(doc).conceptually_part_of).toEqual([
      { id: "https://example.org/work/1", type: "PropositionalObject" },
    ]);
  });

  it("writes one reference object to an empty single-valued property", async () => {
    const user = userEvent.setup();
    stubFetch({
      "GET /api/search/autocomplete": () =>
        Response.json([
          { id: DOURIS, type: "Place", label: "Gallery 3", context: null, source: "index" },
        ]),
    });
    const doc = draft();
    const location = slot({
      id: "current_location",
      label: { en: "Current Location" },
      path: "current_location",
      widget: "entity_ref",
      allowed_classes: ["Place"],
      multiple: false,
    });
    renderWidget(<EntityRefAutocomplete slot={location} base={null} />, doc);
    await user.type(await screen.findByRole("combobox"), "Gal");
    await user.click(await screen.findByRole("option", { name: /^Gallery 3/ }));
    expect(projected(doc).current_location).toEqual({
      id: DOURIS,
      type: "Place",
      _label: "Gallery 3",
    });
    // Picking another replaces it.
    await user.type(screen.getByRole("combobox"), "Gal");
    await user.click(await screen.findByRole("option", { name: /^Gallery 3/ }));
    expect(projected(doc).current_location).toEqual({
      id: DOURIS,
      type: "Place",
      _label: "Gallery 3",
    });
    await user.click(screen.getByRole("button", { name: "Remove Gallery 3" }));
    expect(projected(doc).current_location).toBeUndefined();
  });
});
