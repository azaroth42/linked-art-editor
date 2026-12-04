/**
 * What the `production` widget edits (issue #236): one `Production` (`produced_by`) or
 * `Creation` (`created_by`) whose contributors are its `part`s, each of the same class, with a
 * role (`classified_as`), the people or groups who carried it out (`carried_out_by`), an "after"
 * qualifier (`influenced_by`) and an attribution statement (`referred_to_by`).
 *
 * Every contributor is written as a part, even a single one with no role (owner decision
 * 2026-12-03, `docs/pattern-ranking.md`). The shape the Creator slot wrote before, agents
 * directly on the activity (`produced_by.carried_out_by`), is read as one contributor per agent
 * after the parts; the first edit of the contributors moves those agents into parts, in the same
 * transaction as the edit (one undo step, {@link editContributors}). Until then the record is not
 * changed.
 */
import * as Y from "yjs";

import {
  addNode,
  getPath,
  listEntries,
  moveEntry,
  removeEntry,
  removeValue,
  valueToJson,
  type YMap,
} from "../crdt/paths.ts";
import { formatSegment, parsePath } from "../crdt/pathSyntax.ts";
import type { JsonObject } from "../crdt/rules.ts";
import { eventClass } from "./events.ts";

const AAT = "http://vocab.getty.edu/aat/";

/** The statement type of a new attribution statement on a contributor: Creator Description. */
export const CREATOR_DESCRIPTION = `${AAT}300435446`;

/** The statement type of a new statement on the whole activity: Production Statement. */
export const PRODUCTION_STATEMENT = `${AAT}300435436`;

/** The people or groups of a contributor, and of an "after" qualifier. */
export const AGENT_CLASSES = ["Person", "Group"];

/** One contributor as the widget lists it. */
export type Contributor =
  /** A `part` of the activity, by entry key. */
  | { kind: "part"; key: string; entry: YMap }
  /**
   * An agent directly on the activity (the old shape), by its `carried_out_by` entry key
   * (`null`: the property holds one reference object), with the reference's JSON.
   */
  | { kind: "agent"; key: string | null; reference: JsonObject };

/** Where the activity is: the slot path from `base`, and the transaction origin of edits. */
export interface ActivityOptions {
  base: YMap | null;
  origin: object;
}

/** The class of the activity, and of its parts: `Creation` for `created_by`, else `Production`. */
export function activityClass(path: string): string {
  return eventClass(path) === "Creation" ? "Creation" : "Production";
}

/**
 * The path the contributors' roles are bound at (`profiles/vocab/production_roles.yaml`): the
 * slot path with the activity's class, then `part[<class>].classified_as`, e.g.
 * `produced_by[Production].part[Production].classified_as`. The class filters let the shapes
 * generator resolve `part` on an activity.
 */
export function rolePath(path: string): string {
  const cls = activityClass(path);
  const segments = parsePath(path);
  const typed = segments.map((segment, index) =>
    index === segments.length - 1 && segment.typeFilter === null
      ? { ...segment, typeFilter: cls }
      : segment,
  );
  return `${typed.map(formatSegment).join(".")}.part[${cls}].classified_as`;
}

/** The agents directly on the activity (the old shape), with their entry keys. */
function directAgents(
  doc: Y.Doc,
  path: string,
  base: YMap | null,
): { key: string | null; reference: JsonObject }[] {
  const agentsPath = `${path}.carried_out_by`;
  const entries = listEntries(doc, agentsPath, { base });
  if (entries.length > 0) {
    return entries.map(([key, map]) => ({ key, reference: valueToJson(map) as JsonObject }));
  }
  const single = getPath(doc, agentsPath, { base })[0];
  return single instanceof Y.Map
    ? [{ key: null, reference: valueToJson(single) as JsonObject }]
    : [];
}

/**
 * The contributors in the order the widget shows them, from what the activity holds: its `part`
 * entries, then its agents (the old shape): the `carried_out_by` entries, or, when the property
 * holds one reference object, `agentValues` (the JSON `carried_out_by` addresses).
 */
export function contributorsOf(
  parts: readonly [string, YMap][],
  agentEntries: readonly [string, YMap][],
  agentValues: readonly unknown[],
): Contributor[] {
  const agents: Contributor[] =
    agentEntries.length > 0
      ? agentEntries.map(([key, map]) => ({
          kind: "agent",
          key,
          reference: valueToJson(map) as JsonObject,
        }))
      : agentValues
          .filter((value): value is JsonObject => typeof value === "object" && value !== null)
          .map((reference) => ({ kind: "agent", key: null, reference }));
  return [...parts.map(([key, entry]): Contributor => ({ kind: "part", key, entry })), ...agents];
}

/** The contributors of the activity at `path` ({@link contributorsOf}). */
export function readContributors(doc: Y.Doc, path: string, base: YMap | null): Contributor[] {
  const agentsPath = `${path}.carried_out_by`;
  return contributorsOf(
    listEntries(doc, `${path}.part`, { base }),
    listEntries(doc, agentsPath, { base }),
    getPath(doc, agentsPath, { base }).map(valueToJson),
  );
}

/** A replacement for the part an old-shape agent becomes: the agent's key and the whole part. */
export interface AgentEdit {
  key: string | null;
  part: JsonObject;
}

