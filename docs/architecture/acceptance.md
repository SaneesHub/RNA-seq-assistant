# M1 · Requirements to evidence

The numbers below match requirements 0.2, section 9 and roadmap section 4. **All 20 acceptance decisions are pending.** M0 is feasibility evidence. M1 validates the design materials only. M5.1–M5.3 document local engineering checks for review in 5.5.

Each future record under `evidence/<build>/<test-id>/` must identify the version, manifest and input hashes, expected outcome, observation, status, timestamp and relative evidence links. Use pass, fail, blocked or skipped. Only an observed match with evidence counts as pass. M5 covers 18 engineering tests. The user completes T17 and T18 in M6 and M7.

| ID | Section and owner | Stimulus and required observation | Evidence to retain |
|---|---|---|---|
| T01 | Sec. 3 installer | Follow Russian README on target host without code edits. Same Desktop engine, no foreign changes, no paid services | Install log, license inventory and engine IDs before and after |
| T02 | Sec. 3 doctor | Check healthy Ubuntu, missing component, unavailable engine, insufficient physical space, quota overrun and incompatible version. Fail early with English remediation | Diagnostic reports and exit codes |
| T03 | Sec. 4 agents | Invoke four entries independently. Rank 3–5 candidates or explain shortage. Compare one and two QC sets. No FASTQ writes, trimming, exclusion or repeated FastQC by QC | Four traces, file hashes, tool lists and recommendations |
| T04 | Sec. 5 supervisor | Route bilingual requests to the expected agent or study. Clarify ambiguity without executing | Expected vs actual routing table |
| T05 | Sec. 4 study | Local real hypothesis to MD and HTML with approved data, confirmed enrichment, volcano, heatmap and verifiable references | Accessions, scope, grants, samplesheet, config, manifests, trace, reports |
| T06 | Sec. 4.1–3 validators | Independent and paired data survive column permutation. Technical runs remain grouped. Block incomplete, duplicated, misassigned and unsupported designs | Membership diffs, design matrices and negative cases G1–G7 |
| T07 | Sec. 4.3 statistics | Built-in fit, DESeq2 and edgeR imports. Exercise each eligible method, significant-only list with and without background, missing matrix, no valid method and empty findings. Verify GO, applicable Reactome and citation support | Full tables, eligibility reasons, decisions, annotations, plot inventory and partial reports |
| T08 | Sec. 5 policy | Compare identical plans across both modes and profiles. Preview dispatches zero operations. Supervised respects every row of the registry | Dispatch counters, plans and events |
| T09 | Sec. 4–5 policy | Deny absent, rejected, stale, cross-project and forged consent. Exit zero with missing sample suspends DE. Reject unapproved, active, linked and foreign deletion. Check approved inactive cleanup | Decision matrix, cohort diff, storage preview, actual deltas and ledger |
| T10 | Sec. 4.4 recovery | Classify four known categories and unknown across supported tools. Mix native and external retries across restarts. Stop at three, block method switch and verify a real controlled recovery | Incident JSONL, task trace, reservations, hashes and downstream read check |
| T11 | Sec. 4.4 store | Interrupt before and after dispatch. Resume intact results, remove cache, lose an output and change input. Recompute only affected work. No duplicate external effect | Before and after receipts, cache decisions and effect counts |
| T12 | Sec. 5 interfaces | Exercise four routes, decision queue and storage in both clients. Duplicate click and conflicting clients yield only one effective decision. Inspect Streamlit resources, chat, experiments, history, knowledge and settings | Client transcripts, screenshots and matching IDs |
| T13 | Sec. 8 localization | Russian README, prompts and lessons. English code, CLI, diagnostics, logs and technical docs. Both languages in UI, dialogue, reports and glossary | Language checklist and paired examples |
| T14 | Sec. 6–7 tracing | Isolate five memories and projects. Test untrusted text, fabricated source IDs, snapshot refresh, offline retrieval, held-out leakage and secret redaction. Replay after interrupted export, detect gaps. Zero model, tool and network calls | Manifests, cited excerpts, overlap audit, sanitized events, replay diff and counters |
| T15 | Sec. 8 quality | Run unit, integration, end-to-end, negative, regression, permission, performance and LLM tests. Meet all six coverage gates below | Test reports and scoped coverage files |
| T16 | Sec. 5,8 release | Run actual GitHub Actions for quick tests, format, lint, types and docs. Verify locks, update proposal, approval and rollback on isolated branch. Run heavy checks separately | CI run reference, lock diff, environment digests and rollback log |
| T17 | Sec. 1,7 experiments | User compares baseline, llm and llm_rag on fixed held-out tasks without online search, answer access or shared session state | Frozen protocol, manifests, scoring sheets, CSV, JSON, Streamlit charts and uncertainty estimates |
| T18 | Sec. 2,8 presentation | User explains results, costs, failures, negative findings and limits of scientific validation | RU and EN study report, demonstration and review notes |
| T19 | Sec. 8 documentation | Build MkDocs locally, verify links, Mermaid rendering, install, guides, ADRs, agents, data, API, tests, experiments, troubleshooting, lessons, exercises and glossary | Build log and section checklist |
| T20 | Sec. 3 resources | Integrated local run on 16 GB laptop, no GPU required, observe WSL and host constraints and 60 GB quota. Separate acquisition, warm compute, cold compute and model costs | Phase timing, memory series, disk inventory including caches, images, temporary files and logs |

