import { useTranslation } from "react-i18next";

import type { ProfileSlot } from "../api/hooks/editing.ts";
import type { YMap } from "../crdt/paths.ts";
import { type EventField, eventSubSlots } from "./events.ts";
import { EventSubFields } from "./EventSubFields.tsx";
import { useWidgetEnv } from "./environment.ts";
import { MonetaryAmountField } from "./MonetaryAmountField.tsx";
import { isPartClass, PART_FIELDS } from "./provenance.ts";
import { ENTRY, HELP, SMALL_BUTTON } from "./styles.ts";

interface ProvenancePartEntryProps {
  /** The `provenance` slot (`part`). */
  slot: ProfileSlot;
  /** The part's map. */
  entry: YMap;
  /** The part's class (its `type`). */
  type: string;
  /** Its accessible name, e.g. "Acquisition 1". */
  name: string;
  /** The Value Set of the parts' type (`vocab:provenance_part_types`), or `null`. */
  typeValueSet: string | null;
  /** The path of the parts' `classified_as` from the record root. */
  typePath: string;
  onRemove: () => void;
}

/**
 * One part of a provenance event ({@link ProvenanceWidget}): an acquisition's object, from and
 * to, agent and type; a payment's amount and currency, payer, payee and type; a transfer of
 * custody's object, from and to, agent and type (`provenance.ts`). Any other part (a right
 * acquisition, a move, a promise) is named by its class and kept as it is; it can be removed.
 */
export function ProvenancePartEntry({
  slot,
  entry,
  type,
  name,
  typeValueSet,
  typePath,
  onRemove,
}: ProvenancePartEntryProps) {
  const { t } = useTranslation("editor");
  const env = useWidgetEnv();
  const label = (field: EventField) => t(`widgets.event.${field}`, { name });
  return (
    <div className={ENTRY} data-testid="provenance-part" role="group" aria-label={name}>
      <p className="font-semibold text-slate-900">{name}</p>
      {type === "Payment" && <MonetaryAmountField payment={entry} name={name} />}
      {isPartClass(type) ? (
        <EventSubFields
          slots={eventSubSlots(slot, "", PART_FIELDS[type], label, typeValueSet)}
          base={entry}
          typePath={typePath}
        />
      ) : (
        <p className={HELP}>{t("widgets.provenance.other_part")}</p>
      )}
      <div>
        <button type="button" className={SMALL_BUTTON} disabled={env.disabled} onClick={onRemove}>
          {t("widgets.remove", { name })}
        </button>
      </div>
    </div>
  );
}
