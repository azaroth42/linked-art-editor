/**
 * Batch publish of one row (issue #243): validate first, then the diff, then publish with that
 * check's `draft_states`; every outcome, and no automatic retry after `LAE-PUB-004`.
 */
import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "../api/client.ts";
import type {
  Change,
  Diagnostic,
  DraftState,
  DraftValidation,
  SemanticDiff,
} from "../api/hooks/publishing.ts";
import { errorResponse, type Routes, stubFetch } from "../api/testing.ts";
import { isNoDraft, publishRow } from "./batchPublish.ts";

const ID = "0192f0c1-7b1e-7c3a-9d2e-5a1b2c3d4e5f";
const STUB = "0192f0c1-7b1e-7c3a-9d2e-00000000e5b1";
const VALIDATE = `POST /api/records/${ID}/draft/validate`;
const DIFF = `POST /api/records/${ID}/draft/diff`;
const PUBLISH = `POST /api/records/${ID}/publish`;
const OPTIONS = { summary: "Batch", acceptWarnings: false };

const STATES: DraftState[] = [
  { record_id: ID, draft_epoch: 3, last_update_id: 41 },
  { record_id: STUB, draft_epoch: 0, last_update_id: 2 },
];

const CHANGE: Change = {
  kind: "update_literal",
  path: "identified_by[Name].content",
  parent: [],
  property: "content",
  op: "change",
  key: null,
  before: null,
  old: "Untitled",
  new: "A Fine Vase",
  text_edit: null,
};

function diagnostic(code: string, severity: Diagnostic["severity"], path = "/"): Diagnostic {
  return { code, path, severity, params: {}, message_en: code };
}

function validation(
  items: Diagnostic[] = [],
  stubs: Diagnostic[] = [],
  states: DraftState[] = STATES,
): DraftValidation {
  return {
    items,
    stubs: { [STUB]: { items: stubs, ok: stubs.length === 0 } },
    draft_states: states,
    ok: items.length === 0 && stubs.length === 0,
  };
}

function diff(changes: Change[] = [CHANGE], draftEpoch = 3): SemanticDiff {
  return { record_id: ID, from_version: 1, to_version: null, draft_epoch: draftEpoch, changes };
}

const ok = (body: unknown) => () => Response.json(body);
const published = ok({ version: 2, published: [ID], draft_epoch: 4 });

/** The `"<METHOD> <path>"` of every request made. */
function calls(requests: Request[]): string[] {
  return requests.map((request) => `${request.method} ${new URL(request.url).pathname}`);
}

