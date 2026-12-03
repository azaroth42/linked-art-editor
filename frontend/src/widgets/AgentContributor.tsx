import { type ReactNode, useEffect, useMemo } from "react";

import { hydrate } from "../crdt/hydrate.ts";
import { valueToJson, type YMap } from "../crdt/paths.ts";
import { recordMap } from "../crdt/project.ts";
import type { JsonObject } from "../crdt/rules.ts";
import { useWidgetEnv, type WidgetEnv, WidgetEnvContext } from "./environment.ts";
import { activityClass, editAgent } from "./production.ts";

/** The origin of the writes made to a scratch part (nothing tracks them). */
const SCRATCH_ORIGIN = { scratch: "agent-contributor" };

interface AgentContributorProps {
  /** The `production` slot's path and base (where the activity is). */
  path: string;
  base: YMap | null;
  /** The agent's `carried_out_by` entry key on the activity (`null`: a single reference). */
  agentKey: string | null;
  /** The agent's reference JSON. */
  reference: JsonObject;
  /** The contributor's fields, drawn on the root of the scratch part (`base` `null`). */
  children: ReactNode;
}

/**
 * An old-shape contributor: an agent directly on the activity (`produced_by.carried_out_by`, as
 * the Creator slot wrote it before issue #236). Its fields edit a scratch document whose root is
 * the part the agent would be (`{type, carried_out_by: [agent]}`), so the record is not changed
 * while the user only looks. The first change made there is written to the record as one
 * transaction ({@link editAgent}): every old-shape agent becomes a part, this one with the
 * change. That is one undo step, and the contributor is then an ordinary part.
 */
export function AgentContributor({
  path,
  base,
  agentKey,
  reference,
  children,
}: AgentContributorProps) {
  const env = useWidgetEnv();
  const recordUri = recordMap(env.doc).get("id");
  const cls = activityClass(path);
  const serialized = JSON.stringify(reference);
  const scratch = useMemo(
    () =>
      hydrate({
        id: recordUri,
        type: cls,
        carried_out_by: [JSON.parse(serialized) as JsonObject],
      }),
    [recordUri, cls, serialized],
  );

  useEffect(() => {
    const onUpdate = () => {
      // The root's `id` is the record URI (so nodes minted in the scratch are this record's);
      // the part gets its own when it is added.
      const part = valueToJson(recordMap(scratch)) as JsonObject;
      delete part.id;
      editAgent(env.doc, path, { key: agentKey, part }, { base, origin: env.origin });
    };
    scratch.on("update", onUpdate);
    return () => {
      scratch.off("update", onUpdate);
    };
  }, [scratch, env.doc, env.origin, path, base, agentKey]);

  const scratchEnv = useMemo<WidgetEnv>(
    () => ({ ...env, doc: scratch, origin: SCRATCH_ORIGIN }),
    [env, scratch],
  );
  return <WidgetEnvContext.Provider value={scratchEnv}>{children}</WidgetEnvContext.Provider>;
}
