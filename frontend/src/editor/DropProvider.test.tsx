import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { I18nextProvider } from "react-i18next";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type * as Y from "yjs";

import type { UiProfile } from "../api/hooks/editing.ts";
import { stubFetch } from "../api/testing.ts";
import { createI18n, DEFAULT_LANGUAGE } from "../i18n/index.ts";
import { AAT, BUNDLE, draft, ORIGIN, projected, slot } from "../widgets/testing.tsx";
import { REF_MIME, type RefPayload } from "../workbench/refPayload.ts";
import { useEditorDrop } from "./dropContext.ts";
import { DropProvider } from "./DropProvider.tsx";
import { ProfileRenderer } from "./ProfileRenderer.tsx";
import { EXPAND_DELAY } from "./ProfileSectionView.tsx";
import { NOTHING_KNOWN } from "../vocab/concepts.ts";

const RECORD_CLASS = "HumanMadeObject";

const PERSON: RefPayload = {
  id: "https://data.test/id/rembrandt",
  type: "Person",
  _label: "Rembrandt",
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
        slot({ id: "title", path: "identified_by[Name]", widget: "langtext" }),
        slot({ id: "identifiers", path: "identified_by[Identifier]", widget: "identifier" }),
        slot({
          id: "style",
          path: "classified_as",
          widget: "classification",
          value_set: "vocab:style",
        }),
        slot({ id: "production", path: "produced_by", widget: "production", multiple: false }),
      ],
    },
    {
      id: "ownership",
      label: { en: "Ownership" },
      advanced: true,
      slots: [
        slot({
          id: "current_owner",
          path: "current_owner",
          widget: "entity_ref",
          allowed_classes: ["Person", "Group"],
        }),
      ],
    },
  ],
};

/** Starts and ends a native drag of `PERSON` from this tab, as a workbench item's link does. */
function DragSource() {
  const drop = useEditorDrop();
  return (
    <>
      {/* eslint-disable i18next/no-literal-string -- test controls */}
      <button type="button" onClick={() => drop?.setNativeActive(PERSON)}>
        start
      </button>
      <button type="button" onClick={() => drop?.setNativeActive(null)}>
        end
      </button>
      {/* eslint-enable i18next/no-literal-string */}
    </>
  );
}

function renderForm(doc: Y.Doc, onAnnounce: (message: string) => void) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <I18nextProvider i18n={createI18n(DEFAULT_LANGUAGE)}>
      <QueryClientProvider client={queryClient}>
        <DropProvider
          doc={doc}
          profile={PROFILE}
          bundle={BUNDLE}
          origin={ORIGIN}
          recordClass={RECORD_CLASS}
          disabled={false}
          onAnnounce={onAnnounce}
        >
          <DragSource />
          <ProfileRenderer
            profile={PROFILE}
            known={NOTHING_KNOWN}
            doc={doc}
            origin={ORIGIN}
            disabled={false}
            bundle={BUNDLE}
            refLabels={new Map()}
          />
        </DropProvider>
      </QueryClientProvider>
    </I18nextProvider>,
  );
}

/** A native drag's data, as a workbench item puts it. */
function transfer(payload: RefPayload | null) {
  return {
    types: [REF_MIME, "text/uri-list"],
    getData: (type: string) =>
      type === REF_MIME && payload !== null ? JSON.stringify(payload) : "",
    dropEffect: "none",
  };
}

const frame = (id: string) => document.querySelector<HTMLElement>(`[data-slot="${id}"]`);

