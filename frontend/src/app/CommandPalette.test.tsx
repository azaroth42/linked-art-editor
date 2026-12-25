import { QueryClient } from "@tanstack/react-query";
import { act, cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Suspense, use, useState } from "react";
import { I18nextProvider } from "react-i18next";
import { createMemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { EDITOR, type Routes, stubFetch } from "../api/testing.ts";
import { createI18n, DEFAULT_LANGUAGE } from "../i18n/index.ts";
import { App } from "./App.tsx";
import { AppShell } from "./AppShell.tsx";
import { isPaletteShortcut } from "./CommandPalette.tsx";
import { routes } from "./routes.tsx";

const RECORD_ID = "0190a3b2-7c4d-7e8f-9a0b-1c2d3e4f5a6c";
const CREATED_ID = "0190a3b2-7c4d-7e8f-9a0b-1c2d3e4f5a6d";
const NOTHING_FOUND = { q: "", page: 1, page_size: 20, total: 0, results: [], facets: [] };

const api: Routes = {
  "GET /auth/me": () => Response.json(EDITOR),
  "GET /api/search": () => Response.json(NOTHING_FOUND),
  "GET /api/profiles": () => Response.json({ classes: ["Person", "HumanMadeObject"] }),
  "GET /api/search/autocomplete": () =>
    Response.json([
      {
        id: `https://data.test/id/${RECORD_ID}`,
        type: "Person",
        label: "Rembrandt",
        context: "1606–1669",
        source: "local",
        record_id: RECORD_ID,
      },
      {
        id: "http://vocab.getty.edu/aat/300033618",
        type: "Type",
        label: "paintings (visual works)",
        context: null,
        source: "aat",
        record_id: null,
      },
    ]),
  "POST /api/records": () =>
    Response.json(
      { id: CREATED_ID, uri: `https://data.test/id/${CREATED_ID}`, draft_epoch: 1 },
      { status: 201 },
    ),
};

function renderApp(extra: Routes = {}) {
  const requests = stubFetch({ ...api, ...extra });
  const router = createMemoryRouter(routes, { initialEntries: ["/search"] });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <I18nextProvider i18n={createI18n(DEFAULT_LANGUAGE)}>
      <Suspense fallback={null}>
        <App router={router} queryClient={queryClient} />
      </Suspense>
    </I18nextProvider>,
  );
  return { router, requests };
}

async function openPalette(user: ReturnType<typeof userEvent.setup>) {
  await screen.findByRole("heading", { level: 1, name: "Search" });
  await user.keyboard("{Control>}k{/Control}");
  const dialog = await screen.findByRole("dialog", { name: "Go to" });
  const input = within(dialog).getByRole("combobox", { name: "Find a record or an action" });
  await waitFor(() => expect(document.activeElement).toBe(input));
  return { dialog, input };
}

/** A class in the "New record" list: its name, then what it is for. */
const HUMAN_MADE_OBJECT =
  "Human-Made Objecta painting, a print, a sculpture, a copy of a book: a physical thing";
const PERSON = "Personan artist, an author, an owner";

function optionNames(dialog: HTMLElement): string[] {
  return within(dialog)
    .queryAllByRole("option")
    .map((option) => option.textContent ?? "");
}

