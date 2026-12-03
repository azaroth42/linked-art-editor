/**
 * TanStack Query hooks for collaboration (Step 2.9): comment threads, the mention picker,
 * watches, notifications and the Review Inbox's draft list (`GET /api/drafts` with filters).
 *
 * Notifications are polled every {@link NOTIFICATION_POLL_MS} and refetched when the window
 * regains focus; their payloads are typed ids and numbers, rendered from locale keys.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, type Schemas, unwrap } from "../client.ts";

export type CommentThread = Schemas["ThreadView"];
export type ThreadComment = Schemas["CommentView"];
export type MentionUser = Schemas["MentionUser"];
export type Notification = Schemas["NotificationView"];
export type NotificationPage = Schemas["NotificationPage"];
export type DraftSummary = Schemas["DraftSummary"];
export type DraftValidationStatus = Schemas["DraftValidationStatus"];
export type ValidationFilter = Schemas["ValidationFilter"];
export type WatchKind = Schemas["WatchTargetKind"];

/** How often the notification bell asks for new notifications. */
export const NOTIFICATION_POLL_MS = 60 * 1000;

/** Distinct users one comment may mention (`lae.collab.threads.MAX_MENTIONS`). */
export const MAX_MENTIONS = 20;

/** Longest comment body the server accepts (`lae.collab.threads.MAX_BODY`). */
export const MAX_COMMENT_LENGTH = 10_000;

const threadsKey = (recordId: string) => ["threads", recordId] as const;

/** `GET /api/records/{id}/threads`: the record's threads with their comments, oldest first. */
export function useThreads(recordId: string, enabled = true) {
  return useQuery({
    queryKey: threadsKey(recordId),
    queryFn: () =>
      unwrap(
        api.GET("/api/records/{record_id}/threads", {
          params: { path: { record_id: recordId } },
        }),
      ),
    enabled: enabled && recordId !== "",
  });
}

/** What a new thread or comment sends. */
export interface CommentInput {
  body: string;
  /** User ids the author picked in the mention picker. */
  mentions: string[];
}

/** `POST /api/records/{id}/threads`: open a thread on `anchorIri` with its first comment. */
export function useCreateThread(recordId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ anchorIri, body, mentions }: CommentInput & { anchorIri: string }) =>
      unwrap(
        api.POST("/api/records/{record_id}/threads", {
          params: { path: { record_id: recordId } },
          body: { anchor_iri: anchorIri, body, mentions },
        }),
      ),
    onSuccess: () => client.invalidateQueries({ queryKey: threadsKey(recordId) }),
  });
}

/** `POST /api/threads/{id}/comments`. */
export function useAddComment(recordId: string, threadId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ body, mentions }: CommentInput) =>
      unwrap(
        api.POST("/api/threads/{thread_id}/comments", {
          params: { path: { thread_id: threadId } },
          body: { body, mentions },
        }),
      ),
    onSettled: () => client.invalidateQueries({ queryKey: threadsKey(recordId) }),
  });
}

/** `POST /api/threads/{id}/resolve`. */
export function useResolveThread(recordId: string, threadId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: () =>
      unwrap(
        api.POST("/api/threads/{thread_id}/resolve", {
          params: { path: { thread_id: threadId } },
        }),
      ),
    onSettled: () => client.invalidateQueries({ queryKey: threadsKey(recordId) }),
  });
}

/** `GET /api/mentions/users?q=`: people who may be mentioned, whose name contains `q`. */
export function useMentionCandidates(q: string) {
  const query = q.trim();
  return useQuery({
    queryKey: ["mentions", query],
    queryFn: ({ signal }) =>
      unwrap(api.GET("/api/mentions/users", { params: { query: { q: query } }, signal })),
    enabled: query.length > 0,
    staleTime: 30 * 1000,
    retry: false,
  });
}

const watchKey = (kind: WatchKind, id: string) => ["watch", kind, id] as const;

/** Whether the caller watches the target (`GET /api/watch?kind=&id=`). */
export function useWatching(kind: WatchKind, id: string) {
  return useQuery({
    queryKey: watchKey(kind, id),
    queryFn: async () =>
      (await unwrap(api.GET("/api/watch", { params: { query: { kind, id } } }))).length > 0,
    enabled: id !== "",
  });
}

/** `PUT` (watch) or `DELETE` (stop watching) `/api/watch/{kind}/{id}`. */
export function useSetWatching(kind: WatchKind, id: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async (watching: boolean) => {
      const params = { path: { kind, target_id: id } };
      if (watching) {
        await unwrap(api.PUT("/api/watch/{kind}/{target_id}", { params }));
      } else {
        await unwrap(api.DELETE("/api/watch/{kind}/{target_id}", { params }));
      }
      return watching;
    },
    onSuccess: (watching) => client.setQueryData(watchKey(kind, id), watching),
  });
}

const NOTIFICATIONS_KEY = ["notifications"] as const;

/** The caller's latest notifications and unread count, polled while `enabled`. */
export function useNotifications(enabled: boolean) {
  return useQuery({
    queryKey: NOTIFICATIONS_KEY,
    queryFn: () => unwrap(api.GET("/api/notifications", { params: { query: { limit: 20 } } })),
    enabled,
    refetchInterval: NOTIFICATION_POLL_MS,
    refetchOnWindowFocus: true,
  });
}

/** `POST /api/notifications/{id}/read` (idempotent). */
export function useMarkRead() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (id: number) =>
      unwrap(
        api.POST("/api/notifications/{notification_id}/read", {
          params: { path: { notification_id: id } },
        }),
      ),
    onSettled: () => client.invalidateQueries({ queryKey: NOTIFICATIONS_KEY }),
  });
}

/** The Review Inbox filters (Editor-only on the server). */
export interface InboxFilters {
  /** `human`, `agent`, or a user id; `null`: anyone. */
  contributor: string | null;
  /** OR between the values; empty: no filter. */
  validation: readonly ValidationFilter[];
  /** Hours; `null`: no filter. */
  expiresWithin: number | null;
}

export const NO_FILTERS: InboxFilters = { contributor: null, validation: [], expiresWithin: null };

const draftsKey = ["drafts"] as const;

/** `GET /api/drafts` with the Review Inbox filters, closest to expiry first. */
export function useDrafts(filters: InboxFilters) {
  return useQuery({
    queryKey: [...draftsKey, filters],
    queryFn: () =>
      unwrap(
        api.GET("/api/drafts", {
          params: {
            query: {
              contributor: filters.contributor ?? undefined,
              validation: filters.validation.length > 0 ? [...filters.validation] : undefined,
              expires_within: filters.expiresWithin ?? undefined,
            },
          },
        }),
      ),
  });
}

/** `POST /api/records/{id}/draft/extend`: postpone the draft's expiry by a full TTL. */
export function useExtendDraft() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (recordId: string) =>
      unwrap(
        api.POST("/api/records/{record_id}/draft/extend", {
          params: { path: { record_id: recordId } },
        }),
      ),
    onSettled: () => client.invalidateQueries({ queryKey: draftsKey }),
  });
}

/** Refetch the inbox (after a discard). */
export function useInvalidateDrafts() {
  const client = useQueryClient();
  return () => client.invalidateQueries({ queryKey: draftsKey });
}
