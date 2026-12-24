import { type FocusEvent, type KeyboardEvent, useEffect, useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { cardPosition } from "./cardPosition.ts";
import { ReferenceCard } from "./ReferenceCard.tsx";
import { CARD_BUTTON, REFERENCE_CARD } from "./styles.ts";

interface ReferenceCardButtonProps {
  /** The address of the entity referred to. */
  uri: string;
  /** What the form calls it: names the control, and the card until the details are there. */
  name: string;
}

/**
 * The control beside a reference that opens a card with the entity's core details
 * ({@link ReferenceCard}). A click, Enter or Space opens and closes it. The card is a dialog that
 * does not block the page: it takes the focus when it opens and follows the control in the tab
 * order; tabbing out of it, a click elsewhere or Escape closes it, and Escape puts the focus
 * back on the control. So no two cards are open at once. It is placed in the window beside the
 * control (`cardPosition`) and follows it when the page scrolls.
 */
export function ReferenceCardButton({ uri, name }: ReferenceCardButtonProps) {
  const { t } = useTranslation("editor");
  const cardId = useId();
  const [open, setOpen] = useState(false);
  const wrapper = useRef<HTMLSpanElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const card = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const box = card.current;
    if (!open || box === null) {
      return;
    }
    const place = () => {
      const control = button.current?.getBoundingClientRect();
      if (control !== undefined) {
        const { top, left } = cardPosition(control, box.getBoundingClientRect(), {
          width: document.documentElement.clientWidth,
          height: globalThis.innerHeight,
        });
        box.style.top = `${String(top)}px`;
        box.style.left = `${String(left)}px`;
      }
    };
    const onPointerDown = (event: PointerEvent) => {
      if (!(event.target instanceof Node && wrapper.current?.contains(event.target))) {
        setOpen(false);
      }
    };
    place();
    box.focus({ preventScroll: true });
    // The card grows when its details or its image arrive.
    const resized = "ResizeObserver" in globalThis ? new ResizeObserver(place) : null;
    resized?.observe(box);
    document.addEventListener("pointerdown", onPointerDown, true);
    globalThis.addEventListener("scroll", place, true);
    globalThis.addEventListener("resize", place);
    return () => {
      resized?.disconnect();
      document.removeEventListener("pointerdown", onPointerDown, true);
      globalThis.removeEventListener("scroll", place, true);
      globalThis.removeEventListener("resize", place);
    };
  }, [open]);

  const onKeyDown = (event: KeyboardEvent) => {
    if (!open) {
      return;
    }
    // The keys of the list or dialog around the reference do not apply inside its card.
    event.stopPropagation();
    if (event.key === "Escape") {
      event.preventDefault();
      setOpen(false);
      button.current?.focus();
    }
  };
  const onBlur = (event: FocusEvent) => {
    const next = event.relatedTarget;
    if (next instanceof Node && wrapper.current?.contains(next) !== true) {
      setOpen(false);
    }
  };

  return (
    // Escape is for whatever has the focus inside: the control or anything in the card.
    // eslint-disable-next-line jsx-a11y/no-static-element-interactions
    <span ref={wrapper} className="inline-flex" onKeyDown={onKeyDown} onBlur={onBlur}>
      <button
        ref={button}
        type="button"
        className={CARD_BUTTON}
        aria-label={t("widgets.card.about", { name })}
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-controls={open ? cardId : undefined}
        onClick={() => setOpen(!open)}
      >
        <svg viewBox="0 0 20 20" className="size-4" aria-hidden="true" focusable="false">
          <circle cx="10" cy="10" r="8" fill="none" stroke="currentColor" strokeWidth="1.75" />
          <circle cx="10" cy="6.25" r="1.15" fill="currentColor" />
          <path d="M10 9.25v5" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" />
        </svg>
      </button>
      {open && (
        <div
          ref={card}
          id={cardId}
          role="dialog"
          aria-label={t("widgets.card.about", { name })}
          tabIndex={-1}
          className={REFERENCE_CARD}
        >
          <ReferenceCard uri={uri} name={name} />
        </div>
      )}
    </span>
  );
}