/**
 * Move every agent directly on the activity into a part of its own (`{type, carried_out_by:
 * [agent]}`) after the existing parts, in agent order, and remove it from the activity. With
 * `replace`, that agent's part is `replace.part` instead (the agent as the user has just edited
 * it). One transaction; a no-op when there is no such agent.
 */
export function moveAgentsIntoParts(
  doc: Y.Doc,
  path: string,
  { base, origin }: ActivityOptions,
  replace: AgentEdit | null = null,
): void {
  const cls = activityClass(path);
  const agents = directAgents(doc, path, base);
  if (agents.length === 0) {
    return;
  }
  doc.transact(() => {
    for (const { key, reference } of agents) {
      const part =
        replace !== null && replace.key === key
          ? { ...replace.part, type: cls }
          : { type: cls, carried_out_by: [reference] };
      addNode(doc, `${path}.part`, part, { base, origin });
      if (key === null) {
        removeValue(doc, `${path}.carried_out_by`, { base, origin });
      } else {
        removeEntry(doc, `${path}.carried_out_by`, key, { base, origin });
      }
    }
  }, origin);
}

/**
 * Run `edit` on the contributors as one transaction (one undo step): first the old-shape agents
 * become parts ({@link moveAgentsIntoParts}), then `edit` gets the entry keys of every part in
 * the order the widget showed the contributors.
 */
export function editContributors<T>(
  doc: Y.Doc,
  path: string,
  options: ActivityOptions,
  edit: (partKeys: string[]) => T,
  replace: AgentEdit | null = null,
): T {
  return doc.transact(() => {
    moveAgentsIntoParts(doc, path, options, replace);
    const keys = listEntries(doc, `${path}.part`, { base: options.base }).map(([key]) => key);
    return edit(keys);
  }, options.origin);
}

/** Add an empty contributor (a part with no role) after the others; returns its entry key. */
export function addContributor(doc: Y.Doc, path: string, options: ActivityOptions): string {
  return editContributors(doc, path, options, () =>
    addNode(doc, `${path}.part`, { type: activityClass(path) }, options),
  );
}

/** Remove the contributor at `index` of {@link readContributors}. */
export function removeContributor(
  doc: Y.Doc,
  path: string,
  index: number,
  options: ActivityOptions,
): void {
  editContributors(doc, path, options, (keys) => {
    const key = keys[index];
    if (key !== undefined) {
      removeEntry(doc, `${path}.part`, key, options);
    }
  });
}

/** Move the contributor at `index` one place up (`-1`) or down (`1`). */
export function moveContributor(
  doc: Y.Doc,
  path: string,
  index: number,
  step: -1 | 1,
  options: ActivityOptions,
): void {
  editContributors(doc, path, options, (keys) => {
    const key = keys[index];
    const target = index + step;
    if (key === undefined || target < 0 || target >= keys.length) {
      return;
    }
    // Up: before the previous one. Down: before the one after the next (or to the end).
    const before = step === -1 ? keys[target] : (keys[target + 1] ?? null);
    moveEntry(doc, `${path}.part`, key, before ?? null, options);
  });
}

/**
 * Replace the old-shape agent `edit.key` with `edit.part`, moving the other agents into parts
 * as well: what an edit made on an old-shape contributor writes.
 */
export function editAgent(doc: Y.Doc, path: string, edit: AgentEdit, options: ActivityOptions) {
  editContributors(doc, path, options, () => undefined, edit);
}

/** The reference to an agent that {@link addAgentContributor} writes (`_label` when given). */
export interface AgentReference {
  id: string;
  type: string;
  label?: string | null;
}

/** The `id`s of the references among `values` (as {@link getPath} returns them). */
function referenceIds(values: readonly unknown[]): string[] {
  return values.flatMap((value) => {
    const json = valueToJson(value);
    if (typeof json !== "object" || json === null) {
      return [];
    }
    const id = (json as JsonObject).id;
    return typeof id === "string" ? [id] : [];
  });
}

/** Whether a contributor (a part, or an old-shape agent) is already carried out by `agentId`. */
export function hasContributorAgent(
  doc: Y.Doc,
  path: string,
  agentId: string,
  base: YMap | null,
): boolean {
  return readContributors(doc, path, base).some((contributor) =>
    contributor.kind === "part"
      ? referenceIds(getPath(doc, "carried_out_by", { base: contributor.entry })).includes(agentId)
      : contributor.reference.id === agentId,
  );
}

/**
 * Add a contributor carried out by `agent` (a part with no role) after the others, as "Add"
 * then picking the agent would, in one undo step that also moves the old-shape agents into parts
 * ({@link editContributors}). Keyed by the agent's URI: when a contributor already has that
 * agent nothing is written and `null` is returned; else the new part's entry key.
 */
export function addAgentContributor(
  doc: Y.Doc,
  path: string,
  agent: AgentReference,
  options: ActivityOptions,
): string | null {
  if (hasContributorAgent(doc, path, agent.id, options.base)) {
    return null;
  }
  const reference: JsonObject = { id: agent.id, type: agent.type };
  if (agent.label !== undefined && agent.label !== null && agent.label !== "") {
    reference._label = agent.label;
  }
  const part = { type: activityClass(path), carried_out_by: [reference] };
  return editContributors(doc, path, options, () => addNode(doc, `${path}.part`, part, options));
}
