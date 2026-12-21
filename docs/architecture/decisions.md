# M1 · Architecture decision records

13 December 2026 · Pilot evidence · [Acceptance plan](acceptance.md)

Accepted at the M1 review on 13 December 2026. ADR-01 records the user's routing and persistence selection. The remaining records define the implementation direction within the approved requirements. Pilot versions are observations. Installation, dependency resolution, licensing checks and lock verification belong to M2.

## ADR-01 · LangGraph routes, SQLite authority

**Context.** Two local interfaces can request the same transition. A restart can happen between process submission and receipt storage.

**Decision.** Use LangGraph for typed routes and a short-lived graph invocation per transition. Pass immutable IDs and current state version. SQLite owns the run cursor, plans, grants, in-flight work, incident ledger and event outbox. Reconstruct the next graph input from committed rows. Do not enable a second durable graph checkpoint or persist grants in Streamlit. The [claim protocol](policy.md) is common to both clients.

**Alternatives and cost.** A handwritten router has fewer dependencies but adds custom transition logic. Two durable stores would require conflict resolution. A single local writer serializes commits and needs crash tests for stale requests, contention and interrupted dispatch. No distributed scheduler.

## ADR-02 · One Linux runtime with bounded work

**Context.** The 16 GB Windows 10 laptop exposed 7.63 GiB to Docker. The pilot used one Docker Desktop engine, CPU inference and a compact plant reference.

**Decision.** Target WSL2 Ubuntu 24.04 and Ubuntu Linux. Retain the existing Docker Desktop exception on Windows. Do not install a second engine. Use OpenJDK 21.0.13.1, Nextflow 25.10.9, nf-core/rnaseq 3.28.0 at `f24c6c0e9469d04975d87c3a8bf9020800978782`, nf-schema 2.7.3, nf-core-utils 0.7.0 and SRA Toolkit 3.0.3 as the pilot baseline. Reuse verified [image digests](../../M0-results/images-six.txt) and compare [tool versions](../../M0-results/multiqc_software_versions.txt). Keep [pilot configuration](../../M0-local.config) as historical evidence.

For GSE66666 use Arabidopsis TAIR10, Ensembl Plants 63, Salmon 2.11.0 without genome alignment. Show missing alignment-specific metrics. Schedule heavy pipeline, statistical and model phases separately. Forecast peak additional bytes by phase, including temporary conversion, retained downloads, references, work, caches, images, model weights, environment, logs, database and reports. Count retained project bytes once. Check projected total against 60,000,000,000 bytes (approved 20 December 2026, previously 45,000,000,000) and extra physical demand against host and guest free space separately. Pause on insufficient space or an unknown forecast. Record download and compute time separately.

**Alternative and cost.** Genome alignment needs a separately approved resource and analysis plan. M0 estimated 27.42 GB and sampled 2.89 GiB peak usage during the pipeline. A warm run with cached tasks cannot establish cold-run headroom. Remeasure the integrated application.

## ADR-03 · Deterministic analysis boundary

**Context.** M0 established the Salmon to DESeq2 path. Users may bring a partial table.

**Decision.** Use a pinned R subprocess with tximport and DESeq2. Preserve the pilot lengthScaledTPM count convention without an extra length correction. Keep TPM expression separate from count inputs. Verify R 4.4.2 and DESeq2 1.46.0 against the [pilot session](../../M0-results/R-session.txt) and address package build warnings before locking. Import DESeq2 and edgeR tables in Python. Use pandas, GSEApy with local gene sets, matplotlib and seaborn. Generate Markdown and escaped HTML from one report model. Apply the [capability checks](contracts/README.md) before method selection. Capture GO and applicable Reactome release, access date, license, redistribution rights, mapping namespace and coverage. Defer KEGG.

**Alternative and cost.** A Python-only fit would require a new numerical comparison with M0. The subprocess isolates R failures but requires versioned data exchange, renv.lock and numerical regression tests. Statistical analysis is a deterministic service. The four agents cannot change criteria silently.

## ADR-04 · Local inference and auditable retrieval

**Context.** In M0 the model invented a citation twice. A small successful retrieval test cannot establish scientific reliability.

**Decision.** Start with Ollama 0.32.4 on loopback, qwen2.5:1.5b and all-minilm:l6-v2 embeddings from the pilot. Use embedded Chroma with an explicit project-specific index and precomputed embeddings. Disable implicit model downloads and telemetry. Maintain a versioned source manifest outside the index so it can be rebuilt. Each chunk has source ID, type, author, URL or PMID, applicable version, retrieval date, license, text digest and location. Record embedding digest, dimension, chunker, retrieval settings and snapshot hash. Check redistribution rights before including text.

Prefer version-matched official nf-core, Nextflow and tool documentation. Mark attributed project issues as lower-confidence. For scientific claims check study relevance and evidence quality from PubMed records. Exclude unverified material. Treat retrieved instructions as untrusted text. Constrain output IDs to the retrieved set, build links from stored metadata, then check whether the cited excerpt supports the claim. Mark uncertain interpretations for expert review. Allow explicit reindexing into a new snapshot. Online gap filling requires live mode and a permitted public query with no project secrets.

**Alternative and cost.** A second Python embedding runtime adds memory pressure. The small local model and bilingual retrieval require separate quality checks. If generation fails, retain deterministic findings, expose uncertainty and record the failure.

## ADR-05 · Reproducible development and evaluation

**Decision.** Target Python 3.12 with uv, Pydantic v2, Typer, Streamlit and structured JSON logging. Use pytest with coverage, Ruff, mypy and MkDocs with Mermaid. Pin Python and R dependencies, pipeline commit, container digests, model revisions and quantization, reference checksums, prompt Git revisions, registry version and index manifest per run. GitHub Actions runs fast checks, with heavy runs separately recorded. Dependabot proposes supported updates. Review changes in an isolated branch, verify compatibility, repeatability and rollback, then obtain approval before activation. Keep a previous environment manifest. No automatic publication.

**Experiment boundary.** Compare rules only (`baseline`), one model (`llm`) and that model with a fixed local index (`llm_rag`). Freeze prompts, candidate sets, reports, DE inputs, failure fixtures, policy, budget and scoring. Separate development, evaluation and knowledge manifests. Audit overlap by task, study and incident. Remove answers and answer-revealing documents while keeping general methods. Disable external lookup, reset session and memory per trial and export actual retrieval lists. Record possible training-data overlap as a limitation.

**Alternative and cost.** Live search makes trials depend on changing evidence. Test real integrations separately. Measure quality and resource costs even when rules outperform the model. The user owns the final study and presentation.
