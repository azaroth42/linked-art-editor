import { useTranslation } from "react-i18next";

import { HELP } from "../widgets/styles.ts";

/** The quiet divider between the fields that hold values and the empty ones (`valuesFirst.ts`). */
export function MoreFields() {
  const { t } = useTranslation("editor");
  return (
    <p
      className={`${HELP} w-full border-t border-line pt-3 [&+fieldset]:mt-3 [fieldset+&]:mt-5`}
      data-testid="more-fields"
    >
      {t("profile.more_fields")}
    </p>
  );
}
