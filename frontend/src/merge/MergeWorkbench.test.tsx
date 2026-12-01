import { QueryClient } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Suspense } from "react";
import { I18nextProvider } from "react-i18next";
import { createMemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { MergePlan } from "../api/hooks/merge.ts";
import { EDITOR, errorResponse, type Routes, stubFetch } from "../api/testing.ts";
import { App } from "../app/App.tsx";
import { routes } from "../app/routes.tsx";
import { createI18n, DEFAULT_LANGUAGE } from "../i18n/index.ts";

const SOURCE = "0192f0c1-7b1e-7c3a-9d2e-00000000000a";
const TARGET = "0192f0c1-7b1e-7c3a-9d2e-00000000000b";
const SOURCE_URI = `https://data.test/id/${SOURCE}`;
const TARGET_URI = `https://data.test/id/${TARGET}`;
const MERGE = `POST /api/records/${SOURCE}/merge-into/${TARGET}`;

function record(uri: string, label: string, extra: Record<string, unknown>) {
  return () =>
    Response.json(
      { "@context": "x", id: uri, type: "Person", _label: label, ...extra },
      { headers: { "X-Draft-Epoch": "1", "X-Label-Language": "en" } },
    );
}

function plan(overrides: Partial<MergePlan> = {}): MergePlan {
  return {
    source_id: SOURCE,
    source_uri: SOURCE_URI,
    source_version: 3,
    target_id: TARGET,
    target_uri: TARGET_URI,
    target_version: 5,
    type: "Person",
    field_plan: { identified_by: "both", born: "source", residence: "target" },
    merged: { id: TARGET_URI },
    diagnostics: [],
    referrers: 2,
    referrer_sample: [],
    self_references: [],
    value_set_warnings: [],
    blocking: [],
    ...overrides,
  };
}

function renderWorkbench(extra: Routes, user = EDITOR) {
  const requests = stubFetch({
    "GET /auth/me": () => Response.json(user),
    [`GET /api/records/${SOURCE}`]: record(SOURCE_URI, "Ada", {
      identified_by: [{ type: "Name", content: "Ada" }],
      born: { type: "Birth" },
    }),
    [`GET /api/records/${TARGET}`]: record(TARGET_URI, "Augusta", {
      identified_by: [{ type: "Name", content: "Augusta" }],
      residence: [{ id: "https://places.test/london", type: "Place" }],
    }),
    ...extra,
  });
  const router = createMemoryRouter(routes, { initialEntries: [`/merge/${SOURCE}/${TARGET}`] });
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <I18nextProvider i18n={createI18n(DEFAULT_LANGUAGE)}>
      <Suspense fallback={null}>
        <App router={router} queryClient={queryClient} />
      </Suspense>
    </I18nextProvider>,
  );
  return requests;
}

