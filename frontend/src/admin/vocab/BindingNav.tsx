import { useId } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import { CARD } from "../../app/styles.ts";
import { useLanguage } from "../../widgets/environment.ts";
import { localized } from "../../widgets/vocab.ts";
import type { VocabBundle } from "../../vocab/useVocabBundle.ts";
import { bindingsByClass, unboundValueSets } from "./editing.ts";

/** `aria-current` of the link to the chosen Value Set. */
const CURRENT = "page";

const ITEM =
  "flex min-h-6 flex-col rounded-control border-s-3 border-transparent px-2 py-1 text-ink hover:bg-accent-tint aria-[current=page]:border-accent aria-[current=page]:bg-accent-tint-strong aria-[current=page]:font-semibold";

/** `?set=<id>`: the link that selects a Value Set. */
export function setLink(id: string): string {
  return `?${new URLSearchParams({ set: id }).toString()}`;
}

/**
 * The Vocabulary Manager's navigation: the bindings grouped by Linked Art class, each a link to
 * the Value Set it binds (its path and the set's label), then the Value Sets no binding names.
 */
export function BindingNav({
  bundle,
  selected,
}: {
  bundle: VocabBundle | null;
  selected: string | null;
}) {
  const { t } = useTranslation("vocab_admin");
  const language = useLanguage();
  const ids = useId();
  const labelOf = (id: string) =>
    localized(bundle?.vocabularies.find((vocabulary) => vocabulary.id === id)?.label, language) ||
    id;
  const unbound = unboundValueSets(bundle);

  return (
    <nav aria-label={t("nav.label")} className={`${CARD} flex flex-col gap-4`}>
      {bindingsByClass(bundle).map(([cls, bindings], group) => (
        <div key={cls} className="flex flex-col gap-1">
          <h2 id={`${ids}-${String(group)}`} className="text-sm font-semibold text-ink-muted">
            {cls}
          </h2>
          <ul aria-labelledby={`${ids}-${String(group)}`} className="flex flex-col gap-1">
            {bindings.map((binding) => (
              <li key={`${binding.property_path} ${binding.vocabulary_id}`}>
                <Link
                  to={setLink(binding.vocabulary_id)}
                  className={ITEM}
                  aria-current={binding.vocabulary_id === selected ? CURRENT : undefined}
                >
                  <span>{labelOf(binding.vocabulary_id)}</span>
                  <span className="font-mono text-xs break-all text-ink-muted">
                    {binding.property_path}
                  </span>
                </Link>
              </li>
            ))}
          </ul>
        </div>
      ))}
      {unbound.length > 0 && (
        <div className="flex flex-col gap-1">
          <h2 id={`${ids}-unbound`} className="text-sm font-semibold text-ink-muted">
            {t("nav.unbound")}
          </h2>
          <ul aria-labelledby={`${ids}-unbound`} className="flex flex-col gap-1">
            {unbound.map((id) => (
              <li key={id}>
                <Link
                  to={setLink(id)}
                  className={ITEM}
                  aria-current={id === selected ? CURRENT : undefined}
                >
                  {labelOf(id)}
                </Link>
              </li>
            ))}
          </ul>
        </div>
      )}
    </nav>
  );
}
