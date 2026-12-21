# M1 · Authority, recovery and evidence

See [routes](routes.md) and [contracts](contracts/README.md). Local and research describe resources. Both use the same modes, decision rules and zero-cost ceiling.

## Operation registry

Both clients send commands to one service. The executor alone dispatches the handler in column two. Each row represents one authorized operation.

* **Auto** allows a validated request inside project limits.
* **Grant** requires an explicit user decision on the displayed scope. Without it, wait. Rejection pauses the proposal.
* **Bound** requires the specified parent decision and the same scope. The service records the child effect separately.
* **Preview** applies to every row in dry-run. Read supplied context, prepare a plan and write preview audit data only. Disable dispatch, online requests, model calls, index refresh, grants and external writes. Use the same input checks and show unresolved requirements.

| Action | Registered handler | CLI supervised | Streamlit supervised | Required boundary |
|---|---|---|---|---|
| catalog.search | catalog.rank | Auto | Auto | Public metadata, limited query, record origin. Use frozen candidates in experiments |
| dataset.select | study.select | Grant | Grant | Show dataset, mapping, groups, design, reference, methods, resource forecast and proposed downstream actions |
| inputs.acquire | acquisition.fetch | Bound | Bound | Selected study, pinned source identities and checks, preflight passes |
| pipeline.run | pipeline.launch | Bound | Bound | Selected plan, verified files and config. Explicit repeat after cohort mismatch |
| cohort.revise | study.revise | Grant | Grant | Show every exclusion or addition, pairing effects and resulting groups. Validate again |
| qc.review | qc.summarize | Auto | Auto | Supplied reports only. Preserve originals |
| de.compute | statistics.fit | Bound | Bound | Approved cohort and analysis, exact membership and supported design |
| de.import | statistics.read | Auto | Auto | Supplied local table, retain source and limitations |
| method.choose | study.choose | Grant | Grant | Only eligible ORA or GSEA, with criteria and annotation versions visible |
| enrichment.run | enrichment.calculate | Bound | Bound | Confirmed method, matching table, background or ranking, approved settings |
| report.render | reporting.build | Auto | Auto | New project outputs, validated sources and explicit gaps |
| incident.diagnose | diagnosis.classify | Auto | Auto | Sanitized status and logs, no shell |
| recovery.retry | recovery.submit | Bound | Bound | Original authorized operation, registered technical fix and reserved retry. Delegate actual pipeline launch to pipeline.launch |
| knowledge.lookup | knowledge.retrieve | Auto | Auto | Allowed local snapshot, optional public lookup on gaps in live use only |
| knowledge.refresh | knowledge.rebuild | Grant | Grant | Explicit versioned refresh request. Publish by snapshot switch |
| analysis.revise | study.amend | Grant | Grant | Tool, design, thresholds, reference, contrast or methodology change |
| resources.raise | limits.change | Grant | Grant | Show old and proposed ceiling. Enforce physical capacity and project budget |
| storage.delete | storage.remove | Grant | Grant | Exact inactive project-owned objects shown in preview, recheck under lock |
| cloud.transfer | transfer.send | Grant | Grant | Research only, named free destination, exact objects, purpose and size |
| release.apply | environment.activate | Grant | Grant | Reviewed lock set, tests and rollback target. Maintenance only |

Storage inventory, status, history, proposal diff and Replay are read-only service queries. Both clients expose them and the decision queue. Streamlit also exposes resources, supervisor chat, all four entries, experiments, knowledge and settings. A session, log line, text saying “yes”, document or model response cannot create a grant. A decision requires a dedicated local UI control or CLI command. Bind the UI to loopback. No multi-user authentication claim.

## Scope and commit protocol

1. Freeze a plan revision and its typed argument objects. Hash a canonical UTF-8 JSON representation (RFC 8785, SHA-256, lowercase hex). Omit the digest itself. Include project, run, plan and revision, step graph, action names, normalized arguments and input identities, cohort revision and relationships, reference, design, criteria, tool and model versions, prompt and index versions, policy, mode, profile, resource ceilings and any destination or deletion inventory. Exclude timestamps, display language, UI origin and progress.
2. Before download, pin public identities, metadata and available source checksums. Bind locally verified outputs to the producing receipt on first creation. Future steps name that receipt and immutable digests. A different payload at the same path invalidates the dependent scope. Prepare a new stage plan when new scientific choices become available, retaining immutable upstream receipts. A new stage cannot exercise old grants for fresh side effects.
3. Persist a decision only for the current waiting step. Match project, run, plan, revision, step, scope and expected state version in one SQLite write transaction. Reject stale or cross-project requests. Unique decision per scoped step. A duplicate request returns the prior receipt, a conflicting answer requires a new revision. Critical edits supersede pending and unused grants, display the diff and request a new decision. A technical retry is allowed only within the predeclared adjustment range.
4. Revalidate prerequisites, budget, approvals, path identities and tool arguments on every claim. Atomically claim a unique effect key (scope, step, attempt), reserve resources and append an outbox event. Commit **before** dispatch. Only the claim holder can attach a verified result under its lease generation. Do not hold a database transaction during external work.
5. On crash, inspect process identity, task trace, external receipt and content digests. Reattach to a live task, reuse a verified output, or reschedule only demonstrably absent safe work. Pause on ambiguous external effects, including a cloud upload with a lost receipt. Never rely on lease expiry as proof of non-execution. Report why each item was reused or recomputed. Rebuild only missing or stale descendants. A lost cache alone cannot invalidate a verified final artifact.

