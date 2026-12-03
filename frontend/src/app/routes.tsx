/**
 * The SPA's routes. All share the `AppShell` layout; every page except the login page and the
 * 404 page needs a signed-in user. `/` is the search workbench (`/search`). The public reader (`/id/{uuid}`) is server-rendered by the API
 * (decision D8) and never routed here.
 */
import { Navigate, type RouteObject } from "react-router";

import { VocabManagerPage } from "../admin/vocab/VocabManagerPage.tsx";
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
            <EditorPage />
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
        path: "/admin/vocab",
        element: (
          <RequireAuth>
            <RequirePermission permission="manage_vocabularies" fallback={<ForbiddenPage />}>
              <VocabManagerPage />
            </RequirePermission>
          </RequireAuth>
        ),
      },
      { path: LOGIN_PATH, element: <LoginPage /> },
      { path: "*", element: <NotFoundPage /> },
    ],
  },
];
