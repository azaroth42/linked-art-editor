# ADR-0046: Draft validate builds the publish bundle; publish requires the validated draft state

**Status:** Accepted · **Date:** 2026-12-03 · **Decided by:** Rob Sanderson (owner-questions A6 and A8, 2026-12-02; issue #214); details by the contract `docs/contracts/1.10b-validate-publish-parity.md` (Claude Opus 5.5) · **Recorded by:** Claude

## Context
Contract 1.10 left two gaps between the draft validate endpoint and publish (`docs/questions.md`, Step 1.10 items 1 and 2; ADR-0033, Consequences).

1. `POST /api/records/{id}/draft/validate` validated the draft alone. Publish validates the bundle as it will be after the commit: aliases resolved (ADR-0030), references to merged records resolved (ADR-0045), a bundle member's class taken from its draft (ADR-0033 item 4), inline metatypes of every member counted (ADR-0040). A draft validate accepted could be refused at publish (422 `LAE-PUB-003`).
2. Warnings are accepted by `(record, code, path)`. Publish compared the draft with the snapshot it took itself, not with the one the editor had validated, so after an edit a different warning at the same position was accepted without anyone seeing it. The editor also kept the ticks across a re-check.

## Decision
1. **One shared check.** `lae.publish.service.check_bundle` (today's collect followed by today's validate) is the only way either endpoint obtains a bundle and its diagnostics. For one state of the drafts and the database, validate and publish therefore report the same members and, per member, the same diagnostics in the same order. The validate answer keeps `items` and `ok` for the record itself and adds `stubs` (every other member's diagnostics) and `draft_states`.
2. **The draft state is a list of `(record_id, draft_epoch, last_update_id)`, one per bundle member.** `last_update_id` names a draft's content within an epoch (ADR-0027 item 5), so the list names the content of the whole bundle. It is plain JSON in the body, not an opaque or signed token and not a header: a bundle has several drafts, and the client only copies it back.
3. **Publish requires it.** `draft_states` missing or null is 428 `LAE-PUB-008`, checked right after the permission check, for HTTP and in-process callers alike (the service parameter has no default). The only callers today are the editor and the tests; later batch and import paths call `check_bundle` first.
4. **Exact match, then the existing lock chain.** After its own collect and before answering about violations or warnings, publish requires its snapshots to equal `draft_states` exactly (same members, same epoch and `last_update_id` each; a duplicate never matches), else 409 `LAE-PUB-004` naming the smallest differing record. Inside the write transaction the existing `draft_unchanged` check under the record and draft row locks (contract 1.10 item 7) ties the committed drafts to those snapshots. No new lock and no retry.
5. **The editor checks again by itself on `LAE-PUB-004`**, clears every tick on each new validate answer, and publishes only on a new press of Publish.

## Alternatives considered
- **Compare the caller's state only inside the write transaction** (instead of publish's own snapshot): equivalent once item 4 holds, but the diagnostics answered before the transaction (`LAE-PUB-002`, `-003`) would then belong to a state the caller had not seen.
- **Require the state only when warnings are accepted.** Smaller change for API clients, but publish would still commit content the reviewer had not seen (the diff and the diagnostics belong to the validated state); the owner asked for a required precondition.
- **A single opaque digest** (hash of the states or of the validated documents). Equally strict, harder to debug and to name in an error; the list says which record moved.
- **`If-Match` on the publish request.** The record's entity tag names the published version, not the draft, and one header cannot name several drafts.
- **Pinning the validated warnings too** (a digest of `(record, code, path, params)` compared at publish). Would also cover changes in other records between validate and publish (item 10 of the contract); not asked for, left as `docs/questions.md` Issue #214 item 1.
- **A separate copy of collect in the validate endpoint.** Exactly the drift this ADR removes.

## Consequences
- Validate costs what publish's read phase costs: one snapshot per bundle member and the alias, merge and facts queries; acceptable because it runs on demand, never per keystroke.
- Every publish needs a validate first. A busy room (a co-editor typing) can make the editor check again more than once before a publish goes through; nothing is ever published that the publisher did not see checked.
- Validate of a deleted or merged record answers 409 `LAE-PUB-005` instead of 404 `LAE-VALID-002`; a bundle member without a draft answers 409 `LAE-PUB-001` at validate, as at publish.
- Facts about other records, and the semantic diff shown in the dialog, are not pinned by the state (`docs/questions.md`, Issue #214 items 1 and 3).
- Closes the known gap in ADR-0033's Consequences and `docs/questions.md` Step 1.10 items 1 and 2.
