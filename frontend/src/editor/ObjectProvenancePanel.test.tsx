import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Suspense, useState } from "react";
import { I18nextProvider } from "react-i18next";
import { createMemoryRouter, RouterProvider } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { BacklinkSummary } from "../api/hooks/curation.ts";
import { stubFetch } from "../api/testing.ts";
import { createI18n, DEFAULT_LANGUAGE } from "../i18n/index.ts";
import { ObjectProvenancePanel, provenanceEntries } from "./ObjectProvenancePanel.tsx";

// Issue #209: an object's provenance events, read-only from the backlinks, and "New provenance
// event for this object".

const ID = "0192f0c1-7b1e-7c3a-9d2e-5a1b2c3d4e5f";
const URI = `https://data.test/id/${ID}`;
const PURCHASE = "0192f0c1-7b1e-7c3a-9d2e-00000000000a";
const LOAN = "0192f0c1-7b1e-7c3a-9d2e-00000000000b";
const MAKER = "0192f0c1-7b1e-7c3a-9d2e-00000000000c";
const CREATED = "0192f0c1-7b1e-7c3a-9d2e-00000000000d";
const CRM = "http://www.cidoc-crm.org/cidoc-crm/";
const LABEL = "Spring";
const OPENED = "opened";

function item(id: string, label: string, path: string) {
  return { uri: `https://data.test/id/${id}`, id, type: "Activity", label, path };
}

const SUMMARY: BacklinkSummary = {
  total: 3,
  predicates: [
    {
      predicate: `${CRM}P14_carried_out_by`,
      term: "carried_out_by",
      count: 1,
      items: [{ ...item(MAKER, "Engine One", "/produced_by/carried_out_by/0"), type: "Group" }],
    },
    {
      predicate: `${CRM}P24_transferred_title_of`,
      term: "transferred_title_of",
      count: 3,
      items: [item(PURCHASE, "Purchase of Spring", "/part/0/transferred_title_of/0")],
    },
    {
      predicate: `${CRM}P30_transferred_custody_of`,
      term: "transferred_custody_of",
      count: 2,
      items: [
        item(PURCHASE, "Purchase of Spring", "/part/1/transferred_custody_of/0"),
        item(LOAN, "Loan of Spring to AIC", "/part/0/transferred_custody_of/0"),
      ],
    },
  ],
};

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function Harness({ mayEdit }: { mayEdit: boolean }) {
  const [expanded, setExpanded] = useState(false);
  return (
    <ObjectProvenancePanel
      recordId={ID}
      recordUri={URI}
      label={LABEL}
      expanded={expanded}
      onToggle={setExpanded}
      mayEdit={mayEdit}
    />
  );
}

function renderPanel(mayEdit = true) {
  const router = createMemoryRouter(
    [
      { path: "/", element: <Harness mayEdit={mayEdit} /> },
      { path: "/edit/:id", element: <p>{OPENED}</p> },
    ],
    { initialEntries: ["/"] },
  );
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <I18nextProvider i18n={createI18n(DEFAULT_LANGUAGE)}>
      <QueryClientProvider client={queryClient}>
        <Suspense fallback={null}>
          <RouterProvider router={router} />
        </Suspense>
      </QueryClientProvider>
    </I18nextProvider>,
  );
  return router;
}

describe("ObjectProvenancePanel (issue #209)", () => {
  it("lists the provenance events that name the object, each once", async () => {
    const user = userEvent.setup();
    const requests = stubFetch({
      [`GET /api/records/${ID}/backlinks`]: () => Response.json(SUMMARY),
    });
    renderPanel();
    const toggle = await screen.findByRole("button", { name: "Provenance" });
    // Nothing is asked for until the panel is opened.
    expect(requests).toHaveLength(0);
    await user.click(toggle);
    const panel = screen.getByTestId("object-provenance");
    const links = await within(panel).findAllByRole("link");
    expect(links.map((link) => [link.textContent, link.getAttribute("href")])).toEqual([
      ["Purchase of Spring", `/edit/${PURCHASE}`],
      ["Loan of Spring to AIC", `/edit/${LOAN}`],
    ]);
    expect(within(panel).getByText("change of ownership, change of custody")).toBeTruthy();
    expect(within(panel).queryByText("Engine One")).toBeNull();
    // Two of the three ownership changes are not listed in the first group.
    expect(within(panel).getByText("and 2 more records")).toBeTruthy();
  });

  it("creates a provenance event whose acquisition is of the object, and opens it", async () => {
    const user = userEvent.setup();
    const requests = stubFetch({
      "POST /api/records": () =>
        Response.json(
          { id: CREATED, uri: `https://data.test/id/${CREATED}`, draft_epoch: 1 },
          { status: 201 },
        ),
    });
    const router = renderPanel();
    await user.click(
      await screen.findByRole("button", { name: "New provenance event for this object" }),
    );
    await screen.findByText("opened");
    expect(router.state.location.pathname).toBe(`/edit/${CREATED}`);
    const [created] = requests;
    expect(created?.method).toBe("POST");
    const body = (await created?.json()) as { type: string; template: Record<string, unknown> };
    expect(body.type).toBe("Activity");
    expect(body.template.part).toEqual([
      {
        type: "Acquisition",
        transferred_title_of: [{ id: URI, type: "HumanMadeObject", _label: "Spring" }],
      },
    ]);
    expect(body.template.classified_as).toEqual([
      { id: "http://vocab.getty.edu/aat/300055863", type: "Type", _label: "Provenance Activity" },
    ]);
  });

  it("offers no new event without edit_draft", async () => {
    stubFetch({});
    renderPanel(false);
    await screen.findByRole("button", { name: "Provenance" });
    expect(
      screen.queryByRole("button", { name: "New provenance event for this object" }),
    ).toBeNull();
  });

  it("groups the backlinks by referring record", () => {
    expect(provenanceEntries(SUMMARY.predicates).entries.map((entry) => entry.terms)).toEqual([
      ["transferred_title_of", "transferred_custody_of"],
      ["transferred_custody_of"],
    ]);
  });
});
