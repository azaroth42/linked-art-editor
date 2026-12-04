/**
 * `POST /api/introspect` (Step 2.12): what a dropped or pasted URL is, fetched by the server
 * through its SSRF egress policy (the browser could not, because of CORS), and the Linked Art
 * fragments it becomes. Nothing is written; the editor adds the chosen fragment to its draft.
 */
import { useMutation } from "@tanstack/react-query";

import { api, unwrap } from "../client.ts";

/** Introspect one URL; the error is an `ApiError` with a `LAE-NET-…` or `LAE-INTRO-…` code. */
export function introspectUrl(url: string) {
  return unwrap(api.POST("/api/introspect", { body: { url } }));
}

/** {@link introspectUrl} as a mutation (each drop or paste is one request). */
export function useIntrospect() {
  return useMutation({ mutationFn: introspectUrl });
}
