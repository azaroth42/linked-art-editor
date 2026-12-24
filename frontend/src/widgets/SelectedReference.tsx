import { useTranslation } from "react-i18next";

import { ReferenceCardButton } from "./ReferenceCardButton.tsx";
import { HELP } from "./styles.ts";
import type { ReferenceName } from "./useReferenceNames.ts";

/**
 * Under a select whose value is not one of its own terms (a concept of the collection the record
 * came from): says so, with the card about it.
 */
export function SelectedReference({ name, uri }: ReferenceName) {
  const { t } = useTranslation("editor");
  if (uri === null) {
    return null;
  }
  return (
    <span className={`${HELP} flex items-center gap-1`}>
      {t("widgets.card.other_term")}
      <ReferenceCardButton uri={uri} name={name} />
    </span>
  );
}
