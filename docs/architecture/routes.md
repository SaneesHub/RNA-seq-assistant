# M1 · Execution routes

Design for requirements 0.2, sections 4–6. See [policy](policy.md), [record boundaries](contracts/README.md), [decisions](decisions.md) and [verification](acceptance.md). The diagrams describe target behaviour for M3–M4.

## One core, two clients

CLI and Streamlit submit typed requests to the same application service. Commands carry project, run, expected state version and an idempotency key. Views read snapshots. Browser refresh never submits a command. A project worker advances runnable steps, so closing the browser leaves durable work intact.

| Proposed Python module | Sole responsibility | Boundary |
|---|---|---|
| interfaces | Parse commands and present projections | No access to tools, decisions or files outside the service |
| supervisor | Select route and next node using LangGraph | Rebuild each turn from SQLite. Ask for clarification on ambiguous intent |
| agents | Four planners produce typed proposals and explanations | No execution, approvals or SQL writes |
| contracts | Parse inputs and verify identity, design, methods and outputs | Reject invalid or unsupported combinations before dispatch |
| policy | Decide allow, wait or deny on every proposed operation | Read the current scope and grant inside the claim transaction |
| store | Commit states, user decisions, claims, attempts and event outbox | One SQLite database per project, one transactional writer at a time |
| executor | Claim a step, call one registered handler and attach its receipt | Only component allowed to dispatch. No free-form shell |
| tools | Implement the single handler named by each row of the policy table | Typed Python functions with English docstrings, validated arguments, declared effects, timeout, output validator and recovery probe |
| tracing | Export sanitized events and reconstruct recorded decisions | Read-only Replay cannot submit commands |

Local inference is a planning service behind a checked adapter. It accepts a bounded context, returns structured suggestions and records model events. It has no tool credentials. A planning turn that needs retrieval first requests a checked knowledge operation. Malformed proposals fail validation and can be replaced by a labelled rules-based suggestion in ordinary use. Record model failures separately in comparisons.

## Full study

```mermaid
flowchart TD
    Q[Question] --> S[Supervisor and Smart Launch]
    S --> D{Mode}
    D -->|dry-run| P[Preview from supplied context]
    D -->|supervised| G[Search GEO and verify metadata]
    G --> A{User selects dataset and plan}
    A -->|decline| H[Pause or close]
    A -->|approve| I[Acquire and verify inputs]
    I --> N[nf-core rnaseq]
    N -->|error| F[Self-Healing]
    F -->|allowed retry| N
    F -->|unsafe or exhausted| H
    N -->|exit zero| C{Cohort matches}
    C -->|no| W[Wait for user decision]
    W -->|repeat| N
    W -->|approved revision| C
    W -->|stop| H
    C -->|yes| B[Adaptive QC review]
    B --> V{Design valid}
    V -->|no| H
    V -->|yes| E[Deterministic DE]
    E --> T[Post-DE eligibility]
    T -->|no valid method| L[Partial report]
    T -->|eligible| M{User confirms method}
    M -->|no| H
    M -->|yes| R[Enrichment]
    R --> O[Markdown and HTML with evidence]
```

Every edge towards work passes through policy, including retries. The repeat edge represents an explicit user choice followed by a fresh claim. A waiting node without a reply stays put. QC recommendations alone never change membership. A requested change goes through cohort revision and another comparison. Resource checks run before acquisition, before heavy work and on resume.

## Entry contracts

| Entry | Minimum supplied context | Work and completion boundary |
|---|---|---|
| Smart Launch | Hypothesis, locale, project limits | Extract organism, factor and contrast. Search public GEO via E-utilities, rank 3–5 candidates with IDs, fit and caveats. Explain shortfalls and stop if none. Verify SRA links, groups, reference availability and forecast. After selection use SRA Toolkit and Ensembl, verify files, build samplesheet.csv and nextflow.config, return pipeline status, logs, output paths and cohort check. Standalone ends here |
| Adaptive QC | One FastQC or MultiQC collection, optionally a second | Normalize per sample, read and stage. Flag unavailable metrics and conflicting sources. Compare matched measurements only, list unmatched items, changes and residual issues. With one collection explicitly mark comparison unavailable. Return recommendations only. No raw read access required |
| Post-DE | DESeq2 or edgeR table with provenance and contrast, optional matrix, background and hypothesis | Validate available fields per output, compute eligibility, request a method only when eligible, return full or partial reports. No upstream download |
| Self-Healing | Tool, exit status, Nextflow trace and sanitized task log | Classify and explain. An imported log allows diagnosis only. A retry requires a bound live run, current plan, matching inputs, registered fix and available attempts |
| Supervisor | Intent in Russian or English, optional explicit entry | Route to one entry or the full study. A request to explain or preview never implies permission to start |

## A successful process can lose a sample

```mermaid
sequenceDiagram
    actor U as User
    participant E as Executor
    participant V as Validator
    participant S as SQLite
    E->>V: Exit 0, matrix header and approved cohort
    V->>V: Compare raw column multiplicities by ID
    V-->>E: Expected 6, observed 5, missing WT_3
    E->>S: Commit WAITING, diff and blocked DE
    E-->>U: Show affected groups, pairs and choices
    alt User requests repeat
        U->>E: Authorize a new attempt
        E->>V: Verify new outputs against original cohort
    else User approves revised cohort
        U->>E: Confirm explicit diff and new scope
        E->>V: Compare again and validate design
    else User ends study
        U->>E: Cancel
        E->>S: Retain evidence and mark CANCELLED
    end
```

This is a fault fixture. M0 produced six columns. For a paired design a missing partner still blocks DE after revision. Approval cannot waive input validation. A timeout never selects a branch.

## Durable lifecycle

```mermaid
stateDiagram-v2
    [*] --> PLANNING
    PLANNING --> PREVIEWED : dry-run
    PLANNING --> READY : validated plan
    READY --> WAITING : decision needed
    READY --> RUNNING : allowed claim
    READY --> PAUSED : blocked precondition
    WAITING --> READY : valid grant
    WAITING --> PAUSED : rejection
    WAITING --> PLANNING : proposed revision
    WAITING --> CANCELLED : stop
    RUNNING --> READY : verified step
    RUNNING --> WAITING : cohort mismatch
    RUNNING --> RECOVERING : task failure
    RUNNING --> RECONCILING : interrupted
    RUNNING --> PAUSED : safe boundary
    RUNNING --> SUCCEEDED : complete outputs
    RUNNING --> PARTIAL : documented limitations
    RECOVERING --> READY : registered retry
    RECOVERING --> WAITING : change proposed
    RECOVERING --> FAILED : unknown or exhausted
    RECONCILING --> READY : receipts checked
    RECONCILING --> PAUSED : uncertain effect
    RECONCILING --> RECOVERING : confirmed failure
    PAUSED --> RECONCILING : resume
    PAUSED --> PLANNING : revise
    PAUSED --> CANCELLED : stop
```

PREVIEWED, SUCCEEDED, PARTIAL, FAILED and CANCELLED are terminal. An executed study after preview gets a new run. On an active step, stop or pause records intent, prevents new claims, waits for a verified boundary and enters PAUSED before cancellation. Stop during planning or a ready queue also pauses before cancellation. Invalid plans return a validation error before activation. A restart reloads stable waiting states without replaying decisions. Unfinished claims, including recovery claims, must reconcile first. Unverifiable external effects require inspection. Never convert an unknown outcome to success.
