# GSE66666 · Экспрессия генов

Arabidopsis thaliana ATHB1 GSE66666

Сравнение • athb1-1 / WT

32309 строк DE · 19 отобрано · 25507 со статистикой

Порог отбора · adjusted p \< 0.05 · |log₂FC| ≥ 1

Проверены шесть образцов пилота.

Salmon · DESeq2 · независимые группы

## Контроль качества

WT\_1 · Δ -2637 · per\_base\_sequence\_content (fail), sequence\_length\_distribution (warn)

WT\_2 · Δ -3021 · per\_base\_sequence\_content (fail), sequence\_length\_distribution (warn)

WT\_3 · Δ -2726 · per\_base\_sequence\_content (fail), sequence\_length\_distribution (warn)

athb1-1\_1 · Δ -2982 · per\_base\_sequence\_content (fail), sequence\_length\_distribution (warn)

athb1-1\_2 · Δ -3141 · per\_base\_sequence\_content (fail), sequence\_length\_distribution (warn)

athb1-1\_3 · Δ -3103 · per\_base\_sequence\_content (fail), sequence\_length\_distribution (warn)

Δ показывает изменение числа прочтений. QC никого не исключал.

Смещение нуклеотидного состава сохраняется у всех образцов. Проверьте протокол подготовки библиотек и сходство профилей между группами.

## Вулканический график

![Вулканический график](volcano.png)

Зелёные точки показывают рост экспрессии, оранжевые — снижение. При больших значениях шкала Y логарифмическая выше 3.

## Экспрессия по образцам

![Экспрессия по образцам](heatmap.png)

До 20 наиболее изменчивых отобранных генов. При пустом отборе показаны наиболее изменчивые доступные гены. Цвета нормированы по строкам.

## Обогащение функций

GO · GSEA · покрытие 13463/25507 · значимых наборов 6/499 · FDR \< 0.05

Перестановки 1000, зерно 42. Повторяющиеся ранги 10.09%. При равенстве использован порядок ID. Пограничные результаты могут меняться.

При обратном порядке равных рангов порог пересекает GO:0071230 cellular response to amino acid stimulus · FDR 0.04194 → 0.05426

GO:0010345 suberin biosynthetic process · FDR 0.01835 · NES 2.182

GO:0052544 defense response by callose deposition in cell wall · FDR 0.0364 · NES 2.031

GO:0071230 cellular response to amino acid stimulus · FDR 0.04194 · NES 1.953

GO:0009682 induced systemic resistance · FDR 0.04325 · NES 2.048

GO:0000162 tryptophan biosynthetic process · FDR 0.04368 · NES 1.930

GO:0009407 toxin catabolic process · FDR 0.04696 · NES 1.967

Среди ведущих функций — GO:0010345 suberin biosynthetic process. Гены функции смещены к стороне athb1-1. Ассоциация не доказывает причинную связь.

Gene Ontology Consortium / TAIR · 2024-01-17 · 2026-12-14 · CC BY 4.0 · https://geneontology.org/docs/go-citation-policy/

Прямые аннотации биологических процессов GO, 15–500 генов. DOI 10.5281/zenodo.10536401

Reactome не оценивался. Совместимый набор аннотаций не предоставлен.

## Источники и ограничения

[Gene Ontology · PMID 36866529](https://pubmed.ncbi.nlm.nih.gov/36866529/)

[AtHB1 и удлинение гипокотиля · PMID 25865500](https://pubmed.ncbi.nlm.nih.gov/25865500/)

[DESeq2 · PMID 25516281](https://pubmed.ncbi.nlm.nih.gov/25516281/)

[GSEA · PMID 16199517](https://pubmed.ncbi.nlm.nih.gov/16199517/)

Публикации дают контекст исследования и методов. Для биологических выводов требуется экспертная проверка.