beforeEach(() => {
  stubFetch({});
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("drop targets in the form", () => {
  it("marks the slots that take a dragged person and dims the others", async () => {
    const doc = draft({ identified_by: [{ type: "Identifier", content: "A 1" }] });
    renderForm(doc, vi.fn());
    await screen.findByText("Main");
    expect(frame("production")?.hasAttribute("data-drop-valid")).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "start" }));
    expect(frame("production")?.dataset.dropValid).toBe("true");
    expect(frame("identifiers")?.dataset.dropValid).toBe("true");
    expect(frame("title")?.dataset.dropValid).toBe("false");
    // The collapsed section's details hold a slot that takes it.
    const details = screen.getByRole("button", { name: "Add details" }).parentElement;
    expect(details?.dataset.dropValid).toBe("true");
    fireEvent.click(screen.getByRole("button", { name: "end" }));
    expect(frame("production")?.hasAttribute("data-drop-valid")).toBe(false);
  });

  it("does not write a concept the record has as a local record of it (issue #359)", async () => {
    const local = "https://data.test/id/01a2a4c4-0af4-7464-a5cb-fd3cf8aaf6e3";
    const baroque: RefPayload = { id: `${AAT}300021140`, type: "Type", _label: "Baroque" };
    stubFetch({
      "GET /api/vocab/entity-labels": () =>
        Response.json([
          {
            uri: local,
            type: "Type",
            label: "barok",
            vocab_ids: [],
            metatype_uris: [],
            equivalents: [baroque.id],
          },
        ]),
    });
    const held = [{ id: local, type: "Type" }];
    const doc = draft({ classified_as: held });
    const onAnnounce = vi.fn();
    renderForm(doc, onAnnounce);
    await screen.findByText("Main");
    const data = { dataTransfer: transfer(baroque) };
    fireEvent.dragOver(frame("style") as HTMLElement, data);
    fireEvent.drop(frame("style") as HTMLElement, data);
    await waitFor(() => expect(onAnnounce).toHaveBeenCalledWith("Baroque is already in Style."));
    expect(projected(doc).classified_as).toEqual(held);
  });

  it("writes a native drop on a valid slot and announces it", async () => {
    const doc = draft();
    const onAnnounce = vi.fn();
    renderForm(doc, onAnnounce);
    await screen.findByText("Main");
    fireEvent.click(screen.getByRole("button", { name: "start" }));
    const target = frame("production") as HTMLElement;
    const data = transfer(PERSON);
    expect(fireEvent.dragOver(target, { dataTransfer: data })).toBe(false); // accepted
    fireEvent.drop(target, { dataTransfer: data });
    expect(onAnnounce).toHaveBeenCalledWith("Linked Rembrandt to Contributors (Production).");
    expect((projected(doc).produced_by as { part: unknown[] }).part).toHaveLength(1);
    // The drag is over.
    expect(frame("production")?.hasAttribute("data-drop-valid")).toBe(false);
  });

  it("refuses a dragged person on a slot that does not take it", async () => {
    const doc = draft();
    renderForm(doc, vi.fn());
    await screen.findByText("Main");
    fireEvent.click(screen.getByRole("button", { name: "start" }));
    expect(
      fireEvent.dragOver(frame("title") as HTMLElement, { dataTransfer: transfer(PERSON) }),
    ).toBe(true); // not prevented: no drop here
  });

  it("checks a drop from another tab when it lands", async () => {
    const doc = draft();
    const onAnnounce = vi.fn();
    renderForm(doc, onAnnounce);
    await screen.findByText("Main");
    // No drag started in this tab: any slot lets it over, the drop is checked.
    const title = frame("title") as HTMLElement;
    expect(fireEvent.dragOver(title, { dataTransfer: transfer(null) })).toBe(false);
    fireEvent.drop(title, { dataTransfer: transfer(PERSON) });
    expect(onAnnounce).toHaveBeenCalledWith("Rembrandt cannot be linked there.");
    fireEvent.drop(frame("production") as HTMLElement, { dataTransfer: transfer(PERSON) });
    expect(onAnnounce).toHaveBeenLastCalledWith("Linked Rembrandt to Contributors (Production).");
  });

  it("opens a collapsed section after hovering it during a drag", async () => {
    const doc = draft();
    renderForm(doc, vi.fn());
    await screen.findByText("Main");
    vi.useFakeTimers();
    fireEvent.click(screen.getByRole("button", { name: "start" }));
    const section = document.querySelector<HTMLElement>('[data-section="ownership"]');
    fireEvent.dragEnter(section as HTMLElement, { dataTransfer: transfer(PERSON) });
    act(() => {
      vi.advanceTimersByTime(EXPAND_DELAY - 50);
    });
    expect(screen.getByRole("button", { name: "Add details" })).toBeTruthy();
    act(() => {
      vi.advanceTimersByTime(100);
    });
    expect(screen.getByRole("button", { name: "Hide details" })).toBeTruthy();
    expect(frame("current_owner")?.dataset.dropValid).toBe("true");
  });

  it("drops on one identifier as who assigned it", async () => {
    const doc = draft({
      identified_by: [
        { type: "Identifier", content: "A 1" },
        { type: "Identifier", content: "A 2" },
      ],
    });
    const onAnnounce = vi.fn();
    renderForm(doc, onAnnounce);
    await screen.findByText("Main");
    fireEvent.click(screen.getByRole("button", { name: "start" }));
    const entries = document.querySelectorAll<HTMLElement>(
      '[data-slot="identifiers"] [data-drop-valid="true"]',
    );
    expect(entries).toHaveLength(2);
    fireEvent.drop(entries[1] as HTMLElement, { dataTransfer: transfer(PERSON) });
    expect(onAnnounce).toHaveBeenCalledWith("Linked Rembrandt to Assigned by (Identifiers 2).");
    const identifiers = projected(doc).identified_by as { assigned_by?: unknown }[];
    expect(identifiers[0]?.assigned_by).toBeUndefined();
    expect(identifiers[1]?.assigned_by).toBeDefined();
  });
});
