# Record contracts v1

[record.schema.json](record.schema.json) is a JSON Schema 2020-12 contract for **one** closed record. Validate each non-empty UTF-8 JSONL line with date-time format checks enabled. Reject duplicate object keys before parsing and unsupported versions before persistence. In M3, test Pydantic parsing against the same examples. A valid envelope alone cannot authorize an operation.

## Identities and references

| Kind | Key inside project | Meaning |
|---|---|---|
| project | project_id | Locale, quota in decimal bytes, default supervised mode and policy version |
| dataset | dataset_id | Public series and study, organism, assembly, release and metadata digest |
| subject | dataset_id + subject_id | Independent biological unit or paired participant |
| sample | dataset_id + sample_id | Biological observation at one level, linked to one subject and one or more technical runs |
| pair | dataset_id + pair_id | Two observations of the same subject, one per level |
| cohort | cohort_id + revision | Immutable selected membership, pair references, design and ordered contrast levels |
| run | run_id | Application execution, entry, mode, profile, manifest and concurrency version |
| plan | run_id + plan_id + revision | Immutable ordered steps and [scope hash](../policy.md) |
| approval | approval_id | User decision for a single scoped step. Resolve against the live pending request |
| incident | run_id + incident_id | Original failed task and durable retry totals. Outstanding reservations live in the claim ledger |
| artifact | artifact_id | Immutable project object owned by a producer run, with byte length, digest and media type |
| result | run_id + scope_sha256 + step_id | Final step outcome, artifacts, explicit omissions and cited sources. Attempts remain in events |
| event | run_id + seq | Ordered sanitized export with unique event_id and payload digest |

A technical run is nested under `sample.runs`. Its accession is unique within a dataset. Two reads of a paired-end library belong to one run. A paired statistical comparison links **biological samples**. Preserve these distinctions when exporting a samplesheet and merging lane results.

The input manifest before download contains the proposed mapping of accessions, source IDs, subjects, groups, layouts and reference identifiers. Only materialize a sample record with verified read hashes after acquisition. A standalone QC or DE import may have no sample records. Preserve unknown provenance as a limitation. Never invent upstream reads or participant IDs.

A hash references an immutable project object, resolved by digest with length and content verification. Input identifiers resolve against the typed manifest for that action. Require unique step IDs and predecessors that occur earlier in the plan. Match plan mode, profile and policy to the run and project. Check step results against the claimed operation, source snapshot and artifact ownership. Imported decisions, replay files and fixtures never enter the live grant ledger.

## Examples

* [pilot.jsonl](pilot.jsonl) maps [GSE66666](../../../M0-SAMPLES.tsv) to an independent cohort. Unit labels are local surrogates for the six independent samples. The replicate numbers across groups do not imply pairing. File digests come from the [pilot manifest](../../../M0-results/fastq.sha256).
* [paired.jsonl](paired.jsonl) is a synthetic fragment with two participants, four observations and five technical runs. Fixture accessions and checksums are placeholders. Never fetch them. Its project and dataset parents are assumed by the fixture.
* [workflow.jsonl](workflow.jsonl) illustrates individual envelopes at different times, including a partial report. Repeated-digit digests are synthetic. These examples form neither a complete history nor actual consent.
* [rejected.json](rejected.json) contains individual negative cases. Validate each `record` against the schema and expect failure. [guards.json](guards.json) describes multi-record tests that require application logic.

## Relational checks before statistics

1. Resolve IDs in one project and dataset. Reject conflicting mappings, repeated accession ownership, mixed layouts within a sample or unexplained technical merges. Apply a documented, reversible name map. Read raw headers before any library silently renames duplicate columns. Exclude only declared metadata fields.
2. Compare multiplicities, list missing, repeated and unexpected IDs separately and retain the original order as evidence. Any difference suspends DE. Reorder validated metadata by matching identifier, never by position.
3. Exactly two condition levels in `levels` mean denominator then numerator. Positive log fold change points toward the numerator. For independent groups require distinct units and biological replication in each. For pairs require replicated subjects, exactly one sample per level per subject, one pair per subject, exact partition of the cohort, and no reuse or inferred matches. Reject extra factors, interactions and time series. Preserve available outputs on failure.
4. Use the approved two-level condition model for independent groups and include subject as a blocking factor for paired observations. Store the complete DE output before significance filtering, contrast direction, gene namespace, statistics and thresholds. The QC agent cannot alter these inputs.

## Post-DE capabilities

Accept a declared DESeq2 or edgeR schema. Map gene ID, log2FoldChange or logFC, adjusted probability (padj or FDR), raw probability and statistic by explicit field names. Record missing or non-finite values and duplicate or unmapped IDs. Require a declared, traceable resolution for ambiguous mappings. Preserve original bytes and document whether the table was prefiltered. Do not infer a full ranking from a significant-only table.

| Output | Required data | Failure behaviour |
|---|---|---|
| Volcano | Finite signed effects, declared probability field, labels and handling of zero values | Omit plot or mark a truncated input clearly |
| Heatmap | Compatible normalized or transformed expression matrix, sample labels and matched genes | Explain missing matrix, incompatible IDs or empty selection |
| ORA | Nonempty selected set and suitable tested background in a shared namespace, selected genes contained in background | Disable without a defensible background. A significant-only import needs an independent background |
| Preranked GSEA | Full unfiltered ranking with usable signed statistics and declared tie handling | Disable on truncated input or unsigned statistics alone |
| Pathways | Eligible confirmed method and versioned, licensed annotations with documented ID overlap | Require GO support, show Reactome only when applicable. Explicitly flag missing coverage |

Rank eligible choices using hypothesis and data availability. Record both rationale and user selection. If neither method is available, retain the available DE summary and mark missing outputs with reason codes. Zero significant results in a valid calculation are a reportable outcome. A citation needs a retrieved source ID plus claim-level support. Generate PubMed links from verified metadata. Flag unsupported claims for review.
