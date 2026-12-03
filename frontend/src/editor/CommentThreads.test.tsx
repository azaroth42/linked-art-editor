import { cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { CommentThread } from "../api/hooks/collab.ts";
import { EDITOR, errorResponse, stubFetch } from "../api/testing.ts";
import { CommentAnchorContext } from "../widgets/commentAnchor.tsx";
import { DimensionWidget } from "../widgets/DimensionWidget.tsx";
import { draft, RECORD_URI, renderWidget, slot } from "../widgets/testing.tsx";
import { CommentThreads, type PendingAnchor } from "./CommentThreads.tsx";

const RECORD = "0192f0c1-7b1e-7c3a-9d2e-5a1b2c3d4e5f";
const URI = RECORD_URI;
const DIMENSION = `${URI}/node/0192f0c1-7b1e-7c3a-9d2e-5a1b2c3d4e70`;
const THREAD = "0192f0c1-7b1e-7c3a-9d2e-5a1b2c3d4e60";
const BOB = "0192f0c1-7b1e-7c3a-9d2e-5a1b2c3d4e62";
const THREADS = `/api/records/${RECORD}/threads`;

function thread(extra: Partial<CommentThread> = {}): CommentThread {
  return {
    id: THREAD,
    record_id: RECORD,
    anchor_iri: DIMENSION,
    status: "open",
    created_by: EDITOR.id,
    created_at: "2026-12-01T10:00:00Z",
    resolved_by: null,
    resolved_at: null,
    comments: [
      {
        id: "0192f0c1-7b1e-7c3a-9d2e-5a1b2c3d4e63",
        thread_id: THREAD,
        author_id: EDITOR.id,
        body: "Is this in centimetres?",
        mentions: [BOB],
        created_at: "2026-12-01T10:00:00Z",
      },
    ],
    ...extra,
  };
}

/** The panel with a Dimension entry whose "Comment on …" starts a thread, as in the editor. */
function Harness() {
  const [pending, setPending] = useState<PendingAnchor | null>(null);
  return (
    <MemoryRouter>
      <CommentAnchorContext.Provider
        value={{ start: (anchorIri, name) => setPending({ anchorIri, name }) }}
      >
        <DimensionWidget slot={DIMENSIONS} base={null} />
      </CommentAnchorContext.Provider>
      <CommentThreads
        recordId={RECORD}
        recordUri={URI}
        pending={pending}
        onPendingChange={setPending}
        canComment
      />
    </MemoryRouter>
  );
}

const DIMENSIONS = slot({ id: "dimensions", path: "dimension", widget: "dimension" });

function renderPanel() {
  return renderWidget(<Harness />, draft({ dimension: [{ type: "Dimension", value: 12 }] }));
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("CommentThreads", () => {
  it("starts a thread on a Dimension with a mention", async () => {
    const user = userEvent.setup();
    let created = false;
    const requests = stubFetch({
      [`GET ${THREADS}`]: () => Response.json(created ? [thread()] : []),
      [`POST ${THREADS}`]: () => {
        created = true;
        return Response.json(thread(), { status: 201 });
      },
      "GET /api/mentions/users": () => Response.json([{ id: BOB, display_name: "Bob" }]),
      "GET /api/users/names": () => Response.json({ [EDITOR.id]: "Ada", [BOB]: "Bob" }),
    });
    renderPanel();
    expect(await screen.findByText("No comments yet.")).toBeTruthy();
    const anchor = document.querySelector("[data-anchor-iri]")?.getAttribute("data-anchor-iri");
    expect(anchor?.startsWith(`${URI}/node/`)).toBe(true);

    await user.click(screen.getByRole("button", { name: "Comment on Dimensions 1" }));
    const form = screen.getByTestId("new-thread");
    const text = within(form).getByLabelText("New comment on Dimensions 1");
    expect(document.activeElement).toBe(text);
    await user.type(text, "Is this in centimetres?");
    await user.type(within(form).getByLabelText("Mention someone (search by name)"), "Bo");
    await user.click(await within(form).findByRole("button", { name: "Mention Bob" }));
    expect(within(form).getByTestId("mentioned").textContent).toContain("@Bob");
    await user.click(within(form).getByRole("button", { name: "Post comment" }));

    await waitFor(() => expect(screen.queryByTestId("new-thread")).toBeNull());
    const posted = requests.find((r) => r.method === "POST");
    expect(await posted?.json()).toEqual({
      anchor_iri: anchor,
      body: "Is this in centimetres?",
      mentions: [BOB],
    });
    const article = await screen.findByRole("article");
    expect(within(article).getByText("Is this in centimetres?")).toBeTruthy();
    expect(article.getAttribute("data-thread-anchor")).toBe(DIMENSION);
  });

  it("resolves a thread, after which it takes no reply", async () => {
    const user = userEvent.setup();
    let resolved = false;
    const requests = stubFetch({
      [`GET ${THREADS}`]: () =>
        Response.json([
          resolved
            ? thread({
                status: "resolved",
                resolved_by: EDITOR.id,
                resolved_at: "2026-12-01T11:00:00Z",
              })
            : thread(),
        ]),
      [`POST /api/threads/${THREAD}/resolve`]: () => {
        resolved = true;
        return Response.json(thread({ status: "resolved" }));
      },
      "GET /api/users/names": () => Response.json({ [EDITOR.id]: "Ada", [BOB]: "Bob" }),
    });
    renderPanel();
    const article = await screen.findByRole("article");
    expect(within(article).getByLabelText("Reply")).toBeTruthy();
    await user.click(within(article).getByRole("button", { name: "Resolve" }));
    expect(await within(article).findByText("Resolved by Ada.")).toBeTruthy();
    expect(within(article).queryByLabelText("Reply")).toBeNull();
    expect(requests.some((r) => r.url.endsWith(`/api/threads/${THREAD}/resolve`))).toBe(true);
  });

  it("explains a refused reply", async () => {
    const user = userEvent.setup();
    stubFetch({
      [`GET ${THREADS}`]: () => Response.json([thread()]),
      [`POST /api/threads/${THREAD}/comments`]: () =>
        errorResponse(409, "LAE-COLLAB-006", `/api/threads/${THREAD}/comments`, { id: THREAD }),
    });
    renderPanel();
    const article = await screen.findByRole("article");
    await user.type(within(article).getByLabelText("Reply"), "Late");
    await user.click(within(article).getByRole("button", { name: "Post reply" }));
    expect(await within(article).findByRole("alert")).toBeTruthy();
  });
});
