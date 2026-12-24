import { useTranslation } from "react-i18next";

import { REFERENCE_ADDRESS, REFERENCE_ADDRESS_NAME } from "./styles.ts";
import { httpUrl } from "./urls.ts";

interface ReferenceAddressProps {
  uri: string;
  /** The address stands in for the name the reference does not have. */
  asName?: boolean;
}

/**
 * The address of a reference: a link that opens it in a new tab when it is a web address (a
 * record's own address is its public page); any other identifier is plain text.
 */
export function ReferenceAddress({ uri, asName = false }: ReferenceAddressProps) {
  const { t } = useTranslation("editor");
  const style = asName ? REFERENCE_ADDRESS_NAME : REFERENCE_ADDRESS;
  if (httpUrl(uri) === null) {
    return <span className={style}>{uri}</span>;
  }
  return (
    <a href={uri} target="_blank" rel="noopener noreferrer" className={style}>
      {uri} <span className="sr-only">{t("widgets.reference.new_tab")}</span>
    </a>
  );
}