async function bodyOf(request: Request | undefined): Promise<unknown> {
  return request === undefined ? undefined : await request.clone().json();
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("MergeWorkbench", () => {
  it("shows both records and a choice per property, with the defaults", async () => {
    renderWorkbench({});
    expect(await screen.findByRole("heading", { level: 1, name: "Merge records" })).toBeTruthy();
    expect(
      within(await screen.findByRole("region", { name: "Source record" })).getByText("Ada"),
    ).toBeTruthy();
    expect(
      within(screen.getByRole("region", { name: "Target record" })).getByText("Augusta"),
    ).toBeTruthy();
    const names = screen.getByRole("group", { name: "Values of identified_by to keep" });
    expect(within(names).getByRole("radio", { name: "Both" })).toHaveProperty("checked", true);
    const born = screen.getByRole("group", { name: "Values of born to keep" });
    expect(within(born).getByRole("radio", { name: "Source" })).toHaveProperty("checked", true);
    expect(within(born).getByRole("radio", { name: "Target" })).toHaveProperty("disabled", true);
    expect(within(born).getByRole("radio", { name: "Both" })).toHaveProperty("disabled", true);
    expect(screen.getByRole("button", { name: "Merge" })).toHaveProperty("disabled", true);
  });

  it("previews with ?plan=1, blocks while the plan is blocked, and shows warnings", async () => {
    const user = userEvent.setup();
    const blocked = plan({
      blocking: [{ code: "LAE-MERGE-001", params: { record_id: TARGET, draft_epoch: 2 } }],
      value_set_warnings: ["materials"],
    });
    const requests = renderWorkbench({ [MERGE]: () => Response.json(blocked) });
    await user.click(await screen.findByRole("button", { name: "Preview merged record" }));
    const preview = await screen.findByTestId("merge-blocking");
    expect(preview.textContent).toContain("unpublished edits");
    expect(screen.getByTestId("merge-warnings").textContent).toContain("materials");
    expect(screen.getByTestId("merge-drafts-note").textContent).toContain(
      "revert to an earlier revision",
    );
    expect(screen.getByRole("button", { name: "Merge" })).toHaveProperty("disabled", true);
    const sent = requests.find((request) => request.method === "POST");
    expect(new URL(sent?.url ?? "").searchParams.get("plan")).toBe("true");
    expect(await bodyOf(sent)).toEqual({
      field_plan: { identified_by: "both", born: "source", residence: "target" },
      source_version: null,
      target_version: null,
    });
  });

  it("confirms, then merges with the previewed versions", async () => {
    const user = userEvent.setup();
    const result = {
      merge_batch_id: "0192f0c1-7b1e-7c3a-9d2e-0000000000ff",
      source_version: 4,
      target_version: 6,
      referrers: [],
      kept_drafts: [],
      discarded_drafts: [],
    };
    const requests = renderWorkbench({
      [MERGE]: (request) =>
        new URL(request.url).searchParams.get("plan") === "true"
          ? Response.json(plan())
          : Response.json(result),
    });
    await user.click(await screen.findByRole("button", { name: "Preview merged record" }));
    await screen.findByText("Nothing prevents this merge.");
    await user.click(screen.getByRole("button", { name: "Merge" }));
    const dialog = screen.getByRole("dialog", { name: "Merge these records?" });
    expect(within(dialog).getByRole("button", { name: "Cancel" })).toBe(document.activeElement);
    await user.click(within(dialog).getByRole("button", { name: "Merge" }));
    await screen.findByTestId("merge-done");
    const executed = requests.filter((request) => request.method === "POST")[1];
    expect(new URL(executed?.url ?? "").searchParams.get("plan")).toBeNull();
    expect(await bodyOf(executed)).toEqual({
      field_plan: { identified_by: "both", born: "source", residence: "target" },
      source_version: 3,
      target_version: 5,
    });
  });

  it("asks for a new preview when the choices change, and explains a refusal", async () => {
    const user = userEvent.setup();
    let answer: () => Response = () => Response.json(plan());
    renderWorkbench({
      [MERGE]: (request) =>
        new URL(request.url).searchParams.get("plan") === "true" ? Response.json(plan()) : answer(),
    });
    await user.click(await screen.findByRole("button", { name: "Preview merged record" }));
    await screen.findByText("Nothing prevents this merge.");
    const names = screen.getByRole("group", { name: "Values of identified_by to keep" });
    await user.click(within(names).getByRole("radio", { name: "Target" }));
    expect(screen.getByText(/The choices changed since the preview/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Merge" })).toHaveProperty("disabled", true);
    await user.click(within(names).getByRole("radio", { name: "Both" }));
    answer = () =>
      errorResponse(409, "LAE-MERGE-006", "/api", {
        id: TARGET,
        expected_version: 5,
        version: 6,
        status: "active",
      });
    await user.click(screen.getByRole("button", { name: "Merge" }));
    const dialog = screen.getByRole("dialog", { name: "Merge these records?" });
    await user.click(within(dialog).getByRole("button", { name: "Merge" }));
    await waitFor(() =>
      expect(within(dialog).getByText(/changed since the merge was previewed/)).toBeTruthy(),
    );
  });
});
