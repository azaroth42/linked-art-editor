import { cleanup, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { errorResponse, stubFetch } from "../api/testing.ts";
import { draft, renderWidget } from "../widgets/testing.tsx";
import { CreateSimilarButton } from "./CreateSimilarButton.tsx";

const ID = "0192f0c1-7b1e-7c3a-9d2e-5a1b2c3d4e5f";
const CLONE_ID = "0192f0c1-7b1e-7c3a-9d2e-5a1b2c3d4e60";
const CLONE = `POST /api/records/${ID}/clone`;

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function renderButton() {
  const router = createMemoryRouter(
    [
      { path: "/edit/:id", element: <CreateSimilarButton recordId={ID} /> },
      { path: "*", element: null },
    ],
    { initialEntries: [`/edit/${ID}`] },
  );
  renderWidget(<RouterProvider router={router} />, draft());
  return router;
}

describe("CreateSimilarButton", () => {
  it("clones the record and opens the clone", async () => {
    const user = userEvent.setup();
    const created = { id: CLONE_ID, uri: `https://data.test/id/${CLONE_ID}`, draft_epoch: 0 };
    const requests = stubFetch({ [CLONE]: () => Response.json(created, { status: 201 }) });
    const router = renderButton();
    const button = await screen.findByRole("button", { name: "Create similar" });
    expect(button.getAttribute("aria-describedby")).toBeTruthy();
    await user.click(button);
    await waitFor(() => expect(router.state.location.pathname).toBe(`/edit/${CLONE_ID}`));
    expect(requests.map((r) => `${r.method} ${new URL(r.url).pathname}`)).toEqual([CLONE]);
  });

  it("explains a refusal and stays", async () => {
    const user = userEvent.setup();
    stubFetch({
      [CLONE]: () =>
        errorResponse(409, "LAE-REC-010", `/api/records/${ID}/clone`, {
          merged_into: "https://data.test/id/other",
        }),
    });
    const router = renderButton();
    await user.click(await screen.findByRole("button", { name: "Create similar" }));
    expect((await screen.findByRole("alert")).textContent).toBe(
      "This record has been merged into https://data.test/id/other. Create a similar record from that one instead.",
    );
    expect(router.state.location.pathname).toBe(`/edit/${ID}`);
  });
});
