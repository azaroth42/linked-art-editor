import { type ReactNode, useEffect, useId, useRef } from "react";
import { DIALOG, SECTION_HEADING } from "../app/styles.ts";

interface GridDialogProps {
  title: string;
  /** Escape closes the dialog unless something is under way. */
  busy: boolean;
  onClose: () => void;
  children: ReactNode;
}

/**
 * The modal `<dialog>` of the Grid's batch actions (review, fill-down, find-and-replace, batch
 * publish): labelled by its title, Escape closes it unless the action is under way. The first
 * focusable control inside takes the focus when it opens (the dialog element's own behaviour).
 */
export function GridDialog({ title, busy, onClose, children }: GridDialogProps) {
  const ref = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  const pending = useRef(false);
  pending.current = busy;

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
    }
    const cancel = (event: Event) => {
      event.preventDefault();
      if (!pending.current) {
        onClose();
      }
    };
    dialog.addEventListener("cancel", cancel);
    return () => dialog.removeEventListener("cancel", cancel);
  }, [onClose]);

  return (
    <dialog ref={ref} aria-labelledby={titleId} className={`${DIALOG} max-w-2xl`}>
      <h2 id={titleId} className={`mb-3 ${SECTION_HEADING}`}>
        {title}
      </h2>
      <div className="flex flex-col gap-3">{children}</div>
    </dialog>
  );
}
