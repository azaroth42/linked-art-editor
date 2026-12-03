import { QueryClient } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Suspense } from "react";
import { I18nextProvider } from "react-i18next";
import { createMemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { EDITOR, type Routes, stubFetch } from "../api/testing.ts";
import { createI18n, DEFAULT_LANGUAGE } from "../i18n/index.ts";
import { App } from "./App.tsx";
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
    expect(optionNames(dialog)).toEqual([
      "New record",
      "Search",
      "Inbox(not available yet)",
      "Administration(not available yet)",
    ]);
    const inbox = within(dialog).getByRole("option", { name: /Inbox/ });
    expect(inbox.getAttribute("aria-disabled")).toBe("true");
  });

  it("opens from the header button too, and Escape closes it", async () => {
    const user = userEvent.setup();
    renderApp();
    await screen.findByRole("heading", { level: 1, name: "Search" });
    await user.click(screen.getByRole("button", { name: "Commands" }));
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

  it("filters the actions and ignores an unavailable one", async () => {
    const user = userEvent.setup();
    const { router } = renderApp();
    const { dialog, input } = await openPalette(user);
    await user.type(input, "inb");
    await user.keyboard("{ArrowDown}");
    expect(activeOption(input)).toBe("Inbox(not available yet)");
    await user.keyboard("{Enter}");
    expect(router.state.location.pathname).toBe("/search");
    expect(within(dialog).getByRole("combobox")).toBeDefined();
  });

  it("creates a new record of the chosen class and opens it", async () => {
    const user = userEvent.setup();
    const { router, requests } = renderApp();
    const { dialog, input } = await openPalette(user);
    await user.keyboard("{Enter}"); // "New record" is first
    await within(dialog).findByRole("heading", { name: "New record" });
    await within(dialog).findByRole("option", { name: "Person" });
    expect(optionNames(dialog)).toEqual(["Object", "Person"]);
    // Escape goes back to the actions, not out of the palette.
    await user.keyboard("{Escape}");
    await within(dialog).findByRole("heading", { name: "Go to" });
    await user.keyboard("{Enter}");
    await within(dialog).findByRole("option", { name: "Person" });
    await user.type(within(dialog).getByRole("combobox"), "pers{Enter}");
    await waitFor(() => expect(router.state.location.pathname).toBe(`/edit/${CREATED_ID}`));
    const post = requests.find((r) => r.method === "POST");
    expect(await post?.json()).toEqual({ type: "Person" });
    expect(input.isConnected).toBe(false);
  });
});
