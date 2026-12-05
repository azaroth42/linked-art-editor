/**
 * The user every e2e request runs as: `playwright.config.ts` starts `lae api` with
 * `LAE_DEV_USER=<email>:<role>[,<role>...]` (docs/dev-setup.md §1), so there is no identity
 * provider. The user edits drafts (Editor), Value Sets (Vocabulary Admin, Step 2.4), the
 * sidecar datasets, the Health dashboard and the system settings (System Admin, Steps 2.14
 * and 2.17). `/auth/me` lists the roles sorted.
 */
export const E2E_DEV_USER = {
  email: "e2e-editor@example.org",
  roles: ["Editor", "System Admin", "Vocabulary Admin"],
} as const;

/** The `LAE_DEV_USER` value of {@link E2E_DEV_USER}. */
export const E2E_DEV_USER_SETTING = `${E2E_DEV_USER.email}:${E2E_DEV_USER.roles.join(",")}`;
