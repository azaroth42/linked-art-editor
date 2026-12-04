import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { I18nextProvider } from "react-i18next";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type * as Y from "yjs";

import type { UiProfile } from "../api/hooks/editing.ts";
import { errorResponse, type Handler, stubFetch } from "../api/testing.ts";
import { createI18n, DEFAULT_LANGUAGE } from "../i18n/index.ts";
import { BUNDLE, draft, ORIGIN, projected, slot } from "../widgets/testing.tsx";
import { useSmartPaste } from "../widgets/useSmartPaste.tsx";
import { DropProvider } from "./DropProvider.tsx";
import type { IntrospectResult } from "./introspection.ts";
import { UrlDropZone } from "./UrlDropZone.tsx";

const IMAGE_URL = "https://media.example.org/45567.jpg";
const IMAGE_OBJECT = {
  type: "DigitalObject",
  format: "image/jpeg",
  access_point: [{ id: IMAGE_URL, type: "DigitalObject" }],
};
const IMAGE: IntrospectResult = {
  kind: "image",
  url: IMAGE_URL,
  final_url: IMAGE_URL,
  content_type: "image/jpeg",
  title: null,
  suggested: "representation",
  fragments: {
    representation: { type: "VisualItem", digitally_shown_by: [IMAGE_OBJECT] },
    subject_of: { type: "LinguisticObject", digitally_carried_by: [IMAGE_OBJECT] },
  },
  reference_type: null,
};

const PLACE_PROFILE: UiProfile = {
  class: "Place",
  version: 1,
  sections: [
    {
      id: "main",
      label: { en: "Main" },
      advanced: false,
      slots: [
        slot({
          id: "boundary",
          label: { en: "Boundary" },
          path: "defined_by",
          widget: "wkt",
          multiple: false,
        }),
      ],
    },
  ],
};

/** A text field with Smart Paste, as `TextWidget` has it. */
function PasteField() {
  const smartPaste = useSmartPaste();
  return (
    <>
      {/* eslint-disable-next-line i18next/no-literal-string -- test control */}
      <label htmlFor="paste">Notes</label>
      <textarea id="paste" onPaste={smartPaste.onPaste} />
      {smartPaste.offer}
    </>
  );
}

function renderZone(
  doc: Y.Doc,
  onAnnounce: (message: string) => void,
  { profile = null, recordClass = "HumanMadeObject" } = {} as {
    profile?: UiProfile | null;
    recordClass?: string;
  },
) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <I18nextProvider i18n={createI18n(DEFAULT_LANGUAGE)}>
      <QueryClientProvider client={queryClient}>
        <DropProvider
          doc={doc}
          profile={profile}
          bundle={BUNDLE}
          origin={ORIGIN}
          recordClass={recordClass}
          disabled={false}
          onAnnounce={onAnnounce}
        >
          <UrlDropZone />
          <PasteField />
        </DropProvider>
      </QueryClientProvider>
    </I18nextProvider>,
  );
}

