# ADR-0083: Agents come in through one door, and every call is recorded before it runs

**Status:** Proposed · **Date:** 2026-12-24 · **Decided by:** the contract `docs/contracts/3.4-agent-identities.md` (Claude Opus 5.6) for Step 3.4, issue #61; waits for the owner (owner-questions B57) · **Recorded by:** Claude

## Context
Phase 3 lets AI agents edit drafts and propose merges. The guide asks for service accounts, an append-only audit log, quotas and a pause button, all placed around the MCP tools. Three facts of the present code matter:

- A token works on every REST route and room socket its permissions allow. An agent's token would go around anything that sits only on MCP tools.
- A process can die at any moment. A log row written after a call misses exactly the calls one most wants to see.
- The settings store answers a value it cannot read with the default. For "agents paused" that default is "no".

## Decision
Exact rules: contract 3.4.

1. **An agent's token works only at `/mcp`.** Elsewhere: 403, or a closed socket, and a row in the log.
2. **An agent has exactly one tier.** Any other set of roles gives it no permission at all.
3. **A `started` row is committed before a call runs, a `finished` row after it.** If the first cannot be written, the call does not run. A start without an end shows as "outcome unknown".
4. **Check and record are one transaction under a lock per agent**, with the database's clock. Limits cannot be overshot by parallel calls. LLM calls reserve their largest possible use first.
5. **The breaker trips by itself** for a runaway, failing or misused agent, and for unmerged merges. Only a person resets it.
6. **Stopping needs less than starting:** Editors may pause, System Admins resume.
7. **Whatever cannot be read counts as closed.**
8. **The person an agent acts for is never taken from the agent's own words.**

## Alternatives
- **One row per call, written afterwards** (the guide). Half the rows, but no trace of a call whose process died, and nothing for parallel calls to count.
- **Counters in memory or in a table of their own.** Faster (counting a day costs 2.3 ms at 10,000 calls), but a second truth beside the log, and memory is lost at a restart.
- **Audit in every REST route for agents.** Many places to keep right for ever, instead of one door.
- **A hash chain over the log.** Someone who can disable the triggers can also compute the chain again. A database role without ownership is the real protection (B32).
- **Deleting old rows after a time.** Not needed at the expected size (under 1 GB a year), and an append-only log with a delete path is weaker.

## Consequences
- About 3 ms and two short transactions more per call; 1.2 KB of log per call.
- One agent's calls are admitted one after the other. That is a limit of several hundred a second, far above any quota.
- An agent cannot use the REST API even where that would be harmless. What it needs becomes a tool.
- An AI client that uses a person's own token at `/mcp` is limited, recorded and paused like an agent. A script that uses such a token on the REST API is not: it is the person.
- A job (contract 3.7) takes at most four fifths of its agent's calls per minute, so the agent can still ask about it, and the job's waiting for a limit or a pause is not written as a denial.
- The log has no foreign key to `users`, like `admin_audit_log`: its rows outlive the user.
- A false trip stops an agent until somebody looks. That is the intended side to fail on.
