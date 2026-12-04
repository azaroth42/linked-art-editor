import { type ClipboardEvent, type ReactNode, useCallback, useState } from "react";
import { useTranslation } from "react-i18next";

import { useIntrospect } from "../api/hooks/introspect.ts";
import { useErrorMessage } from "../app/useErrorMessage.ts";
import { useEditorDrop } from "../editor/dropContext.ts";
import { DropDisambiguation } from "../editor/DropDisambiguation.tsx";
import { type IntrospectResult, isHttpUrl } from "../editor/introspection.ts";
import { HELP, SMALL_BUTTON } from "./styles.ts";
import { looksLikeWkt, normalizeWkt } from "./wkt.ts";
import { localized } from "./vocab.ts";
import { useLanguage } from "./environment.ts";

type Offer =
  | { kind: "url"; result: IntrospectResult }
  | { kind: "wkt"; wkt: string }
  | { kind: "error"; message: string };

/**
 * Smart Paste (Step 2.12, spec §6.5): pasting a URL into a text field still pastes the text, and
 * also looks the URL up (`POST /api/introspect`); a note under the field then offers to add what
 * it is (a IIIF Manifest, an image, a web page, linked data) to the record, through the same
 * choice as a header drop. Pasting Well-Known Text offers to use it, normalized, as the record's
 * boundary (`Place.defined_by`), when the record has that slot. Nothing is added without a click.
 */
export function useSmartPaste(): {
  onPaste: (event: ClipboardEvent<HTMLElement>) => void;
  offer: ReactNode;
} {
  const { t } = useTranslation("editor");
  const language = useLanguage();
  const drop = useEditorDrop();
  const introspect = useIntrospect();
  const errorMessage = useErrorMessage();
  const [offer, setOffer] = useState<Offer | null>(null);
  const [choosing, setChoosing] = useState(false);
  const dismiss = useCallback(() => {
    setOffer(null);
    setChoosing(false);
  }, []);

  const onPaste = (event: ClipboardEvent<HTMLElement>) => {
    if (drop === null || drop.disabled) {
      return;
    }
    const text = event.clipboardData.getData("text/plain").trim();
    if (isHttpUrl(text)) {
      introspect.mutate(text, {
        onSuccess: (result) => setOffer({ kind: "url", result }),
        onError: (error) =>
          setOffer({ kind: "error", message: errorMessage(error) ?? t("introspect.failed") }),
      });
    } else if (drop.wktSlot !== null && looksLikeWkt(text)) {
      const normalized = normalizeWkt(text);
      setOffer(
        normalized.ok
          ? { kind: "wkt", wkt: normalized.wkt }
          : { kind: "error", message: t(`wkt.error.${normalized.problem}`) },
      );
    }
  };

  let content: ReactNode = null;
  if (drop !== null && offer !== null) {
    let message: string;
    let action: ReactNode = null;
    if (offer.kind === "url") {
      message = t("smart_paste.found", {
        kind: t(`introspect.kind.${offer.result.kind}`),
        name: offer.result.title ?? offer.result.url,
      });
      action = (
        <button type="button" className={SMALL_BUTTON} onClick={() => setChoosing(true)}>
          {t("smart_paste.add")}
        </button>
      );
    } else if (offer.kind === "wkt") {
      message = t("smart_paste.wkt", { wkt: offer.wkt });
      action = (
        <button
          type="button"
          className={SMALL_BUTTON}
          onClick={() => {
            drop.setWkt(offer.wkt);
            dismiss();
          }}
        >
          {t("smart_paste.use_wkt", {
            target: drop.wktSlot === null ? "" : localized(drop.wktSlot.label, language),
          })}
        </button>
      );
    } else {
      message = offer.message;
    }
    content = (
      <div className="flex flex-wrap items-center gap-2" data-testid="smart-paste">
        <p className={`${HELP} break-all`}>{message}</p>
        {action}
        <button type="button" className={SMALL_BUTTON} onClick={dismiss}>
          {t("smart_paste.dismiss")}
        </button>
        {choosing && offer.kind === "url" && (
          <DropDisambiguation
            result={offer.result}
            onChoose={(target) => {
              drop.addUrl(offer.result, target);
              dismiss();
            }}
            onCancel={() => setChoosing(false)}
          />
        )}
      </div>
    );
  } else if (introspect.isPending) {
    content = <p className={HELP}>{t("introspect.looking_up_short")}</p>;
  }
  return { onPaste, offer: content };
}