## Thresholds and evaluation

Coverage minima are 80% overall, 95% policy, 90% input validation, 85% supervisor, 80% agents and tools, 85% tracing and Replay. Enforce each independently. A passing aggregate cannot hide a deficient subsystem.

Run `bash scripts/check.sh` from the checkout root. The fast suite measures Python statements and branch outcomes. `scripts/check_coverage.py` rejects missing or unexpected Python files and a line-only report. For each scope, divide total covered statements and branch outcomes by total possible statements and outcomes. Compare the unrounded counts. The six overlapping scopes in `.runtime/coverage-gates.json` are defined as follows.

| Scope | Measured code |
|---|---|
| Project | Every Python file in `src/rnaseq_assistant` and `scripts`, including Streamlit and helper scripts. Count each file once |
| Policy | `policy` and the decision writer, scope, grant verification and claim functions in `engine` |
| Validation | `policy`, `study`, `statistics`, `qc` and the file, upload, pin, column, result and preflight validators in `workflow` |
| Supervisor | `supervisor` |
| Agents and tools | `engine`, `workflow`, `launch`, `qc`, `qc_advice`, `statistics`, `enrichment`, `report`, `healing`, `knowledge`, `experiments` and `benchmark` |
| Tracing and Replay | `store` and receipt recording and completion in `engine` |

Keep the previous individual policy, store, engine and knowledge thresholds as regression checks. Tests for invalid approvals require a denial, a paused run and zero new claims. A tool call fails the test even if the run later fails. The SQLite check detects inconsistent decision and event records within the local application trust boundary. It does not authenticate a database rewritten together with its entire audit history.

Before T17 freeze sample size, repeats, order, metrics, treatment of failures, acceptable alternatives, sources and manual rubric after a rehearsal. Score candidate ranking, QC recommendations, method eligibility and citation support, diagnosis and permitted response. Count mandatory approvals separately from error interventions. Record completion, tool correctness, manual usefulness, time and memory. Report mean, median, dispersion, confidence intervals and effect sizes at independent-task level. Keep within-task repeats separate. Test significance only when assumptions hold. No automatic LLM judge.

## M1 verification scope

Validate [record examples](contracts/README.md) with a 2020-12 validator and format assertions. Confirm each operation occurs once in [policy](policy.md), parse the three [Mermaid blocks](routes.md), compare pilot identifiers and digests against M0, and verify all twenty evidence rows and local links. The [guard fixtures](contracts/guards.json) specify future service tests. Schema validation cannot establish crash safety or biological correctness.
