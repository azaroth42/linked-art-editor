import { type KeyboardEvent, useEffect, useId, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { useEditorDrop } from "../editor/dropContext.ts";
import { type DropTarget, isConcept } from "../editor/dropTargets.ts";
import { useEntityLabels } from "../vocab/useEntityLabels.ts";
import { SMALL_BUTTON } from "../widgets/styles.ts";
import type { RefPayload } from "./refPayload.ts";

const NO_URIS: string[] = [];

/** One item of the menu: a button with the `menuitem` role. */
const MENU_ITEM =
  "flex min-h-6 w-full items-center px-3 py-1 text-start text-ink hover:bg-accent-tint focus:bg-accent-tint-strong focus:outline-none aria-disabled:text-ink-muted";

/**
 * "Link to slot…" of one workbench item (spec §6.9): the keyboard and single-pointer equivalent
 * of dragging it. The menu lists the targets the item may go to in the open record, in form
 * order (`dropTargets.ts`); choosing one makes the same write as a drop, announced in the page's
 * live region. Keyboard: Enter, Space or ArrowDown opens the menu on its first item; arrows,
 * Home and End move; Escape closes it and returns to the button.
 */
export function LinkToSlotMenu({ payload }: { payload: RefPayload }) {
  const { t } = useTranslation("editor");
  const drop = useEditorDrop();
  const menuId = useId();
  const [open, setOpen] = useState(false);
  const button = useRef<HTMLButtonElement>(null);
  const items = useRef<(HTMLElement | null)[]>([]);
  const conceptUris = useMemo(
    () => (open && isConcept(payload) ? [payload.id] : NO_URIS),
    [open, payload],
  );
  const labels = useEntityLabels(conceptUris);
  const facts = labels.facts.get(payload.id) ?? null;
  const targets: DropTarget[] = open && drop !== null ? drop.targetsFor(payload, facts) : [];
  const count = Math.max(targets.length, 1);

  useEffect(() => {
    if (open) {
      items.current[0]?.focus();
    }
  }, [open]);

  const close = () => {
    setOpen(false);
    button.current?.focus();
  };
  const choose = (target: DropTarget) => {
    drop?.link(payload, target);
    close();
  };
  const move = (index: number) => items.current[(index + count) % count]?.focus();
  const onMenuKeyDown = (event: KeyboardEvent<HTMLUListElement>) => {
    const index = items.current.findIndex((item) => item === document.activeElement);
    if (event.key === "ArrowDown") {
      event.preventDefault();
      move(index + 1);
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      move(index - 1);
    } else if (event.key === "Home") {
      event.preventDefault();
      move(0);
    } else if (event.key === "End") {
      event.preventDefault();
      move(count - 1);
    } else if (event.key === "Escape") {
      event.preventDefault();
      close();
    } else if (event.key === "Tab") {
      setOpen(false);
    }
  };

  return (
    <div className="relative">
      <button
        ref={button}
        type="button"
        className={SMALL_BUTTON}
        aria-label={t("workbench.link_named", { name: payload._label })}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? menuId : undefined}
        disabled={drop === null || drop.disabled}
        onClick={() => setOpen((value) => !value)}
        onKeyDown={(event) => {
          if (event.key === "ArrowDown" && !open) {
            event.preventDefault();
            setOpen(true);
          }
        }}
      >
        {t("workbench.link")}
      </button>
      {open && (
        <ul
          id={menuId}
          role="menu"
          aria-label={t("workbench.menu", { name: payload._label })}
          className="absolute end-0 top-full z-20 mt-1 flex min-w-64 flex-col rounded-control border border-line-strong bg-surface py-1 shadow-popover"
          onKeyDown={onMenuKeyDown}
          onBlur={(event) => {
            const next = event.relatedTarget;
            if (!(next instanceof Node && event.currentTarget.contains(next))) {
              setOpen(false);
            }
          }}
        >
          {targets.length === 0 ? (
            <li role="none">
              <button
                ref={(element) => {
                  items.current[0] = element;
                }}
                type="button"
                role="menuitem"
                tabIndex={-1}
                aria-disabled="true"
                className={MENU_ITEM}
                onClick={close}
              >
                {t("workbench.no_targets", {
                  class: t(`classes.${payload.type}`, { defaultValue: payload.type }),
                })}
              </button>
            </li>
          ) : (
            targets.map((target, index) => (
              <li key={target.key} role="none">
                <button
                  ref={(element) => {
                    items.current[index] = element;
                  }}
                  type="button"
                  role="menuitem"
                  tabIndex={-1}
                  className={MENU_ITEM}
                  onClick={() => choose(target)}
                >
                  {drop?.targetName(target)}
                </button>
              </li>
            ))
          )}
        </ul>
      )}
    </div>
  );
}
