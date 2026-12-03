import type * as Y from "yjs";

import type { UiProfile, VocabBundle } from "../api/hooks/editing.ts";
import { WidgetEnvContext } from "../widgets/environment.ts";
import { useProfileWidgetEnv } from "./profileSlots.ts";
import { ProfileSectionView } from "./ProfileSectionView.tsx";
import { type SlotFocus, SlotFocusContext } from "./slotFocus.ts";

interface ProfileRendererProps {
  profile: UiProfile;
  doc: Y.Doc;
  /** `RecordSession.localOrigin`: every write carries it so that undo tracks it. */
  origin: object;
  disabled: boolean;
  bundle: VocabBundle | null;
  /** Labels transcluded on the loaded record's references, by URI. */
  refLabels: ReadonlyMap<string, string>;
  /** The slot a diagnostic asked to focus, if any (`slotFocus.ts`). */
  focus?: SlotFocus;
  /** The record classes that have a UI Profile; `null` while unknown (no "Create new …"). */
  profileClasses?: ReadonlySet<string> | null;
}

const NO_FOCUS: SlotFocus = { request: null, done: () => undefined };

/**
 * The editing form of a UI Profile (spec §6.1): its `sections` in order, each with its `slots`,
 * every slot drawn by the component the widget registry names for its `widget`. The widgets
 * share the document, the local origin and the Value Set bundle through `WidgetEnvContext`
 * (`useProfileWidgetEnv`; the Grid view draws single slots in the same environment, and lists
 * the profile's slots with `slotsFor` of `profileSlots.ts`).
 */
export function ProfileRenderer({
  profile,
  doc,
  origin,
  disabled,
  bundle,
  refLabels,
  focus = NO_FOCUS,
  profileClasses = null,
}: ProfileRendererProps) {
  const env = useProfileWidgetEnv({
    profile,
    doc,
    origin,
    disabled,
    bundle,
    refLabels,
    profileClasses,
  });
  return (
    <WidgetEnvContext.Provider value={env}>
      <SlotFocusContext.Provider value={focus}>
        <div className="flex w-full max-w-4xl flex-col gap-8" data-testid="profile-form">
          {profile.sections.map((section) => (
            <ProfileSectionView key={section.id} section={section} />
          ))}
        </div>
      </SlotFocusContext.Provider>
    </WidgetEnvContext.Provider>
  );
}
