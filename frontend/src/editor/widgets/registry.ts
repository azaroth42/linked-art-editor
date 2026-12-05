/**
 * The widget registry: UI Profile `widget` names (`profiles/ui/_schema.json`) → components.
 * `ProfileRenderer` resolves every slot through it.
 */
import type { ComponentType } from "react";

import type { ProfileSlot } from "../../api/hooks/editing.ts";
import { ClassificationCards } from "../ClassificationCards.tsx";
import { DigitalObjectWidget } from "../../widgets/DigitalObjectWidget.tsx";
import { DimensionWidget } from "../../widgets/DimensionWidget.tsx";
import { EdtfWidget } from "../../widgets/EdtfWidget.tsx";
import { EntityRefAutocomplete } from "../../widgets/EntityRefAutocomplete.tsx";
import { EventWidget } from "../../widgets/EventWidget.tsx";
import { ExhibitionWidget } from "../../widgets/ExhibitionWidget.tsx";
import type { WidgetProps } from "../../widgets/environment.ts";
import { IdentifierWidget } from "../../widgets/IdentifierWidget.tsx";
import { LanguagesWidget } from "../../widgets/LanguagesWidget.tsx";
import { LangTextWidget } from "../../widgets/LangTextWidget.tsx";
import { ProductionWidget } from "../../widgets/ProductionWidget.tsx";
import { ProfessionalActivityWidget } from "../../widgets/ProfessionalActivityWidget.tsx";
import { ProvenanceWidget } from "../../widgets/ProvenanceWidget.tsx";
import { PublicationWidget } from "../../widgets/PublicationWidget.tsx";
import { StatementWidget } from "../../widgets/StatementWidget.tsx";
import { TextWidget } from "../../widgets/TextWidget.tsx";
import { TypicalMemberWidget } from "../../widgets/TypicalMemberWidget.tsx";
import { WktMapEditor } from "../../widgets/WktMapEditor.tsx";

export type WidgetName = ProfileSlot["widget"];

/** Every widget name of the profile schema and its component. */
export const WIDGETS: Record<WidgetName, ComponentType<WidgetProps>> = {
  text: TextWidget,
  langtext: LangTextWidget,
  edtf: EdtfWidget,
  entity_ref: EntityRefAutocomplete,
  classification: ClassificationCards,
  dimension: DimensionWidget,
  identifier: IdentifierWidget,
  statement: StatementWidget,
  wkt: WktMapEditor,
  production: ProductionWidget,
  event: EventWidget,
  digital_object: DigitalObjectWidget,
  publication: PublicationWidget,
  language: LanguagesWidget,
  provenance: ProvenanceWidget,
  exhibition: ExhibitionWidget,
  professional_activity: ProfessionalActivityWidget,
  typical_member: TypicalMemberWidget,
};

/** The component for a slot's widget. */
export function widgetFor(name: WidgetName): ComponentType<WidgetProps> {
  return WIDGETS[name];
}
