/**
 * A slot as a drop zone for URLs (Step 2.12, spec §6.4): a link dragged from another tab or
 * application onto a `digital_object` slot (images, web pages) or an `entity_ref` slot is looked
 * up with `POST /api/introspect` and committed to that slot at once, no question asked. The
 * keyboard and single-pointer equivalent is "Add from a web address" in the record header
 * (`UrlDropZone`), and for a reference slot its own search field.
 */
import type { DragEvent } from "react";
import { useTranslation } from "react-i18next";

import type { ProfileSlot } from "../api/hooks/editing.ts";
import { useIntrospect } from "../api/hooks/introspect.ts";
import { useErrorMessage } from "../app/useErrorMessage.ts";
import { useEditorDrop } from "./dropContext.ts";
import { mayCarryUrl, urlFromDataTransfer } from "./introspection.ts";

/** The widgets a dropped URL can go to. */
export const URL_WIDGETS: ReadonlySet<ProfileSlot["widget"]> = new Set([
  "digital_object",
  "entity_ref",
]);

/** Native drag handlers that take a URL for `slot` (they do nothing for other drags). */
export function useUrlDrop(slot: ProfileSlot) {
  const { t } = useTranslation("editor");
  const drop = useEditorDrop();
  const introspect = useIntrospect();
  const errorMessage = useErrorMessage();
  const takes = drop !== null && !drop.disabled && URL_WIDGETS.has(slot.widget);
  return {
    busy: introspect.isPending,
    onDragOver: (event: DragEvent<HTMLElement>) => {
      if (takes && !event.defaultPrevented && mayCarryUrl(event.dataTransfer)) {
        event.preventDefault();
        event.stopPropagation();
        event.dataTransfer.dropEffect = "copy";
      }
    },
    onDrop: (event: DragEvent<HTMLElement>) => {
      if (!takes || event.defaultPrevented) {
        return;
      }
      const url = urlFromDataTransfer(event.dataTransfer);
      if (url === null) {
        return;
      }
      event.preventDefault();
      event.stopPropagation();
      drop.announce(t("introspect.looking_up", { url }));
      introspect.mutate(url, {
        onSuccess: (result) => drop.dropUrlOnSlot(slot, result),
        onError: (error) => drop.announce(errorMessage(error) ?? t("introspect.failed")),
      });
    },
  };
}
