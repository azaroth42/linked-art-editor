import { useEffect, useId, useRef } from "react";
import { useTranslation } from "react-i18next";

import { PRIMARY_BUTTON, SECONDARY_BUTTON } from "../app/styles.ts";
import { HELP } from "../widgets/styles.ts";
import { type IntrospectResult, type IntrospectTarget, targetsOf } from "./introspection.ts";

interface DropDisambiguationProps {
  result: IntrospectResult;
  onChoose: (target: IntrospectTarget) => void;
  onCancel: () => void;
}

/**
 * The one-click choice after a URL is dropped on the record header, pasted, or entered with
 * "Add from a web address" (spec §6.4, "Canvas vs. Slot Disambiguation"): what the server found,
 * and one button per property it can be added to ("Add as representation", "Add as subject_of",
 * for linked data "Add as equivalent"). The suggested one comes first and has the focus; Escape
 * or Cancel adds nothing. A modal `<dialog>`, so focus stays inside until a choice is made.
 */
export function DropDisambiguation({ result, onChoose, onCancel }: DropDisambiguationProps) {
  const { t } = useTranslation("editor");
  const ref = useRef<HTMLDialogElement>(null);
  const first = useRef<HTMLButtonElement>(null);
  const titleId = useId();
  const bodyId = useId();
  const offered = targetsOf(result);
  const ordered =
    result.suggested === null || result.suggested === undefined
      ? offered
      : [result.suggested, ...offered.filter((target) => target !== result.suggested)].filter(
          (target) => offered.includes(target),
        );

  useEffect(() => {
    const dialog = ref.current;
    if (dialog === null) {
      return undefined;
    }
    if (!dialog.open) {
      if (typeof dialog.showModal === "function") {
        dialog.showModal();
      } else {
        dialog.setAttribute("open", "");
      }
      first.current?.focus();
    }
    const cancel = (event: Event) => {
      event.preventDefault();
      onCancel();
    };
    dialog.addEventListener("cancel", cancel);
    return () => dialog.removeEventListener("cancel", cancel);
  }, [onCancel]);

  return (
    <dialog
      ref={ref}
      aria-labelledby={titleId}
      aria-describedby={bodyId}
      data-testid="drop-disambiguation"
      className="m-auto max-w-lg rounded-lg p-6 shadow-xl backdrop:bg-slate-900/50"
    >
      <h2 id={titleId} className="mb-2 text-xl font-semibold text-slate-900">
        {result.title === null || result.title === ""
          ? t("introspect.choose_title")
          : t("introspect.choose_title_named", { title: result.title })}
      </h2>
      <div id={bodyId} className="mb-4 flex flex-col gap-1">
        <p className="text-slate-900">{t(`introspect.kind.${result.kind}`)}</p>
        <p className={`${HELP} break-all`}>{result.url}</p>
      </div>
      <div className="flex flex-col items-stretch gap-2">
        {ordered.map((target, index) => (
          <button
            key={target}
            ref={index === 0 ? first : undefined}
            type="button"
            className={index === 0 ? PRIMARY_BUTTON : SECONDARY_BUTTON}
            onClick={() => onChoose(target)}
          >
            {t(`introspect.target.${target}`)}
          </button>
        ))}
        <button type="button" className={SECONDARY_BUTTON} onClick={onCancel}>
          {t("introspect.cancel")}
        </button>
      </div>
    </dialog>
  );
}
