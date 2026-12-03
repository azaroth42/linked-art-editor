/** `fetchUserNames`: user ids to display names, in requests the endpoint accepts (issue #216). */
import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "../client.ts";
import { errorResponse, stubFetch } from "../testing.ts";
import { fetchUserNames, MAX_USER_IDS } from "./users.ts";

/** A distinct, well-formed user id for `n`. */
function userId(n: number): string {
  return `0190a3b2-0000-7000-8000-${n.toString(16).padStart(12, "0")}`;
}

/** Answers every lookup by naming each id after its last digits; returns the requests made. */
function nameEveryone(): Request[] {
  return stubFetch({
    "GET /api/users/names": (request) => {
      const ids = new URL(request.url).searchParams.getAll("ids");
      return ids.length > MAX_USER_IDS
        ? errorResponse(422, "LAE-USER-001", "/api/users/names", { max: MAX_USER_IDS })
        : Response.json(Object.fromEntries(ids.map((id) => [id, `User ${id.slice(-4)}`])));
    },
  });
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("fetchUserNames", () => {
  it("asks once for a short list, with the ids repeated", async () => {
    const requests = nameEveryone();
    const names = await fetchUserNames([userId(1), userId(2)]);
    expect(names).toEqual({ [userId(1)]: "User 0001", [userId(2)]: "User 0002" });
    expect(requests.map((r) => new URL(r.url).searchParams.getAll("ids"))).toEqual([
      [userId(1), userId(2)],
    ]);
  });

  it("splits a list longer than the endpoint's bound", async () => {
    const requests = nameEveryone();
    const ids = Array.from({ length: MAX_USER_IDS * 2 + 1 }, (_, n) => userId(n));
    const names = await fetchUserNames(ids);
    expect(Object.keys(names)).toHaveLength(ids.length);
    expect(requests.map((r) => new URL(r.url).searchParams.getAll("ids").length)).toEqual([
      MAX_USER_IDS,
      MAX_USER_IDS,
      1,
    ]);
  });

  it("fails as an ApiError when the lookup is refused", async () => {
    stubFetch({
      "GET /api/users/names": () => errorResponse(401, "LAE-AUTH-002", "/api/users/names"),
    });
    await expect(fetchUserNames([userId(1)])).rejects.toBeInstanceOf(ApiError);
  });
});
