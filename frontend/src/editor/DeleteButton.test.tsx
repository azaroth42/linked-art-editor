import { cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { errorResponse, stubFetch } from "../api/testing.ts";
import { draft, renderWidget } from "../widgets/testing.tsx";
import { DeleteButton } from "./DeleteButton.tsx";

const ID = "0192f0c1-7b1e-7c3a-9d2e-5a1b2c3d4e5f";
const DELETE = `DELETE /api/records/${ID}`;

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function renderButton() {
  const props = {
    onStart: vi.fn(),
    onDeleted: vi.fn(),
    onReferenced: vi.fn(),
    onSuperseded: vi.fn(),
    onFailed: vi.fn(),
  };
  renderWidget(<DeleteButton recordId={ID} draftEpoch={4} disabled={false} {...props} />, draft());
  return props;
}

async function confirmDelete(user: ReturnType<typeof userEvent.setup>): Promise<void> {
  await user.click(await screen.findByRole("button", { name: "Delete record" }));
  const dialog = screen.getByRole("dialog", { name: "Delete this record?" });
  expect(within(dialog).getByRole("button", { name: "Keep the record" })).toBe(
    document.activeElement,
  );
  await user.click(within(dialog).getByRole("button", { name: "Delete" }));
}

describe("DeleteButton", () => {
  it("deletes when confirmed, naming the draft on screen", async () => {
    const user = userEvent.setup();
    const result = { id: ID, tombstone: true, version: 3 };
    const requests = stubFetch({ [DELETE]: () => Response.json(result) });
    const { onStart, onDeleted } = renderButton();
    await confirmDelete(user);
    await waitFor(() => expect(onDeleted).toHaveBeenCalledWith(result));
    expect(new URL(requests[0]?.url ?? "").searchParams.get("draft_epoch")).toBe("4");
    expect(onStart).toHaveBeenCalledOnce();
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("hands a refusal because of referrers to the page, with its message", async () => {
    const user = userEvent.setup();
    stubFetch({
      [DELETE]: () =>
        errorResponse(409, "LAE-REC-007", `/api/records/${ID}`, {
          total: 2,
          records: ["https://data.test/id/a", "https://data.test/id/b"],
          vocabularies: [],
        }),
    });
    const { onReferenced, onFailed, onDeleted } = renderButton();
    await confirmDelete(user);
    await waitFor(() => expect(onReferenced).toHaveBeenCalledOnce());
    expect(String(onReferenced.mock.calls[0]?.[0])).toContain("other records (2)");
    expect(onFailed).toHaveBeenCalledOnce();
    expect(onDeleted).not.toHaveBeenCalled();
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("reports a replaced draft, and explains any other refusal in the dialog", async () => {
    const user = userEvent.setup();
    let answer = () => errorResponse(409, "LAE-CRDT-007", `/api/records/${ID}`, {});
    stubFetch({ [DELETE]: () => answer() });
    const { onSuperseded } = renderButton();
    await confirmDelete(user);
    await waitFor(() => expect(onSuperseded).toHaveBeenCalledOnce());

    answer = () =>
      errorResponse(503, "LAE-REC-008", `/api/records/${ID}`, { reason: "sync_backlog" });
    await confirmDelete(user);
    const dialog = await screen.findByRole("dialog", { name: "Delete this record?" });
    expect(await within(dialog).findByText(/It cannot be checked right now/)).toBeTruthy();
  });
});
