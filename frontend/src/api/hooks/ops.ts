/**
 * TanStack Query hooks for the System Admin's operations endpoints (`lae.api.admin_ops`, Phase 2
 * Step 2.17): the Health dashboard's data, Retry / Skip of a dead letter, Run Now of a scheduler
 * job, and the system settings with their versions. Every write refetches the health data and
 * the settings.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, type Schemas, unwrap } from "../client.ts";

export type AdminHealth = Schemas["AdminHealth"];
export type FailedEvent = Schemas["FailedEvent"];
export type Daemon = Schemas["Daemon"];
export type Setting = Schemas["SettingOut"];
export type SettingWritten = Schemas["SettingWritten"];

/** The prefix of every operations query. */
export const OPS_KEY = ["ops"] as const;
export const HEALTH_KEY = ["ops", "health"] as const;
export const SETTINGS_KEY = ["ops", "settings"] as const;

/** How often the dashboard refreshes while it is open. */
export const HEALTH_REFRESH_MS = 10_000;

/** `GET /api/admin/health`, refreshed every {@link HEALTH_REFRESH_MS}. */
export function useAdminHealth() {
  return useQuery({
    queryKey: HEALTH_KEY,
    queryFn: () => unwrap(api.GET("/api/admin/health")),
    refetchInterval: HEALTH_REFRESH_MS,
    retry: false,
  });
}

/** `GET /api/admin/settings`: every setting with its value and version. */
export function useSystemSettings() {
  return useQuery({
    queryKey: SETTINGS_KEY,
    queryFn: () => unwrap(api.GET("/api/admin/settings")),
    staleTime: 0,
    retry: false,
  });
}

function useOpsMutation<V, R>(mutationFn: (variables: V) => Promise<R>) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn,
    onSettled: () => queryClient.invalidateQueries({ queryKey: OPS_KEY }),
  });
}

/** `POST /api/admin/outbox/{id}/retry`: enqueue the event that heals the dead letter's record. */
export function useRetryDeadLetter() {
  return useOpsMutation((eventId: number) =>
    unwrap(
      api.POST("/api/admin/outbox/{event_id}/retry", { params: { path: { event_id: eventId } } }),
    ),
  );
}

/** `POST /api/admin/outbox/{id}/skip`: acknowledge a dead letter. */
export function useSkipDeadLetter() {
  return useOpsMutation((eventId: number) =>
    unwrap(
      api.POST("/api/admin/outbox/{event_id}/skip", { params: { path: { event_id: eventId } } }),
    ),
  );
}

/** `POST /api/admin/daemons/{name}/run`: Run Now. */
export function useRunDaemon() {
  return useOpsMutation((name: string) =>
    unwrap(api.POST("/api/admin/daemons/{name}/run", { params: { path: { name } } })),
  );
}

/** `PUT /api/admin/settings/{key}` with the version the page showed. */
export function useWriteSetting() {
  return useOpsMutation(
    ({ key, value, version }: { key: string; value: unknown; version: number }) =>
      unwrap(
        api.PUT("/api/admin/settings/{key}", {
          params: { path: { key } },
          body: { value, version },
        }),
      ),
  );
}