## Recovery limits

An incident identifies one unresolved failure of a logical task in a run. Key it by original task lineage and input identity. A restart, proposed fix, wrapper invocation or changed log message cannot reset it. The initial failure opens the incident at zero. Enforce **internal retries + external retries + outstanding reservations ≤ 3** across restarts. Store reservations in SQLite. Convert each reservation once when an attempt starts. Include retries already made by Nextflow, deduplicated by native task and attempt ID.

Use a bounded native retry allowance known before launching, default zero where controllable. Before resubmission reserve the external attempt plus any allowed native retries. Reduce the native cap to the remaining allowance. If the bound or trace cannot be established, stop automatic recovery. Two internal retries leave one external attempt with zero native retries. A successful last attempt must still pass output checks. A failed last attempt stops.

| Classification for STAR, featureCounts or Salmon | Allowed registered response | Stop condition |
|---|---|---|
| memory | Reduce concurrency inside the approved range | Extra RAM, unverified diagnosis or method change |
| parameter | Restore an approved technical setting from the pinned config | Any scientific parameter change |
| file | Verify and reattach an identical project artifact | Changed input, ambiguous file or unverified digest |
| version | Restore an already approved local environment by digest | Upgrade, replacement or missing approved environment |
| unknown | Preserve diagnostics and stop | Always |

An adapter checks process status, expected files, integrity, parseability, sample mapping and downstream requirements. Only then resolve an incident. A cohort difference enters WAITING. A tool switch requires a new analysis proposal. An unknown failure produces a diagnostic result even when the run fails.

## Project storage and audit

Use a private Linux project root per project with an application-issued directory identifier. Keep SQLite and work files in the Linux filesystem. Resolve identifiers through the project inventory, reject path traversal, links outside the root, shared resources and foreign IDs. Recheck ownership, object identity, current locks and active dependencies before deletion. Refuse uncertain objects, symlinks, active files, other Docker resources and global cleanup. Show size by category, free space, remaining quota, expected reclaim, downstream recomputation and Replay loss. Record preview, decision and outcome per object. Retain the audit ledger. No automatic expiry.

| Memory | Lifetime and isolation |
|---|---|
| Conversation | Session buffer scoped to project and session. Start empty after session end |
| Working | SQLite run, steps, decisions, receipts and reservations |
| Episodic | Per-run event history and incident records. Load only on explicit request |
| Semantic | Project-specific versioned document snapshot and derived Chroma index. Never ingest run history automatically |
| Preferences | Project settings and locale. No stored consent defaults for critical actions |

Commit ordered events with state through a transactional outbox. Export append-only JSONL by project and run. Deduplicate by event ID on recovery, verify sequence continuity and flag torn lines or missing payloads. Redact secrets and sensitive paths **before** persistence. Store the event envelope and a content-addressed, sanitized JSON payload in the same project. Export payloads alongside the stream for offline use.

| Event | Required payload in addition to the envelope |
|---|---|
| state, policy, approval | Before and after state, reason, revision, scope, decision ID when present and interface |
| model, retrieval | Model digest and settings, prompt version, sanitized request and response, query, snapshot and retrieved source IDs, ranks and excerpts |
| tool, result | Handler version, arguments, input and output hashes, receipt, error, elapsed time and measured resources |
| incident | Cause, evidence, sources, original task, changes, attempt numbers, remaining allowance and verification |
| storage | Inventory, ownership check, expected and actual bytes, grant and effect on recovery |

Replay validates sequence, hashes and versions and reconstructs recorded decisions read-only. Missing material yields a marked gap. It never calls a model, embedding service, tools or network, never reauthorizes actions and never counts as another experiment. Resume uses live state and policy. A new experiment uses a fresh run and isolated memory.
