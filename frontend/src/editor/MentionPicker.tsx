import { useId, useState } from "react";
import { useTranslation } from "react-i18next";

import { MAX_MENTIONS, type MentionUser, useMentionCandidates } from "../api/hooks/collab.ts";
import { SMALL_BUTTON } from "../widgets/styles.ts";

const INPUT = "min-h-6 w-full rounded border border-slate-400 bg-white px-2 py-1 text-slate-900";

interface MentionPickerProps {
  /** The people mentioned so far. */
  value: readonly MentionUser[];
  onChange: (next: MentionUser[]) => void;
  disabled?: boolean;
}

/**
 * Pick the people a comment mentions: search by name (`GET /api/mentions/users`, people who may
 * edit drafts), add with a button, remove from the list. The comment sends their ids; the server
 * never reads mentions out of the text. At most {@link MAX_MENTIONS}.
 */
export function MentionPicker({ value, onChange, disabled = false }: MentionPickerProps) {
  const { t } = useTranslation("editor");
  const inputId = useId();
  const resultsId = useId();
  const [query, setQuery] = useState("");
  const candidates = useMentionCandidates(query);
  const chosen = new Set(value.map((person) => person.id));
  const full = value.length >= MAX_MENTIONS;
  const offered = (candidates.data ?? []).filter((person) => !chosen.has(person.id));
  return (
    <div className="flex flex-col gap-1">
      <label htmlFor={inputId} className="text-sm font-medium text-slate-900">
        {t("comments.mention_search")}
      </label>
      <input
        id={inputId}
        type="search"
        className={INPUT}
        value={query}
        disabled={disabled || full}
        aria-describedby={resultsId}
        onChange={(event) => setQuery(event.target.value)}
      />
      <div id={resultsId} aria-live="polite">
        {query.trim() !== "" && candidates.isSuccess && offered.length === 0 && (
          <p className="text-sm text-slate-700">{t("comments.mention_none")}</p>
        )}
        {offered.length > 0 && (
          <ul className="flex flex-wrap gap-2">
            {offered.map((person) => (
              <li key={person.id}>
                <button
                  type="button"
                  className={SMALL_BUTTON}
                  disabled={disabled || full}
                  onClick={() => {
                    onChange([...value, person]);
                    setQuery("");
                  }}
                >
                  {t("comments.mention_add", { name: person.display_name })}
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>
      {value.length > 0 && (
        <div>
          <p className="text-sm text-slate-700">{t("comments.mentioned")}</p>
          <ul className="flex flex-wrap gap-2" data-testid="mentioned">
            {value.map((person) => (
              <li key={person.id} className="inline-flex items-center gap-1">
                <span>@{person.display_name}</span>
                <button
                  type="button"
                  className={SMALL_BUTTON}
                  disabled={disabled}
                  onClick={() => onChange(value.filter((other) => other.id !== person.id))}
                >
                  {t("comments.mention_remove", { name: person.display_name })}
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
