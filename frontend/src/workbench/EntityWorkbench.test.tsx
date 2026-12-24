import { cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type * as Y from "yjs";

import type { UiProfile } from "../api/hooks/editing.ts";
import { stubFetch } from "../api/testing.ts";
import { DropProvider } from "../editor/DropProvider.tsx";
import { BUNDLE, draft, ORIGIN, projected, renderWidget, slot } from "../widgets/testing.tsx";
import { EntityWorkbench } from "./EntityWorkbench.tsx";
import type { WorkbenchEntity } from "./refPayload.ts";
import { rememberRecent, storageKey } from "./workbenchStore.ts";

const RECORD_CLASS = "HumanMadeObject";

const USER = "user-1";
const REMBRANDT: WorkbenchEntity = {
  id: "https://data.test/id/rembrandt",
  type: "Person",
  _label: "Rembrandt",
  recordId: "rembrandt",
};
const LEIDEN: WorkbenchEntity = {
  id: "https://data.test/id/leiden",
  type: "Place",
  _label: "Leiden",
  recordId: null,
};

const PROFILE: UiProfile = {
  class: "HumanMadeObject",
  version: 1,
  sections: [
    {
      id: "main",
      label: { en: "Main" },
      advanced: false,
      slots: [
        slot({
          id: "production",
          label: { en: "Production" },
          path: "produced_by",
          widget: "production",
          multiple: false,
        }),
        slot({
          id: "current_owner",
          label: { en: "Current owner" },
          path: "current_owner",
          widget: "entity_ref",
          allowed_classes: ["Person", "Group"],
        }),
      ],
    },
  ],
};

function renderWorkbench(doc: Y.Doc, onAnnounce: (message: string) => void, disabled = false) {
  return renderWidget(
    <MemoryRouter>
      <DropProvider
        doc={doc}
        profile={PROFILE}
        bundle={BUNDLE}
        origin={ORIGIN}
        recordClass={RECORD_CLASS}
        disabled={disabled}
        onAnnounce={onAnnounce}
      >
        <EntityWorkbench userId={USER} />
      </DropProvider>
    </MemoryRouter>,
    doc,
  );
}

beforeEach(() => {
  localStorage.clear();
  stubFetch({});
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("EntityWorkbench", () => {
  it("searches without asking for facet counts", async () => {
    const user = userEvent.setup();
    const requests = stubFetch({
      "GET /api/search": () =>
        Response.json({
          q: "rem",
          page: 1,
          page_size: 20,
          total: 1,
          results: [{ uri: REMBRANDT.id, id: "rembrandt", type: "Person", label: "Rembrandt" }],
          facets: [],
        }),
    });
    localStorage.setItem(storageKey("open", USER), "true");
    renderWorkbench(draft(), vi.fn());
    await user.click(await screen.findByRole("tab", { name: "Search" }));
    await user.type(await screen.findByRole("searchbox"), "rem");
    await screen.findByText("Rembrandt");
    const paths = requests.map((request) => new URL(request.url).pathname);
    expect(paths).toContain("/api/search");
    expect(paths).not.toContain("/api/search/facets");
  });

  it("is closed until opened, and remembers that it is open", async () => {
    const user = userEvent.setup();
    renderWorkbench(draft(), vi.fn());
    const toggle = await screen.findByRole("button", { name: "Show Entity Workbench" });
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    await user.click(toggle);
    expect(screen.getByRole("tab", { name: "Pinned" }).getAttribute("aria-selected")).toBe("true");
    expect(localStorage.getItem(storageKey("open", USER))).toBe("true");
  });

  it("pins a recent record, and the tabs move with the arrow keys", async () => {
    const user = userEvent.setup();
    localStorage.setItem(storageKey("open", USER), "true");
    rememberRecent(USER, LEIDEN);
    rememberRecent(USER, REMBRANDT);
    renderWorkbench(draft(), vi.fn());
    const pinnedTab = await screen.findByRole("tab", { name: "Pinned" });
    expect(screen.getByText(/Nothing pinned yet/)).toBeTruthy();
    pinnedTab.focus();
    await user.keyboard("{ArrowLeft}");
    const recentTab = screen.getByRole("tab", { name: "Recent" });
    expect(document.activeElement).toBe(recentTab);
    expect(recentTab.getAttribute("aria-selected")).toBe("true");
    const items = screen.getAllByTestId("workbench-item");
    expect(items.map((item) => within(item).getAllByText(/./)[0]?.textContent)).toEqual([
      "Rembrandt",
      "Leiden",
    ]);
    const pin = screen.getByRole("button", { name: "Pin (Rembrandt)" });
    await user.click(pin);
    expect(pin.getAttribute("aria-pressed")).toBe("true");
    await user.click(screen.getByRole("tab", { name: "Pinned" }));
    expect(screen.getAllByTestId("workbench-item")).toHaveLength(1);
    expect(JSON.parse(localStorage.getItem(storageKey("pinned", USER)) ?? "[]")).toEqual([
      REMBRANDT,
    ]);
  });

  it("links a pinned person as a contributor from the keyboard, once", async () => {
    const user = userEvent.setup();
    const doc = draft();
    const onAnnounce = vi.fn();
    localStorage.setItem(storageKey("open", USER), "true");
    localStorage.setItem(storageKey("pinned", USER), JSON.stringify([REMBRANDT]));
    renderWorkbench(doc, onAnnounce);
    const button = await screen.findByRole("button", { name: "Link to slot… (Rembrandt)" });
    button.focus();
    await user.keyboard("{Enter}");
    const menu = screen.getByRole("menu", { name: "Slots for Rembrandt" });
    const items = within(menu).getAllByRole("menuitem");
    expect(items.map((item) => item.textContent)).toEqual([
      "Contributors (Production)",
      "Current owner",
    ]);
    expect(document.activeElement).toBe(items[0]);
    await user.keyboard("{Enter}");
    expect(screen.queryByRole("menu")).toBeNull();
    expect(document.activeElement).toBe(button);
    expect(onAnnounce).toHaveBeenLastCalledWith("Linked Rembrandt to Contributors (Production).");
    const production = projected(doc).produced_by as { part: unknown[] };
    expect(production.part).toEqual([
      {
        id: "<node>",
        type: "Production",
        carried_out_by: [{ id: REMBRANDT.id, type: "Person", _label: "Rembrandt" }],
      },
    ]);

    // Again: nothing changes.
    await user.keyboard("{ArrowDown}");
    await user.keyboard("{Enter}");
    expect(onAnnounce).toHaveBeenLastCalledWith(
      "Rembrandt is already in Contributors (Production).",
    );
    expect((projected(doc).produced_by as { part: unknown[] }).part).toHaveLength(1);

    // The second item, by arrow key; Escape closes without linking.
    await user.keyboard("{ArrowDown}{ArrowDown}");
    expect(document.activeElement?.textContent).toBe("Current owner");
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("menu")).toBeNull());
    expect(projected(doc).current_owner).toBeUndefined();
  });

  it("says when no field takes the item", async () => {
    const user = userEvent.setup();
    localStorage.setItem(storageKey("open", USER), "true");
    localStorage.setItem(storageKey("pinned", USER), JSON.stringify([LEIDEN]));
    renderWorkbench(draft(), vi.fn());
    await user.click(await screen.findByRole("button", { name: "Link to slot… (Leiden)" }));
    expect(screen.getByRole("menuitem").textContent).toBe("No field of this record takes a Place.");
  });

  it("offers no linking while editing is not allowed", async () => {
    localStorage.setItem(storageKey("open", USER), "true");
    localStorage.setItem(storageKey("pinned", USER), JSON.stringify([REMBRANDT]));
    renderWorkbench(draft(), vi.fn(), true);
    const button = await screen.findByRole("button", { name: "Link to slot… (Rembrandt)" });
    expect((button as HTMLButtonElement).disabled).toBe(true);
  });
});
