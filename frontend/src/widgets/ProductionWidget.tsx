import type { WidgetProps } from "./environment.ts";
import { PRODUCTION_FIELDS } from "./events.ts";
import { EventWidget } from "./EventWidget.tsx";
import { PRODUCTION_NODE } from "./vocab.ts";

/**
 * `production`: a `Production` (`produced_by`, single) or several (`produced_by.part[Production]`):
 * who carried it out (Person or Group references), when (EDTF), and where (Place references).
 * The {@link EventWidget} with those three fields; its other properties (`technique`,
 * `classified_as`) stay in the record untouched.
 */
export function ProductionWidget(props: WidgetProps) {
  return <EventWidget {...props} only={PRODUCTION_FIELDS} nodeClass={PRODUCTION_NODE.type} />;
}
