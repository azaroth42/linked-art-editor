import { ActivityListWidget } from "./ActivityListWidget.tsx";
import { PROFESSIONAL_ACTIVITY_KIND } from "./activityKinds.ts";
import type { WidgetProps } from "./environment.ts";

/**
 * `professional_activity` (issues #199, #200; `docs/pattern-ranking.md` Wave 3 item 12): the
 * activities a person or group `carried_out` (`carried_out[Activity]`), above all their
 * professional activity: an `Activity` classified as Professional Activities (aat:300393177),
 * with when and where they were active and, optionally, a more specific type (Painter), as the
 * linked.art Actors page ("Active Dates") models it and LUX and YUAG write it. "Add professional
 * activity" adds an activity already typed, in one write and one undo step; "Add other activity"
 * adds an untyped one, which also has who else carried it out. {@link ActivityListWidget} does
 * the work.
 */
export function ProfessionalActivityWidget(props: WidgetProps) {
  return <ActivityListWidget {...props} kind={PROFESSIONAL_ACTIVITY_KIND} />;
}
