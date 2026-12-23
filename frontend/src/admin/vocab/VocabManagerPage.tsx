import { useState } from "react";
import { useTranslation } from "react-i18next";
import { useSearchParams } from "react-router";

import { EMPTY, PAGE_HEADING } from "../../app/styles.ts";
import { useDocumentTitle } from "../../app/useDocumentTitle.ts";
import { useVocabBundle } from "../../vocab/useVocabBundle.ts";
import { ERROR } from "../../widgets/styles.ts";
import { BindingNav } from "./BindingNav.tsx";
import { ImportExportBar } from "./ImportExportBar.tsx";
import { ValueSetPane } from "./ValueSetPane.tsx";

/**
 * `/admin/vocab`: the Vocabulary Manager (Phase 2 Step 2.4; spec §7.4), for users with
 * `manage_vocabularies`. The left navigation lists the bindings by Linked Art class; the main
 * pane edits the Value Set chosen there (`?set=<id>`): its bindings' enforcement, its
 * definition (label, scope note, mode, enforcement, rule) and its ordered terms. Import YAML and
 * Export YAML move the whole registry in and out as files.
 *
 * Every save moves the registry version: the bundle's `ETag` changes, so editors pick the change
 * up the next time their bundle query refetches (on window focus), without a reload.
 */
export function VocabManagerPage() {
  const { t } = useTranslation("vocab_admin");
  useDocumentTitle(t("page.title"));
  const [params] = useSearchParams();
  const vocab = useVocabBundle();
  const [generation, setGeneration] = useState(0);
  const selected = params.get("set");

  return (
    <div className="flex flex-col gap-4">
      <h1 className={PAGE_HEADING}>{t("page.title")}</h1>
      <p className="max-w-prose text-ink-muted">{t("page.intro")}</p>
      <ImportExportBar onImported={() => setGeneration((value) => value + 1)} />
      {vocab.isError && <p className={ERROR}>{t("page.bundle_failed")}</p>}
      <div className="flex flex-col gap-6 md:flex-row">
        <div className="md:w-64 md:shrink-0">
          <BindingNav bundle={vocab.bundle} selected={selected} />
        </div>
        <div className="min-w-0 flex-1">
          {selected === null ? (
            <p className={EMPTY}>{t("page.choose")}</p>
          ) : (
            <ValueSetPane
              key={`${selected} ${String(generation)}`}
              id={selected}
              bundle={vocab.bundle}
            />
          )}
        </div>
      </div>
    </div>
  );
}
