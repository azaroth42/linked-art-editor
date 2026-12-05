import { ActivityListWidget } from "./ActivityListWidget.tsx";
import { PUBLICATION_KIND } from "./activityKinds.ts";
import type { WidgetProps } from "./environment.ts";

/**
 * `publication` (issue #204): the activities a text is `used_for` (`used_for[Activity]`), above
 * all its publication: an `Activity` classified as Publishing (aat:300054686) carried out by the
 * publisher, with a date and a place, as the linked.art Document page models it. Each activity
 * has its publisher (or other agents), date (EDTF), place and type. "Add publication" adds an
 * activity already typed Publishing, in one write and one undo step; "Add other activity" adds
 * an untyped one (an editing, a translation). {@link ActivityListWidget} does the work.
 */
export function PublicationWidget(props: WidgetProps) {
  return <ActivityListWidget {...props} kind={PUBLICATION_KIND} />;
}
