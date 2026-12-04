/**
 * What an Entity Workbench item carries when it is dragged or linked (spec §6.4): a reference
 * `{id, type, _label, classified_as}` to a record, with its primary classification. A native
 * HTML5 drag carries it as {@link REF_MIME} JSON, plus the bare URI as `text/uri-list` (and
 * `text/plain`) for other tabs and applications.
 */

/** The custom MIME type of a dragged reference. */
export const REF_MIME = "application/x-linked-art-ref+json";

/** A reference the workbench offers. */
export interface RefPayload {
  /** The record's URI. */
  id: string;
  /** Its class, e.g. `Person`. */
  type: string;
  /** Its label in the UI language, as shown. */
  _label: string;
  /** Its primary classification (`{id}` references), if known. */
  classified_as?: { id: string; type?: string; _label?: string }[];
}

/** A workbench item: the payload and, for a record of this installation, its editor id. */
export interface WorkbenchEntity extends RefPayload {
  /** The record id (`/edit/{recordId}`), or `null` for a record elsewhere. */
  recordId: string | null;
}

function isClassification(value: unknown): value is { id: string } {
  return (
    typeof value === "object" &&
    value !== null &&
    typeof (value as { id?: unknown }).id === "string"
  );
}

/** `value` as a payload, or `null` if it is not one (an unknown drag, a stale localStorage). */
export function readPayload(value: unknown): RefPayload | null {
  if (typeof value !== "object" || value === null) {
    return null;
  }
  const object = value as Record<string, unknown>;
  if (typeof object.id !== "string" || object.id === "" || typeof object.type !== "string") {
    return null;
  }
  const payload: RefPayload = {
    id: object.id,
    type: object.type,
    _label: typeof object._label === "string" ? object._label : object.id,
  };
  if (Array.isArray(object.classified_as)) {
    payload.classified_as = object.classified_as.filter(isClassification).map(({ id }) => ({ id }));
  }
  return payload;
}

/** `value` as a workbench item, or `null`. */
export function readEntity(value: unknown): WorkbenchEntity | null {
  const payload = readPayload(value);
  if (payload === null) {
    return null;
  }
  const recordId = (value as { recordId?: unknown }).recordId;
  return { ...payload, recordId: typeof recordId === "string" ? recordId : null };
}

/** Just the payload of a workbench item (what a drag carries). */
export function payloadOf(entity: RefPayload): RefPayload {
  const payload: RefPayload = { id: entity.id, type: entity.type, _label: entity._label };
  if (entity.classified_as !== undefined && entity.classified_as.length > 0) {
    payload.classified_as = entity.classified_as;
  }
  return payload;
}

/** Put `payload` on a native drag: the JSON, `text/uri-list` and `text/plain`. */
export function writeDragData(data: DataTransfer, payload: RefPayload): void {
  data.setData(REF_MIME, JSON.stringify(payloadOf(payload)));
  data.setData("text/uri-list", payload.id);
  data.setData("text/plain", payload.id);
  data.effectAllowed = "copyLink";
}

/** Whether a native drag may carry a payload (its data is readable only on drop). */
export function carriesPayload(data: DataTransfer | null): boolean {
  return data !== null && Array.from(data.types).includes(REF_MIME);
}

/** The payload of a native drop, or `null`. */
export function readDragData(data: DataTransfer | null): RefPayload | null {
  if (data === null) {
    return null;
  }
  const text = data.getData(REF_MIME);
  if (text === "") {
    return null;
  }
  try {
    return readPayload(JSON.parse(text));
  } catch {
    return null;
  }
}

/**
 * The workbench item of a record open in the editor: its URI, class, root `_label` and first
 * `classified_as`.
 */
export function entityFromRecord(
  recordId: string,
  jsonld: Record<string, unknown>,
): WorkbenchEntity | null {
  const payload = readPayload({
    id: jsonld.id,
    type: jsonld.type,
    _label: jsonld._label,
  });
  if (payload === null) {
    return null;
  }
  const classified = Array.isArray(jsonld.classified_as)
    ? jsonld.classified_as.find(isClassification)
    : undefined;
  return {
    ...payload,
    ...(classified === undefined ? {} : { classified_as: [{ id: classified.id }] }),
    recordId,
  };
}