function activeOption(input: HTMLElement): string {
  const id = input.getAttribute("aria-activedescendant");
  return id === null ? "" : (document.getElementById(id)?.textContent ?? "");
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("isPaletteShortcut", () => {
  const key = { key: "k", metaKey: false, ctrlKey: false, altKey: false, shiftKey: false };
  it.each([
    [{ ...key, ctrlKey: true }, true],
    [{ ...key, metaKey: true }, true],
    [{ ...key, key: "K", ctrlKey: true }, true],
    [key, false],
    [{ ...key, ctrlKey: true, shiftKey: true }, false],
    [{ ...key, ctrlKey: true, altKey: true }, false],
    [{ ...key, key: "j", ctrlKey: true }, false],
  ])("%j → %s", (event, expected) => {
    expect(isPaletteShortcut(event)).toBe(expected);
  });
});

describe("CommandPalette", () => {
  it("opens with Ctrl+K and lists the actions the user may use", async () => {
    const user = userEvent.setup();
    renderApp();
    const { dialog } = await openPalette(user);
    // An Editor may create records but does not manage vocabularies.
    // Only what exists is listed: nothing is "not available yet".
    expect(optionNames(dialog)).toEqual(["New record", "Search", "Review Inbox"]);
    expect(within(dialog).queryByRole("option", { name: /Administration/ })).toBeNull();
  });

  it("opens from the header button too, and Escape closes it", async () => {
    const user = userEvent.setup();
    renderApp();
    await screen.findByRole("heading", { level: 1, name: "Search" });
    await user.click(screen.getByRole("button", { name: "Go to" }));
    const dialog = await screen.findByRole("dialog", { name: "Go to" });
    await user.keyboard("{Escape}");
    await waitFor(() => expect(within(dialog).queryByRole("combobox")).toBeNull());
  });

  it("finds local records and opens the one chosen with the keyboard", async () => {
    const user = userEvent.setup();
    const { router, requests } = renderApp();
    const { dialog, input } = await openPalette(user);
    await user.type(input, "rem");
    await within(dialog).findByRole("option", { name: /Rembrandt/ });
    // The AAT term is not a record of this installation.
    expect(optionNames(dialog)).toEqual(["Search for “rem”", "RembrandtPerson · 1606–1669"]);
    const asked = requests.find((r) => new URL(r.url).pathname === "/api/search/autocomplete");
    expect(new URL(asked?.url ?? "").searchParams.get("q")).toBe("rem");
    expect(activeOption(input)).toBe("Search for “rem”");
    await user.keyboard("{ArrowDown}");
    expect(activeOption(input)).toBe("RembrandtPerson · 1606–1669");
    await user.keyboard("{ArrowDown}"); // wraps
    expect(activeOption(input)).toBe("Search for “rem”");
    await user.keyboard("{ArrowUp}{Enter}");
    await waitFor(() => expect(router.state.location.pathname).toBe(`/edit/${RECORD_ID}`));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("searches for the text with Enter", async () => {
    const user = userEvent.setup();
    const { router } = renderApp();
    const { input } = await openPalette(user);
    await user.type(input, "night watch{Enter}");
    await waitFor(() => expect(router.state.location.search).toBe("?q=night+watch"));
    expect(router.state.location.pathname).toBe("/search");
  });

  it("puts an action first when the text begins its name, so that Enter runs it", async () => {
    const user = userEvent.setup();
    const { router } = renderApp();
    const { dialog, input } = await openPalette(user);
    await user.type(input, "inbox");
    // In the middle of the name: the search for the text stays first.
    expect(optionNames(dialog).slice(0, 2)).toEqual(["Search for “inbox”", "Review Inbox"]);
    await user.clear(input);
    await user.type(input, "rev");
    expect(activeOption(input)).toBe("Review Inbox");
    expect(optionNames(dialog).slice(0, 2)).toEqual(["Review Inbox", "Search for “rev”"]);
    await user.keyboard("{Enter}");
    await waitFor(() => expect(router.state.location.pathname).toBe("/inbox"));
  });

  it("starts a record when “new” is typed and Enter pressed", async () => {
    const user = userEvent.setup();
    const { router } = renderApp();
    const { dialog, input } = await openPalette(user);
    await user.type(input, "New rec");
    expect(activeOption(input)).toBe("New record");
    // The plain "Search" action is left out while there is text: "Search for …" is the search.
    expect(optionNames(dialog).slice(0, 2)).toEqual(["New record", "Search for “New rec”"]);
    await user.keyboard("{Enter}");
    await within(dialog).findByRole("heading", { name: "New record" });
    expect(router.state.location.search).toBe("");
  });

  it("has a New record button in the header that opens the classes; Escape closes", async () => {
    const user = userEvent.setup();
    renderApp();
    await screen.findByRole("heading", { level: 1, name: "Search" });
    await user.click(screen.getByRole("button", { name: "New record" }));
    const dialog = await screen.findByRole("dialog", { name: "New record" });
    const input = within(dialog).getByRole("combobox", {
      name: "Class or template of the new record",
    });
    await waitFor(() => expect(document.activeElement).toBe(input));
    // Each class says in a few words what it is for.
    const person = await within(dialog).findByRole("option", { name: /^Person/ });
    expect(person.textContent).toBe("Personan artist, an author, an owner");
    // There is no list of actions behind it to go back to.
    await user.keyboard("{Escape}");
    await waitFor(() => expect(within(dialog).queryByRole("combobox")).toBeNull());
  });

  it("offers New record only to those who may edit", async () => {
    renderApp({ "GET /auth/me": () => Response.json({ ...EDITOR, permissions: [] }) });
    await screen.findByRole("heading", { level: 1, name: "Search" });
    expect(screen.getByRole("button", { name: "Go to" })).toBeDefined();
    expect(screen.queryByRole("button", { name: "New record" })).toBeNull();
  });

  it("creates a new record of the chosen class and opens it", async () => {
    const user = userEvent.setup();
    const { router, requests } = renderApp();
    const { dialog, input } = await openPalette(user);
    await user.keyboard("{Enter}"); // "New record" is first
    await within(dialog).findByRole("heading", { name: "New record" });
    await within(dialog).findByRole("option", { name: /^Person/ });
    expect(optionNames(dialog)).toEqual([HUMAN_MADE_OBJECT, PERSON]);
    // Escape goes back to the actions, not out of the palette.
    await user.keyboard("{Escape}");
    await within(dialog).findByRole("heading", { name: "Go to" });
    await user.keyboard("{Enter}");
    await within(dialog).findByRole("option", { name: /^Person/ });
    await user.type(within(dialog).getByRole("combobox"), "pers{Enter}");
    await waitFor(() => expect(router.state.location.pathname).toBe(`/edit/${CREATED_ID}`));
    const post = requests.find((r) => r.method === "POST");
    expect(await post?.json()).toEqual({ type: "Person" });
    expect(input.isConnected).toBe(false);
  });

  describe("starter templates (Step 2.10)", () => {
    const templates = [
      {
        name: "HumanMadeObject-with-visual-item",
        class: "HumanMadeObject",
        label: { en: "Object and its visual content" },
        description: null,
        classes: ["VisualItem", "HumanMadeObject"],
      },
      {
        name: "HumanMadeObject-painting",
        class: "HumanMadeObject",
        label: { en: "Painting" },
        description: null,
        classes: ["HumanMadeObject"],
      },
      {
        // No UI Profile for its class: not offered.
        name: "Place-city",
        class: "Place",
        label: { en: "City" },
        description: null,
        classes: ["Place"],
      },
    ];
    const created = {
      id: CREATED_ID,
      uri: `https://data.test/id/${CREATED_ID}`,
      draft_epoch: 0,
      records: [{ id: CREATED_ID, uri: `https://data.test/id/${CREATED_ID}`, draft_epoch: 0 }],
    };
    const withTemplates: Routes = {
      "GET /api/templates": () => Response.json(templates),
      "POST /api/records/from-template/HumanMadeObject-painting": () =>
        Response.json(created, { status: 201 }),
      "POST /api/records/from-template/HumanMadeObject-with-visual-item": () =>
        Response.json(created, { status: 201 }),
    };

    async function openNewRecord(user: ReturnType<typeof userEvent.setup>) {
      const { dialog } = await openPalette(user);
      await user.keyboard("{Enter}"); // "New record" is first
      await within(dialog).findByRole("heading", { name: "New record" });
      await within(dialog).findByRole("option", { name: /Painting/ });
      return dialog;
    }

    it("lists the templates of the classes with a form, by class, after the classes", async () => {
      const user = userEvent.setup();
      renderApp(withTemplates);
      const dialog = await openNewRecord(user);
      expect(optionNames(dialog)).toEqual([
        HUMAN_MADE_OBJECT,
        PERSON,
        "Object and its visual contentVisual Item + Human-Made Object",
        "PaintingHuman-Made Object",
      ]);
      expect(within(dialog).getByRole("group", { name: "Templates" })).toBeDefined();
      await user.type(within(dialog).getByRole("combobox"), "visual");
      expect(optionNames(dialog)).toEqual([
        "Object and its visual contentVisual Item + Human-Made Object",
      ]);
    });

    it("creates a one-record template at once and opens it", async () => {
      const user = userEvent.setup();
      const { router, requests } = renderApp(withTemplates);
      const dialog = await openNewRecord(user);
      await user.type(within(dialog).getByRole("combobox"), "paint{Enter}");
      await waitFor(() => expect(router.state.location.pathname).toBe(`/edit/${CREATED_ID}`));
      const post = requests.find((r) => r.method === "POST");
      expect(new URL(post?.url ?? "").pathname).toBe(
        "/api/records/from-template/HumanMadeObject-painting",
      );
    });

    it("asks a composite for the title of its records first; Escape goes back", async () => {
      const user = userEvent.setup();
      const { router, requests } = renderApp(withTemplates);
      const dialog = await openNewRecord(user);
      await user.type(within(dialog).getByRole("combobox"), "visual{Enter}");
      const heading = "New record: Object and its visual content";
      await within(dialog).findByRole("heading", { name: heading });
      const title = within(dialog).getByRole("textbox", { name: "Title of the new records" });
      expect(document.activeElement).toBe(title);
      expect(within(dialog).queryByRole("listbox")).toBeNull();
      expect(requests.some((r) => r.method === "POST")).toBe(false);
      // Enter with no title does nothing; Escape goes back to the list.
      await user.keyboard("{Enter}");
      expect(requests.some((r) => r.method === "POST")).toBe(false);
      await user.keyboard("{Escape}");
      await within(dialog).findByRole("heading", { name: "New record" });
      await user.type(within(dialog).getByRole("combobox"), "visual{Enter}");
      await within(dialog).findByRole("heading", { name: heading });
      await user.keyboard("The Harbour{Enter}");
      await waitFor(() => expect(router.state.location.pathname).toBe(`/edit/${CREATED_ID}`));
      const post = requests.find((r) => r.method === "POST");
      expect(new URL(post?.url ?? "").pathname).toBe(
        "/api/records/from-template/HumanMadeObject-with-visual-item",
      );
      expect(await post?.json()).toEqual({ title: "The Harbour" });
    });
  });
});

describe("CommandPalette while the page suspends (issue #258)", () => {
  /** Mounts, when `reveal` is called, a part that never finishes loading (say, a namespace). */
  let reveal: () => void = () => undefined;
  const LATE_PAGE = "Late page";
  const never = new Promise<never>(() => undefined);

  function Loading(): never {
    return use(never);
  }

  function LatePage() {
    const [late, setLate] = useState(false);
    reveal = () => setLate(true);
    return (
      <>
        <h1>{LATE_PAGE}</h1>
        {late && <Loading />}
      </>
    );
  }

  /** Whether `element` or an ancestor is hidden the way React hides suspended content. */
  function hidden(element: Element): boolean {
    for (let node: Element | null = element; node !== null; node = node.parentElement) {
      if (node instanceof HTMLElement && node.style.display === "none") {
        return true;
      }
    }
    return false;
  }

  it("keeps the open palette shown and focused when the page suspends after showing", async () => {
    const user = userEvent.setup();
    stubFetch(api);
    const router = createMemoryRouter(
      [{ element: <AppShell />, children: [{ path: "/late", element: <LatePage /> }] }],
      { initialEntries: ["/late"] },
    );
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <I18nextProvider i18n={createI18n(DEFAULT_LANGUAGE)}>
        <Suspense fallback={null}>
          <App router={router} queryClient={queryClient} />
        </Suspense>
      </I18nextProvider>,
    );
    const page = await screen.findByRole("heading", { level: 1, name: LATE_PAGE });
    await screen.findByRole("button", { name: "Go to" });
    await user.keyboard("{Control>}k{/Control}");
    const dialog = await screen.findByRole("dialog", { name: "Go to" });
    const input = within(dialog).getByRole("combobox", { name: "Find a record or an action" });
    await waitFor(() => expect(document.activeElement).toBe(input));

    // An update that is not a transition (data arriving) mounts a part that suspends. Only the
    // page may wait: were the header hidden too, the browser would take the palette's focus.
    act(() => reveal());
    await waitFor(() => expect(hidden(page)).toBe(true));
    expect(hidden(input)).toBe(false);
    expect(document.activeElement).toBe(input);
    await user.keyboard("rem");
    expect(input).toHaveProperty("value", "rem");
  });
});
