/**
 * The SPA's routes. All share the `AppShell` layout; every page except the login page and the
 * 404 page needs a signed-in user. `/` is the search workbench (`/search`). The public reader (`/id/{uuid}`) is server-rendered by the API
 * (decision D8) and never routed here.
 */
import { Navigate, type RouteObject, useParams } from "react-router";

import { BACKUPS_PATH } from "../admin/backupPaths.ts";
import { BackupsPage } from "../admin/BackupsPage.tsx";
import { HealthDashboard } from "../admin/ops/HealthDashboard.tsx";
import { HEALTH_PATH, SETTINGS_PATH } from "../admin/ops/opsPaths.ts";
import { SettingsPage } from "../admin/ops/SettingsPage.tsx";
import { SidecarsPage } from "../admin/SidecarsPage.tsx";
import { VocabManagerPage } from "../admin/vocab/VocabManagerPage.tsx";
import { IMPORT_PATH } from "../batch/importPaths.ts";
import { StagingWizard } from "../batch/StagingWizard.tsx";
import { EditorPage } from "../editor/EditorPage.tsx";
import { GRID_PATH } from "../grid/gridParams.ts";
import { GridView } from "../grid/GridView.tsx";
import { HistoryPage } from "../editor/HistoryPage.tsx";
import { INBOX_PATH } from "../inbox/inboxPaths.ts";
import { ReviewInbox } from "../inbox/ReviewInbox.tsx";
import { MergeWorkbench } from "../merge/MergeWorkbench.tsx";
import { SearchPage } from "../search/SearchPage.tsx";
import { SEARCH_PATH } from "../search/searchParams.ts";
import { AppShell } from "./AppShell.tsx";
import { LOGIN_PATH } from "./loginPaths.ts";
import { LoginPage } from "./LoginPage.tsx";
import { NotFoundPage } from "./NotFoundPage.tsx";
import { RequireAuth } from "./RequireAuth.tsx";
import { RequirePermission } from "./RequirePermission.tsx";
import { ForbiddenPage } from "./ForbiddenPage.tsx";

/**
 * The editor of the record in the path, remounted when the record changes ("Create similar",
 * a record opened from the command palette), so nothing of the previous record's page is kept.
 */
function EditorRoute() {
  const { id = "" } = useParams();
  return <EditorPage key={id} />;
}

export const routes: RouteObject[] = [
  {
    element: <AppShell />,
    children: [
      // The faceted search workbench is the landing page after sign-in (Step 2.7).
      { path: "/", element: <Navigate to={SEARCH_PATH} replace /> },
      {
        path: SEARCH_PATH,
        element: (
          <RequireAuth>
            <SearchPage />
          </RequireAuth>
        ),
      },
      {
        path: GRID_PATH,
        element: (
          <RequireAuth>
            <GridView />
          </RequireAuth>
        ),
      },
      {
        path: "/edit/:id",
        element: (
          <RequireAuth>
            <EditorRoute />
          </RequireAuth>
        ),
      },
      {
        path: "/records/:id/history",
        element: (
          <RequireAuth>
            <HistoryPage />
          </RequireAuth>
        ),
      },
      {
        path: "/merge/:sourceId/:targetId",
        element: (
          <RequireAuth>
            <RequirePermission permission="merge" fallback={<ForbiddenPage />}>
              <MergeWorkbench />
            </RequirePermission>
          </RequireAuth>
        ),
      },
      {
        path: INBOX_PATH,
        element: (
          <RequireAuth>
            <RequirePermission permission="publish" fallback={<ForbiddenPage />}>
              <ReviewInbox />
            </RequirePermission>
          </RequireAuth>
        ),
      },
      {
        path: IMPORT_PATH,
        element: (
          <RequireAuth>
            <RequirePermission permission="publish" fallback={<ForbiddenPage />}>
              <StagingWizard />
            </RequirePermission>
          </RequireAuth>
        ),
      },
      {
        path: "/admin/vocab",
        element: (
          <RequireAuth>
            <RequirePermission permission="manage_vocabularies" fallback={<ForbiddenPage />}>
              <VocabManagerPage />
            </RequirePermission>
          </RequireAuth>
        ),
      },
      {
        path: HEALTH_PATH,
        element: (
          <RequireAuth>
            <RequirePermission permission="manage_system" fallback={<ForbiddenPage />}>
              <HealthDashboard />
            </RequirePermission>
          </RequireAuth>
        ),
      },
      {
        path: SETTINGS_PATH,
        element: (
          <RequireAuth>
            <RequirePermission permission="manage_system" fallback={<ForbiddenPage />}>
              <SettingsPage />
            </RequirePermission>
          </RequireAuth>
        ),
      },
      {
        path: "/admin/sidecars",
        element: (
          <RequireAuth>
            <RequirePermission permission="manage_system" fallback={<ForbiddenPage />}>
              <SidecarsPage />
            </RequirePermission>
          </RequireAuth>
        ),
      },
      {
        path: BACKUPS_PATH,
        element: (
          <RequireAuth>
            <RequirePermission permission="manage_backups" fallback={<ForbiddenPage />}>
              <BackupsPage />
            </RequirePermission>
          </RequireAuth>
        ),
      },
      { path: LOGIN_PATH, element: <LoginPage /> },
      { path: "*", element: <NotFoundPage /> },
    ],
  },
];
