import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Suspense, useState } from "react";
import { I18nextProvider } from "react-i18next";
import { createMemoryRouter, RouterProvider } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { BacklinkSummary } from "../api/hooks/curation.ts";
import { errorResponse, stubFetch } from "../api/testing.ts";
import { createI18n, DEFAULT_LANGUAGE } from "../i18n/index.ts";
import { BacklinksPanel } from "./BacklinksPanel.tsx";

const ID = "0192f0c1-7b1e-7c3a-9d2e-5a1b2c3d4e5f";
const BACKLINKS = `GET /api/records/${ID}/backlinks`;
const MAKER = "0192f0c1-7b1e-7c3a-9d2e-00000000000a";
const MEMBER = "0192f0c1-7b1e-7c3a-9d2e-00000000000b";

const SUMMARY: BacklinkSummary = {
  total: 3,
  predicates: [
    {
      predicate: "http://www.cidoc-crm.org/cidoc-crm/P14_carried_out_by",
      term: "carried_out_by",
      count: 2,
      items: [
        {
          uri: `https://data.test/id/${MAKER}`,
          id: MAKER,
          type: "HumanMadeObject",
          label: "Engine One",
          path: "/produced_by/carried_out_by/0",
        },
      ],
    },
    {
      predicate: "http://www.cidoc-crm.org/cidoc-crm/P107i_is_current_or_former_member_of",
      term: "member_of",
      count: 1,
      items: [
        {
          uri: `https://data.test/id/${MEMBER}`,
          id: MEMBER,
          type: "Person",
          label: "Jean",
          path: "/member_of/0",
        },
      ],
    },
  ],
};

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function Harness({ reloadKey = 0 }: { reloadKey?: number }) {
  const [expanded, setExpanded] = useState(false);
  return (
    <BacklinksPanel
      recordId={ID}
      expanded={expanded}
      onToggle={setExpanded}
      reloadKey={reloadKey}
    />
  );
}

function renderPanel() {
  const router = createMemoryRouter([{ path: "/", element: <Harness /> }], {
    initialEntries: ["/"],
  });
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
}

describe("BacklinksPanel", () => {
  it("asks nothing until opened, then shows groups, counts and items", async () => {
    const user = userEvent.setup();
    const requests = stubFetch({ [BACKLINKS]: () => Response.json(SUMMARY) });
    renderPanel();
    const toggle = await screen.findByRole("button", { name: /What refers to this record/ });
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(requests).toEqual([]);

    await user.click(toggle);
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    await screen.findByRole("heading", { name: "carried_out_by (2 records)" });
    expect(toggle.textContent).toContain("(3 records)");
    expect(screen.getByRole("heading", { name: "member_of (1 record)" })).toBeTruthy();
    expect(screen.getByText("and 1 more record")).toBeTruthy();
    const engine = screen.getByRole("link", { name: "Engine One" });
    expect(engine.getAttribute("href")).toBe(`/edit/${MAKER}`);
    expect(requests).toHaveLength(1);
  });

  it("Unlink opens the referring record at the referring field in a new tab", async () => {
    const user = userEvent.setup();
    stubFetch({ [BACKLINKS]: () => Response.json(SUMMARY) });
    renderPanel();
    await user.click(await screen.findByRole("button", { name: /What refers to this record/ }));
    const unlink = await screen.findByRole("link", { name: "Unlink in Engine One" });
    expect(unlink.getAttribute("href")).toBe(
      `/edit/${MAKER}?focus=%2Fproduced_by%2Fcarried_out_by%2F0`,
    );
    expect(unlink.getAttribute("target")).toBe("_blank");
    expect(unlink.getAttribute("rel")).toContain("noopener");
    const member = screen.getByRole("link", { name: "Unlink in Jean" });
    expect(member.getAttribute("href")).toBe(`/edit/${MEMBER}?focus=%2Fmember_of%2F0`);
  });

  it("says so when nothing refers to the record, and explains a failure", async () => {
    const user = userEvent.setup();
    let answer: () => Response = () => Response.json({ total: 0, predicates: [] });
    stubFetch({ [BACKLINKS]: () => answer() });
    renderPanel();
    const toggle = await screen.findByRole("button", { name: /What refers to this record/ });
    await user.click(toggle);
    expect(await screen.findByText("No published record refers to this one.")).toBeTruthy();

    answer = () =>
      errorResponse(503, "LAE-REC-008", `/api/records/${ID}/backlinks`, {
        reason: "qlever_unavailable",
      });
    await user.click(toggle);
    await user.click(toggle);
    const panel = screen.getByTestId("backlinks");
    await waitFor(() =>
      expect(within(panel).getByText(/It cannot be checked right now/)).toBeTruthy(),
    );
    expect(within(panel).getByRole("button", { name: "Reload" })).toBeTruthy();
  });
});
