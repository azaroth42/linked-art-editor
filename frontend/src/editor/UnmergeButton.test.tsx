import { cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { MergeBatchSummary } from "../api/hooks/merge.ts";
import { errorResponse, stubFetch } from "../api/testing.ts";
import { draft, renderWidget } from "../widgets/testing.tsx";
import { UnmergeButton, undoableBatch } from "./UnmergeButton.tsx";

const ID = "0192f0c1-7b1e-7c3a-9d2e-5a1b2c3d4e5f";
const BATCH = "0192f0c1-7b1e-7c3a-9d2e-0000000000ff";
const BATCHES = "GET /api/merge-batches";
const UNMERGE = `POST /api/merge-batches/${BATCH}/unmerge`;

function batch(overrides: Partial<MergeBatchSummary> = {}): MergeBatchSummary {
  return {
    id: BATCH,
    source_record_id: "0192f0c1-7b1e-7c3a-9d2e-00000000000a",
    source_uri: "https://data.test/id/a",
    target_record_id: ID,
    target_uri: `https://data.test/id/${ID}`,
    executed_by: ID,
    executed_at: "2026-11-30T10:00:00Z",
    reverted_at: null,
    reverted_by: null,
    referrers: 2,
    ...overrides,
  };
}

const RESULT = {
  merge_batch_id: BATCH,
  reverted_at: null,
  source_version: 3,
  target_version: 4,
  restored: ["0192f0c1-7b1e-7c3a-9d2e-0000000000c1"],
  left: [{ id: "0192f0c1-7b1e-7c3a-9d2e-0000000000c2", reason: "changed" }],
  resolved: [],
  dangling: [],
  discarded_drafts: [],
  target_edits_discarded: false,
};

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function renderButton() {
  const props = { onStart: vi.fn(), onUnmerged: vi.fn(), onFailed: vi.fn() };
  renderWidget(<UnmergeButton recordId={ID} disabled={false} {...props} />, draft());
  return props;
}

async function bodyOf(request: Request | undefined): Promise<unknown> {
  return request === undefined ? undefined : await request.clone().json();
}

describe("undoableBatch", () => {
  it("is the newest merge into the record that was not undone", () => {
    const undone = batch({ id: "x", reverted_at: "2026-11-30T11:00:00Z", reverted_by: ID });
    const away = batch({ id: "y", target_record_id: "other" });
    expect(undoableBatch([undone, away, batch()], ID)?.id).toBe(BATCH);
    expect(undoableBatch([undone, away], ID)).toBeNull();
    expect(undoableBatch(undefined, ID)).toBeNull();
  });
});

describe("UnmergeButton", () => {
  it("is not shown without a merge into the record", async () => {
    const requests = stubFetch({ [BATCHES]: () => Response.json([]) });
    renderButton();
    await waitFor(() => expect(requests).toHaveLength(1));
    expect(screen.queryByRole("button", { name: "Undo merge" })).toBeNull();
  });

  it("previews, then undoes the merge when confirmed", async () => {
    const user = userEvent.setup();
    const requests = stubFetch({
      [BATCHES]: () => Response.json([batch()]),
      [UNMERGE]: (request) =>
        Response.json(
          new URL(request.url).searchParams.get("plan") === "true"
            ? RESULT
            : { ...RESULT, reverted_at: "2026-11-30T12:00:00Z" },
        ),
    });
    const { onStart, onUnmerged } = renderButton();
    await user.click(await screen.findByRole("button", { name: "Undo merge" }));
    const dialog = screen.getByRole("dialog", { name: "Undo the merge into this record?" });
    expect((await within(dialog).findByTestId("unmerge-preview")).textContent).toContain(
      "1 referring record is restored",
    );
    expect(within(dialog).queryByRole("checkbox")).toBeNull();
    await user.click(within(dialog).getByRole("button", { name: "Undo merge" }));
    await waitFor(() => expect(onUnmerged).toHaveBeenCalledOnce());
    expect(onStart).toHaveBeenCalledOnce();
    const posts = requests.filter((request) => request.method === "POST");
    expect(new URL(posts[0]?.url ?? "").searchParams.get("plan")).toBe("true");
    expect(new URL(posts[1]?.url ?? "").searchParams.get("plan")).toBeNull();
    expect(await bodyOf(posts[1])).toEqual({ discard_target_edits: false });
  });

  it("offers to undo the target's edits only after the server says it was edited", async () => {
    const user = userEvent.setup();
    const requests = stubFetch({
      [BATCHES]: () => Response.json([batch()]),
      [UNMERGE]: async (request) => {
        const body = (await request.clone().json()) as { discard_target_edits: boolean };
        return body.discard_target_edits
          ? Response.json(RESULT)
          : errorResponse(409, "LAE-MERGE-014", "/api", { since_version: 2, version: 3 });
      },
    });
    const { onUnmerged } = renderButton();
    await user.click(await screen.findByRole("button", { name: "Undo merge" }));
    const dialog = screen.getByRole("dialog", { name: "Undo the merge into this record?" });
    expect(await within(dialog).findByText(/edited after the merge/)).toBeTruthy();
    const confirm = within(dialog).getByRole("button", { name: "Undo merge" });
    expect(confirm).toHaveProperty("disabled", true);
    await user.click(within(dialog).getByRole("checkbox", { name: /Also undo the changes/ }));
    await waitFor(() => expect(confirm).toHaveProperty("disabled", false));
    await user.click(confirm);
    await waitFor(() => expect(onUnmerged).toHaveBeenCalledOnce());
    const last = requests.filter((request) => request.method === "POST").at(-1);
    expect(await bodyOf(last)).toEqual({ discard_target_edits: true });
  });
});
