# Storage flow implementation readiness

EGM stage 9 · 2026-12-18 · original plan lines 16–92 · baseline 46e1a0d. Three isolated reviewers read the plan, the Mole recheck and ADR 0001. The readiness and codebase reviewers also read implementation-readiness-standard. This is a planning review. No reviewer tested app behavior.

| Reviewer | Finding | Resolution in the revised plan |
|---|---|---|
| implementation_readiness | Blocker, T3. A root check cannot pin files added after preview. | Separate tool actions from file authorization. Compare the complete preflight before launching and keep unsupported commands out. Use the owner's scope only with explicit tool consent. |
| implementation_readiness | Blocker, T1. Recent-cache exception and partial deletion lacked limits. | Specify storage formats, full membership and changed-root rules. Require actual temporary profile evidence and a truthful partial outcome. |
| implementation_readiness | Major, T2, T4–6. Eligibility, event identity, handoff and PR ownership were unclear. | Require per-rule evidence or an explicit exclusion, event-level deferral and one owner for generated types. |
| codebase_details | Blocker, T4. Existing Git policy rejects agent folders. A primary checkout can pass status tests. | Never widen the generic reader. Require a separate, explicit aggregate check against connected Git metadata. Exclude primary rows before classification. |
| codebase_details | Blocker, T1. File.read enforces seven days and the old audit marks a single deletion applied. | Add separate store handling to the authenticated action. Record incomplete execution and residual files separately. |
| codebase_details | Major, T3–T6. uv and pnpm preview occupancy or path, UI requires paired samples. | Dedicated command and proposal contracts, distinct scope and UI tests. |
| style | Major, T1, T6. Distinguish old behavior from planned allowances and settle responsibility for docs. | Mark the age change explicitly, separate new and existing paths, assign T6 to the integrator. |
| style | Nit, T4–5. Clarify the subject and deferral. | Name the worktree and scope deferral to the event. |

The first pass found blockers. The author revised the contracts below in the plan before ticket creation. Runtime verification remains attached to the individual tickets. The readiness and codebase reviewers independently rechecked the revised plan before ticket creation and found the T1, T3 and T4 blockers resolved. See [integration checks](RESULTS.md) for the implementation review and its fixes.
