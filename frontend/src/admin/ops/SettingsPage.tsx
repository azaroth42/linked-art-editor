import { type FormEvent, useId, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import {
  type Setting,
  type SettingWritten,
  useSystemSettings,
  useWriteSetting,
} from "../../api/hooks/ops.ts";
import { PAGE_HEADING, PRIMARY_BUTTON, STANDALONE_LINK } from "../../app/styles.ts";
import { useDocumentTitle } from "../../app/useDocumentTitle.ts";
import { useErrorMessage } from "../../app/useErrorMessage.ts";
import { useFormatters } from "../../i18n/useFormatters.ts";
import { ERROR, HELP, INPUT, LABEL, TEXTAREA } from "../../widgets/styles.ts";
import { LangMapField } from "../vocab/LangMapField.tsx";
import type { LangMap } from "../vocab/editing.ts";
import { HEALTH_PATH } from "./opsPaths.ts";

type Kind = "integer" | "list" | "boolean" | "langmap";

const WHEN: Intl.DateTimeFormatOptions = { dateStyle: "short", timeStyle: "short" };

/** How each setting is edited (`lae.settings_store.SPECS`). */
export const SETTING_KINDS: Record<string, Kind> = {
  draft_ttl_days: "integer",
  qlever_rebuild_threshold: "integer",
  sparql_public_timeout_s: "integer",
  sparql_public_rate_limit: "integer",
  egress_allow: "list",
  egress_deny: "list",
  maintenance_mode: "boolean",
  maintenance_banner: "langmap",
};

/** The text a value is edited as (`list`: one entry per line). */
function draftOf(kind: Kind, value: unknown): unknown {
  if (kind === "list") {
    return Array.isArray(value) ? value.join("\n") : "";
  }
  if (kind === "integer") {
    return typeof value === "number" ? String(value) : "";
  }
  return value;
}

/** The value to send for a draft; `undefined` when the draft cannot be one. */
function valueOf(kind: Kind, draft: unknown): unknown {
  switch (kind) {
    case "integer": {
      const text = String(draft).trim();
      return /^-?\d+$/.test(text) ? Number(text) : undefined;
    }
    case "list":
      return String(draft)
        .split("\n")
        .map((line) => line.trim())
        .filter((line) => line !== "");
    case "boolean":
      return draft === true;
    case "langmap":
      return draft ?? {};
  }
}

/** What the last save of a setting did; kept by the page, since a save remounts the form. */
export interface Outcome {
  key: string;
  written?: SettingWritten;
  error?: unknown;
}

interface SettingFormProps {
  setting: Setting;
  /** The outcome of the last save of this setting, if any. */
  outcome: Outcome | null;
  onOutcome: (outcome: Outcome) => void;
}

function SettingForm({ setting, outcome, onOutcome }: SettingFormProps) {
  const { t } = useTranslation("admin");
  const { formatDate } = useFormatters();
  const errorMessage = useErrorMessage();
  const write = useWriteSetting();
  const kind = SETTING_KINDS[setting.key] ?? "integer";
  const [draft, setDraft] = useState<unknown>(() => draftOf(kind, setting.value));
  const [invalid, setInvalid] = useState(false);
  const written = outcome?.written ?? null;
  const inputId = useId();
  const helpId = useId();
  const label = t(`settings.keys.${setting.key}.label`);

  const onSubmit = (event: FormEvent) => {
    event.preventDefault();
    const value = valueOf(kind, draft);
    if (value === undefined) {
      setInvalid(true);
      return;
    }
    setInvalid(false);
    write.mutate(
      { key: setting.key, value, version: setting.version },
      {
        onSuccess: (result) => onOutcome({ key: setting.key, written: result }),
        onError: (error) => onOutcome({ key: setting.key, error }),
      },
    );
  };

  const control = (() => {
    switch (kind) {
      case "boolean":
        return (
          <label className="inline-flex min-h-6 items-center gap-2 text-slate-900">
            <input
              type="checkbox"
              className="size-5"
              checked={draft === true}
              aria-describedby={helpId}
              onChange={(event) => setDraft(event.target.checked)}
            />
            {label}
          </label>
        );
      case "langmap":
        return (
          <LangMapField
            label={label}
            value={(draft as LangMap | null) ?? null}
            onChange={(value) => setDraft(value ?? {})}
            multiline
          />
        );
      case "list":
        return (
          <>
            <label htmlFor={inputId} className={LABEL}>
              {label}
            </label>
            <textarea
              id={inputId}
              className={TEXTAREA}
              value={String(draft)}
              aria-describedby={helpId}
              onChange={(event) => setDraft(event.target.value)}
            />
          </>
        );
      default:
        return (
          <>
            <label htmlFor={inputId} className={LABEL}>
              {label}
            </label>
            <input
              id={inputId}
              className={`${INPUT} max-w-48`}
              inputMode="numeric"
              value={String(draft)}
              aria-describedby={helpId}
              aria-invalid={invalid}
              onChange={(event) => setDraft(event.target.value)}
            />
          </>
        );
    }
  })();

  return (
    <form
      onSubmit={onSubmit}
      className="flex flex-col gap-2 rounded border border-slate-300 p-4"
      aria-label={label}
      data-testid={`setting-${setting.key}`}
    >
      {control}
      <p id={helpId} className={HELP}>
        {t(`settings.keys.${setting.key}.help`)}
      </p>
      <p className={HELP} data-testid="setting-version">
        {setting.version === 0
          ? t("settings.version_default")
          : t("settings.version", {
              version: setting.version,
              when: setting.updated_at === null ? "" : formatDate(setting.updated_at, WHEN),
            })}
      </p>
      <div className="flex flex-wrap items-center gap-3">
        <button type="submit" className={PRIMARY_BUTTON} disabled={write.isPending}>
          {t("settings.save")}
        </button>
      </div>
      {invalid && (
        <p className={ERROR} role="alert">
          {t("settings.not_a_number")}
        </p>
      )}
      {outcome?.error !== undefined && (
        <p className={ERROR} role="alert">
          {errorMessage(outcome.error) ?? t("settings.save_failed")}
        </p>
      )}
      {written !== null && (
        <p className="text-sm text-green-900" role="status">
          {t("settings.saved", { version: written.version })}
          {written.broadcast === "failed" && ` ${t("settings.broadcast_failed")}`}
          {setting.key === "maintenance_mode" &&
            written.value === true &&
            ` ${t("settings.in_flight", { count: written.publishes_in_flight })}`}
        </p>
      )}
    </form>
  );
}

/**
 * `/admin/settings`: every system setting (Phase 2 Step 2.17), for users with `manage_system`.
 * Each setting is saved on its own with the version the page showed: a setting changed by
 * someone else in the meantime is refused (`LAE-OPS-004`) and the page reloads its values.
 */
export function SettingsPage() {
  const { t } = useTranslation("admin");
  useDocumentTitle(t("settings.title"));
  const errorMessage = useErrorMessage();
  const settings = useSystemSettings();
  const [outcome, setOutcome] = useState<Outcome | null>(null);

  return (
    <div className="flex flex-col gap-4">
      <h1 className={PAGE_HEADING}>{t("settings.title")}</h1>
      <p className="max-w-prose text-slate-700">{t("settings.intro")}</p>
      <Link to={HEALTH_PATH} className={STANDALONE_LINK}>
        {t("settings.health_link")}
      </Link>
      {settings.isError && (
        <p className={ERROR} role="alert">
          {errorMessage(settings.error) ?? t("settings.load_failed")}
        </p>
      )}
      {settings.data?.map((setting) => (
        // Keyed by version: a newer version (after a save or a conflict) resets the form.
        <SettingForm
          key={`${setting.key} ${String(setting.version)}`}
          setting={setting}
          outcome={outcome?.key === setting.key ? outcome : null}
          onOutcome={setOutcome}
        />
      ))}
    </div>
  );
}