function answer(result: IntrospectResult | Response): Handler {
  return async (request) => {
    const body = (await request.json()) as { url: string };
    expect(body.url).toBe(IMAGE_URL);
    return result instanceof Response ? result : Response.json(result);
  };
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("UrlDropZone", () => {
  beforeEach(() => {
    stubFetch({ "POST /api/introspect": answer(IMAGE) });
  });

  it("looks up a typed address and adds the suggested representation", async () => {
    const user = userEvent.setup();
    const doc = draft();
    const onAnnounce = vi.fn();
    renderZone(doc, onAnnounce);
    await user.type(await screen.findByLabelText("Web address"), IMAGE_URL);
    await user.click(screen.getByRole("button", { name: "Look up" }));
    const dialog = await screen.findByTestId("drop-disambiguation");
    expect(dialog.textContent).toContain("An image.");
    const suggested = screen.getByRole("button", {
      name: "Add as representation (an image of it)",
    });
    expect(document.activeElement).toBe(suggested);
    await user.click(suggested);
    expect(screen.queryByTestId("drop-disambiguation")).toBeNull();
    expect(onAnnounce).toHaveBeenCalledWith(
      `Added ${IMAGE_URL}: Add as representation (an image of it).`,
    );
    expect(projected(doc).representation).toEqual([
      {
        id: "<node>",
        type: "VisualItem",
        digitally_shown_by: [{ ...IMAGE_OBJECT, id: "<node>" }],
      },
    ]);
  });

  it("looks up a dropped link and adds nothing on Cancel", async () => {
    const user = userEvent.setup();
    const doc = draft();
    renderZone(doc, vi.fn());
    const zone = await screen.findByTestId("url-drop-zone");
    const data = {
      types: ["text/uri-list"],
      getData: (type: string) => (type === "text/uri-list" ? IMAGE_URL : ""),
      dropEffect: "none",
    };
    expect(fireEvent.dragOver(zone, { dataTransfer: data })).toBe(false); // accepted
    fireEvent.drop(zone, { dataTransfer: data });
    await screen.findByTestId("drop-disambiguation");
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByTestId("drop-disambiguation")).toBeNull();
    expect(projected(doc)).not.toHaveProperty("representation");
  });

  it("shows why an address was refused", async () => {
    stubFetch({
      "POST /api/introspect": answer(
        errorResponse(422, "LAE-NET-003", "/api/introspect", { address: "127.0.0.1" }),
      ),
    });
    const user = userEvent.setup();
    renderZone(draft(), vi.fn());
    await user.type(await screen.findByLabelText("Web address"), IMAGE_URL);
    await user.click(screen.getByRole("button", { name: "Look up" }));
    const error = await screen.findByTestId("introspect-error");
    expect(error.textContent).not.toBe("");
    expect(screen.getByLabelText("Web address").getAttribute("aria-invalid")).toBe("true");
  });
});

describe("Smart Paste", () => {
  it("offers to add a pasted link", async () => {
    stubFetch({ "POST /api/introspect": answer(IMAGE) });
    const user = userEvent.setup();
    const doc = draft();
    renderZone(doc, vi.fn());
    const field = await screen.findByLabelText("Notes");
    fireEvent.paste(field, { clipboardData: { getData: () => IMAGE_URL } });
    const offer = await screen.findByTestId("smart-paste");
    expect(offer.textContent).toContain("An image.");
    await user.click(screen.getByRole("button", { name: "Add to the record…" }));
    await user.click(
      await screen.findByRole("button", {
        name: "Add as subject_of (a page or document about it)",
      }),
    );
    await waitFor(() => expect(projected(doc).subject_of).toHaveLength(1));
  });

  it("offers pasted WKT, normalized, for the record's boundary", async () => {
    const requests = stubFetch({});
    const user = userEvent.setup();
    const doc = draft();
    const onAnnounce = vi.fn();
    renderZone(doc, onAnnounce, { profile: PLACE_PROFILE, recordClass: "Place" });
    const field = await screen.findByLabelText("Notes");
    fireEvent.paste(field, {
      clipboardData: { getData: () => "POLYGON((0 0, 0 1, 1 1, 1 0))" },
    });
    await screen.findByTestId("smart-paste");
    await user.click(screen.getByRole("button", { name: "Use as Boundary" }));
    expect(projected(doc).defined_by).toBe("POLYGON((0 0, 1 0, 1 1, 0 1, 0 0))");
    expect(onAnnounce).toHaveBeenCalledWith("The geometry was written to Boundary.");
    expect(requests.filter((request) => request.url.includes("introspect"))).toEqual([]);
  });

  it("ignores pasted WKT when the record has no boundary", async () => {
    stubFetch({});
    renderZone(draft(), vi.fn());
    const field = await screen.findByLabelText("Notes");
    fireEvent.paste(field, { clipboardData: { getData: () => "POINT(1 2)" } });
    expect(screen.queryByTestId("smart-paste")).toBeNull();
  });
});
