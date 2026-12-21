# GSE66666 · Gene expression

Arabidopsis thaliana ATHB1 GSE66666

Contrast • athb1-1 / WT

32309 DE rows · 19 selected · 25507 ranked

Selection rule · adjusted p \< 0.05 · |log₂FC| ≥ 1

Six pilot samples verified.

Salmon · DESeq2 · independent groups

## Quality review

WT\_1 · Δ -2637 · per\_base\_sequence\_content (fail), sequence\_length\_distribution (warn)

WT\_2 · Δ -3021 · per\_base\_sequence\_content (fail), sequence\_length\_distribution (warn)

WT\_3 · Δ -2726 · per\_base\_sequence\_content (fail), sequence\_length\_distribution (warn)

athb1-1\_1 · Δ -2982 · per\_base\_sequence\_content (fail), sequence\_length\_distribution (warn)

athb1-1\_2 · Δ -3141 · per\_base\_sequence\_content (fail), sequence\_length\_distribution (warn)

athb1-1\_3 · Δ -3103 · per\_base\_sequence\_content (fail), sequence\_length\_distribution (warn)

Δ shows read-count change. QC excluded no samples.

All samples retain a base composition flag. Check library preparation and compare profiles between groups.

## Volcano plot

![Volcano plot](volcano.png)

Teal marks increases and orange marks decreases. For large values the Y axis is logarithmic above 3.

## Expression by sample

![Expression by sample](heatmap.png)

Up to 20 variable selected genes, falling back to variable genes when selection is empty. Colors are row-standardized.

## Functional enrichment

GO · GSEA · coverage 13463/25507 · significant sets 6/499 · FDR \< 0.05

1000 permutations, seed 42. Tied ranks 10.09%. Ties ordered by ID. Borderline findings may vary.

Reversing the order of tied ranks changes significance for GO:0071230 cellular response to amino acid stimulus · FDR 0.04194 → 0.05426

GO:0010345 suberin biosynthetic process · FDR 0.01835 · NES 2.182

GO:0052544 defense response by callose deposition in cell wall · FDR 0.0364 · NES 2.031

GO:0071230 cellular response to amino acid stimulus · FDR 0.04194 · NES 1.953

GO:0009682 induced systemic resistance · FDR 0.04325 · NES 2.048

GO:0000162 tryptophan biosynthetic process · FDR 0.04368 · NES 1.930

GO:0009407 toxin catabolic process · FDR 0.04696 · NES 1.967

A leading term — GO:0010345 suberin biosynthetic process. Its genes are concentrated toward athb1-1. Association does not establish causality.

Gene Ontology Consortium / TAIR · 2024-01-17 · 2026-12-14 · CC BY 4.0 · https://geneontology.org/docs/go-citation-policy/

Direct GO biological process annotations, 15–500 genes. DOI 10.5281/zenodo.10536401

Reactome was not evaluated. No compatible annotations supplied.

## References and limitations

[Gene Ontology · PMID 36866529](https://pubmed.ncbi.nlm.nih.gov/36866529/)

[AtHB1 and hypocotyl elongation · PMID 25865500](https://pubmed.ncbi.nlm.nih.gov/25865500/)

[DESeq2 · PMID 25516281](https://pubmed.ncbi.nlm.nih.gov/25516281/)

[GSEA · PMID 16199517](https://pubmed.ncbi.nlm.nih.gov/16199517/)

References provide study and method context. Biological conclusions require expert review.