function run(routes: Routes, options = OPTIONS) {
  const requests = stubFetch(routes);
  return { requests, outcome: publishRow(ID, options) };
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("publishRow", () => {
  it("diffs only after the check has answered, and publishes with that check's draft_states", async () => {
    let answer: (response: Response) => void = () => undefined;
    const requests = stubFetch({
      [VALIDATE]: () =>
        new Promise<Response>((resolve) => {
          answer = resolve;
        }),
      [DIFF]: ok(diff()),
      [PUBLISH]: published,
    });
    const outcome = publishRow(ID, OPTIONS);
    await vi.waitFor(() => {
      expect(calls(requests)).toEqual([VALIDATE]);
    });
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(calls(requests)).toEqual([VALIDATE]); // no diff while the check is in flight
    answer(Response.json(validation()));

    expect(await outcome).toEqual({ kind: "published", version: 2 });
    expect(calls(requests)).toEqual([VALIDATE, DIFF, PUBLISH]);
    expect(await requests[2]?.json()).toEqual({
      summary: "Batch",
      accepted_warnings: [],
      draft_states: STATES,
    });
  });

  it.each(["LAE-VALID-002", "LAE-CRDT-003"])(
    "reports a row without a draft (%s at validate) as having nothing to publish",
    async (code) => {
      const { requests, outcome } = run({
        [VALIDATE]: () => errorResponse(404, code, `/api/records/${ID}/draft/validate`),
        [DIFF]: () => errorResponse(404, "LAE-CRDT-003", `/api/records/${ID}/draft/diff`),
      });
      expect(await outcome).toEqual({ kind: "unchanged" });
      expect(calls(requests)).toEqual([VALIDATE]);
    },
  );

  it("reports a draft without changes as having nothing to publish", async () => {
    const { requests, outcome } = run({
      [VALIDATE]: ok(validation()),
      [DIFF]: ok(diff([])),
    });
    expect(await outcome).toEqual({ kind: "unchanged" });
    expect(calls(requests)).toEqual([VALIDATE, DIFF]);
  });

  it("reports a draft gone between the check and the diff as changed (LAE-CRDT-003)", async () => {
    const { requests, outcome } = run({
      [VALIDATE]: ok(validation()),
      [DIFF]: () => errorResponse(404, "LAE-CRDT-003", `/api/records/${ID}/draft/diff`),
    });
    expect(await outcome).toEqual({ kind: "changed" });
    expect(calls(requests)).toEqual([VALIDATE, DIFF]);
  });

  it("reports a draft of another epoch at the diff as changed, without publishing", async () => {
    const { requests, outcome } = run({
      [VALIDATE]: ok(validation()),
      [DIFF]: ok(diff([CHANGE], 4)),
    });
    expect(await outcome).toEqual({ kind: "changed" });
    expect(calls(requests)).toEqual([VALIDATE, DIFF]);
  });

  it("does not publish a draft with violations, in the record or a new record", async () => {
    const { requests, outcome } = run({
      [VALIDATE]: ok(
        validation(
          [diagnostic("LAE-RULE-003", "violation"), diagnostic("LAE-SHACL-002", "warning")],
          [diagnostic("LAE-RULE-004", "violation")],
        ),
      ),
      [DIFF]: ok(diff()),
    });
    expect(await outcome).toEqual({
      kind: "violations",
      codes: ["LAE-RULE-003", "LAE-RULE-004"],
    });
    expect(calls(requests)).toEqual([VALIDATE, DIFF]);
  });

  it("does not publish a draft with warnings unless the batch accepts them", async () => {
    const { requests, outcome } = run({
      [VALIDATE]: ok(validation([diagnostic("LAE-SHACL-002", "warning")])),
      [DIFF]: ok(diff()),
    });
    expect(await outcome).toEqual({ kind: "warnings", codes: ["LAE-SHACL-002"] });
    expect(calls(requests)).toEqual([VALIDATE, DIFF]);
  });

  it("accepts every warning of the check, a new record's with its record_id", async () => {
    const { requests, outcome } = run(
      {
        [VALIDATE]: ok(
          validation(
            [diagnostic("LAE-SHACL-002", "warning", "/identified_by")],
            [diagnostic("LAE-RDF-006", "warning", "/classified_as/0/id")],
          ),
        ),
        [DIFF]: ok(diff()),
        [PUBLISH]: published,
      },
      { summary: "", acceptWarnings: true },
    );
    expect(await outcome).toEqual({ kind: "published", version: 2 });
    expect(await requests[2]?.json()).toEqual({
      summary: "",
      accepted_warnings: [
        { code: "LAE-SHACL-002", path: "/identified_by" },
        { code: "LAE-RDF-006", path: "/classified_as/0/id", record_id: STUB },
      ],
      draft_states: STATES,
    });
  });

  it("reports LAE-PUB-004 as changed and does not check or publish again", async () => {
    const { requests, outcome } = run({
      [VALIDATE]: ok(validation()),
      [DIFF]: ok(diff()),
      [PUBLISH]: () => errorResponse(409, "LAE-PUB-004", `/api/records/${ID}/publish`, { id: ID }),
    });
    expect(await outcome).toEqual({ kind: "changed" });
    expect(calls(requests)).toEqual([VALIDATE, DIFF, PUBLISH]);
  });

  it("reports LAE-PUB-001 naming the record as changed, naming a new record as failed", async () => {
    const self = run({
      [VALIDATE]: ok(validation()),
      [DIFF]: ok(diff()),
      [PUBLISH]: () => errorResponse(409, "LAE-PUB-001", `/api/records/${ID}/publish`, { id: ID }),
    });
    expect(await self.outcome).toEqual({ kind: "changed" });

    const stub = run({
      [VALIDATE]: ok(validation()),
      [DIFF]: ok(diff()),
      [PUBLISH]: () =>
        errorResponse(409, "LAE-PUB-001", `/api/records/${ID}/publish`, { id: STUB }),
    });
    const outcome = await stub.outcome;
    expect(outcome.kind).toBe("failed");
    expect(outcome.kind === "failed" && (outcome.error as ApiError).code).toBe("LAE-PUB-001");
  });

  it("reports a 428 LAE-PUB-008 as a failure with its code", async () => {
    const { requests, outcome } = run({
      [VALIDATE]: ok(validation()),
      [DIFF]: ok(diff()),
      [PUBLISH]: () => errorResponse(428, "LAE-PUB-008", `/api/records/${ID}/publish`),
    });
    const result = await outcome;
    expect(result.kind).toBe("failed");
    expect(result.kind === "failed" && result.error).toBeInstanceOf(ApiError);
    expect(result.kind === "failed" && (result.error as ApiError).code).toBe("LAE-PUB-008");
    expect(calls(requests)).toEqual([VALIDATE, DIFF, PUBLISH]);
  });

  it("reports any other refusal of the check or the diff as a failure", async () => {
    const check = run({
      [VALIDATE]: () =>
        errorResponse(409, "LAE-PUB-005", `/api/records/${ID}/draft/validate`, { id: ID }),
    });
    const refused = await check.outcome;
    expect(refused.kind === "failed" && (refused.error as ApiError).code).toBe("LAE-PUB-005");
    expect(calls(check.requests)).toEqual([VALIDATE]);

    const stale = run({
      [VALIDATE]: ok(validation()),
      [DIFF]: () => errorResponse(409, "LAE-PUB-006", `/api/records/${ID}/draft/diff`),
    });
    const failed = await stale.outcome;
    expect(failed.kind === "failed" && (failed.error as ApiError).code).toBe("LAE-PUB-006");
    expect(calls(stale.requests)).toEqual([VALIDATE, DIFF]);
  });
});

describe("isNoDraft", () => {
  it("knows validate's and the diff's code for a record without a draft", () => {
    expect(isNoDraft(new ApiError(404, { code: "LAE-VALID-002", path: "/", params: {} }))).toBe(
      true,
    );
    expect(isNoDraft(new ApiError(404, { code: "LAE-CRDT-003", path: "/", params: {} }))).toBe(
      true,
    );
    expect(isNoDraft(new ApiError(404, { code: "LAE-REC-001", path: "/", params: {} }))).toBe(
      false,
    );
    expect(isNoDraft(new Error("LAE-VALID-002"))).toBe(false);
  });
});
