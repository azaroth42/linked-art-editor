/**
 * TanStack Query hooks for the Backups page (`lae.api.backups`, Phase 2 Step 2.19): the list of
 * backup and restore-check jobs (refetched every few seconds while one is queued or running),
 * one job with its log, and the two requests that start a run.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, type Schemas, unwrap } from "../client.ts";

export type BackupList = Schemas["BackupList"];
export type BackupJob = Schemas["BackupJobOut"];
export type BackupType = NonNullable<Schemas["BackupRequest"]["type"]>;

export const BACKUPS_KEY = ["admin", "backups"] as const;

/** How often the list is refetched while a run is queued or running (ms). */
export const RUNNING_POLL_MS = 3000;

/** Whether a job has not finished yet. */
export function isActive(job: BackupJob): boolean {
  return job.status === "queued" || job.status === "running";
}

/** `GET /api/admin/backups`. */
export function useBackups() {
  return useQuery({
    queryKey: BACKUPS_KEY,
    queryFn: () => unwrap(api.GET("/api/admin/backups")),
    refetchInterval: (query) =>
      query.state.data?.jobs.some(isActive) === true ? RUNNING_POLL_MS : false,
    retry: false,
  });
}

/** `GET /api/admin/backups/{id}`: one job with its log (only while `enabled`). */
export function useBackupJob(id: string, enabled: boolean) {
  return useQuery({
    queryKey: [...BACKUPS_KEY, id],
    queryFn: () =>
      unwrap(api.GET("/api/admin/backups/{job_id}", { params: { path: { job_id: id } } })),
    enabled,
    retry: false,
  });
}

/** `POST /api/admin/backups` with a reason and a backup type. */
export function useStartBackup() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: { reason: string; type: BackupType }) =>
      unwrap(api.POST("/api/admin/backups", { body })),
    onSettled: () => queryClient.invalidateQueries({ queryKey: BACKUPS_KEY }),
  });
}

/** `POST /api/admin/backups/verify` with a reason. */
export function useStartVerify() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: { reason: string }) =>
      unwrap(api.POST("/api/admin/backups/verify", { body })),
    onSettled: () => queryClient.invalidateQueries({ queryKey: BACKUPS_KEY }),
  });
}
