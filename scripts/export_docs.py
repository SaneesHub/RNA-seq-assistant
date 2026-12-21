"""Localized print and offline reading formats from the same verified report values."""

import re
from base64 import b64encode
from dataclasses import dataclass
from html import escape
from io import BytesIO
from textwrap import wrap

import matplotlib as mpl
import matplotlib.image as mpimg
from export_art import INK, MUTED, RENDER_LOCK, STYLE, TEAL, Artwork
from export_data import Row, literal
from findings import Findings
from guide import Guide
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.figure import Figure
from matplotlib.patches import Rectangle
from report_ui import limitations, num

from rnaseq_assistant.policy import Data


@dataclass
class Document:
    title: str
    subtitle: str
    metrics: list[Row]
    notes: list[str]
    methods: list[str]
    terms: list[str]
    links: list[tuple[str, str]]


def document(f: Findings, g: Guide) -> Document:
    t = g.t
    case, control = f.groups
    subject = (
        case + t(" относительно ", " compared with ") + control
        if case and control
        else f.q.contrast
    )
    up, down = f.directions or (None, None)
    unit = t("гены", "genes")
    metrics: list[Row] = [
        (t("Строк в таблице", "Rows in table"), f.cap["genes"], t("строки DE", "DE rows")),
        (t("Прошли отбор", "Selected"), f.selected_count, unit),
        (t("В рейтинге", "Ranked"), f.rank_count, unit),
        (t("Выше в исследуемой группе", "Higher in study group"), up, unit),
        (t("Ниже в исследуемой группе", "Lower in study group"), down, unit),
    ]
    if f.cap.get("rows"):
        metrics.append((t("Образцы", "Samples"), len(f.cap["rows"]), t("образцы", "samples")))
    notes = limitations(f, g)
    if f.selected_count == 0:
        notes.insert(
            0,
            t(
                "Ни один ген не прошёл оба порога. Это не доказывает отсутствие изменений.",
                "No gene passed both cutoffs. This does not establish that nothing changed.",
            ),
        )
    if f.report.get("partial"):
        notes.insert(
            0,
            t(
                "Частичный отчёт. Использованы доступные результаты.",
                "Partial report using available measurements.",
            ),
        )
    methods = [
        t("Сравнение", "Contrast") + " · " + subject,
        t("Источник таблицы", "Table source") + " · " + f.q.source,
    ]
    if f.chosen is not None:
        methods.append(
            t("Отбор генов", "Gene selection")
            + f" · adj. p < {f.q.alpha:g}   |log₂FC| ≥ {f.q.effect:g}"
        )
    if f.method == "GSEA":
        methods.append(
            t(
                "GSEA использует весь пригодный рейтинг до отбора.",
                "GSEA uses the eligible ranking before selection.",
            )
        )
        methods.append(
            t("Перестановки", "Permutations")
            + f" · {f.enrichment.get('permutations', '—')}    "
            + t("Зерно", "Seed")
            + f" · {f.enrichment.get('seed', '—')}"
        )
    elif f.method == "ORA":
        methods.append(
            t(
                "ORA сравнивает отбор с фоном. Генов в фоне",
                "ORA compares selection with the background. Background genes",
            )
            + " · "
            + num(f.cap.get("background"))
        )
    terms = []
    for s in f.sources:
        db = s["database"]
        if s.get("unavailable") or not s.get("tested_sets"):
            continue
        label = "FDR" if f.method == "GSEA" else "adj. p"
        metrics.append(
            (
                db + " · " + f.method,
                s["significant"],
                t("из", "of") + f" {s['tested_sets']} · {label} < {f.q.alpha:g}",
            )
        )
        if not s["significant"]:
            notes.append(
                db
                + t(
                    " · Проверка выполнена, значимых наборов нет.",
                    " · Testing completed with no significant sets.",
                )
            )
        meta = s.get("provenance", {})
        methods.append(
            " · ".join(
                str(v)
                for v in [
                    db,
                    s.get("implementation"),
                    meta.get("version"),
                    meta.get("credit"),
                    meta.get("license"),
                    meta.get("doi"),
                ]
                if v
            )
        )
        if "annotated" in s:
            methods.append(
                t("С аннотациями", "Annotated") + f" · {s['annotated']} / {s.get('genes', '—')}"
            )
        for item in s.get("top", [])[:6]:
            text = f"{db} · {item['term']}   {label} {item['q']:.4g}"
            if item.get("nes") is not None:
                text += f"   NES {item['nes']:.3g}"
            terms.append(text)
    methods.append(
        t(
            "Прочерк означает, что оценка недоступна. Ссылки дают контекст опыта и методов. "
            "Биологические выводы требуют экспертной проверки.",
            "A dash means unavailable. References provide study and method context. Biological "
            "conclusions require expert review.",
        )
    )
    links = []
    if f.q.task == "study":
        links.append(
            ("GEO · GSE66666", "https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc=GSE66666")
        )
    try:
        text = f.local(f"report.{g.lang}.md").read_text()
    except (OSError, ValueError):
        text = ""
    refs = re.findall(
        r"\[([^\]\n]+) · PMID (\d+)\]\(https://pubmed\.ncbi\.nlm\.nih\.gov/\2/\)", text
    )
    for title, pmid in dict.fromkeys(refs):
        links.append((f"{title} · PMID {pmid}", f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/"))
    for value in [subject, *notes, *methods, *terms, *(v[0] for v in links)]:
        literal(value)
    return Document(
        t("Активность генов", "Gene expression"), subject, metrics, notes, methods, terms, links
    )


def sections(doc: Document, g: Guide, art: dict[str, Artwork]) -> list[tuple[str, list[str]]]:
    t = g.t
    missing = [a.title + " · " + a.caption for a in art.values() if not a.png]
    return [
        (title, rows)
        for title, rows in [
            (t("Что важно учесть", "Limitations"), doc.notes),
            (t("Недоступные рисунки", "Unavailable figures"), missing),
            (t("Методика", "Methods"), doc.methods),
            (t("Первые наборы по значимости", "Leading gene sets"), doc.terms),
        ]
        if rows
    ]


def web(doc: Document, g: Guide, art: dict[str, Artwork]) -> tuple[bytes, bytes]:
    css = """body{font:17px/1.6 system-ui,sans-serif;color:#133144;background:white;margin:auto;
    padding:3vw;max-width:980px;overflow-wrap:anywhere}h1,h2{line-height:1.2}
    h2,a{color:#006c63}th,td{text-align:left;padding:.6em;border-bottom:1px solid #dbe6eb}
    th{background:#e8f4f3}table,img{width:100%}figure{margin:2em 0;break-inside:avoid}
    figcaption{color:#496473}a{display:block;padding:.4em}@media print{body{font-size:11pt}}"""
    html = [
        f'<!doctype html><html lang="{g.lang}"><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>{doc.title}</title><style>{css}</style><body><main>",
        f"<b>RNA-seq</b><h1>{doc.title}</h1><p>{escape(doc.subtitle)}</p><table>",
    ]
    md = ["# " + doc.title, escape(doc.subtitle)]
    for label, value, unit in doc.metrics:
        html.append(
            f"<tr><th>{escape(label)}</th><td><b>{num(value)}</b></td><td>{escape(unit)}</td></tr>"
        )
        md.append(f"- {escape(label)} · {num(value)} {escape(unit)}\n")
    html.append("</table>")
    for title, rows in sections(doc, g, art):
        html.append(f"<h2>{title}</h2><ul>")
        md.append("## " + title)
        for row in rows:
            html.append("<li>" + escape(row) + "</li>")
            md.append(escape(row))
        html.append("</ul>")
    for name, picture in art.items():
        if picture.png:
            data = b64encode(picture.png).decode("ascii")
            html.append(
                f'<figure><img alt="{escape(picture.title)}" src="data:image/png;base64,{data}">'
                f"<figcaption>{escape(picture.caption)}</figcaption></figure>"
            )
            md.extend([f"![{picture.title}](figures/{name}.png)", picture.caption])
    if doc.links:
        title = g.t("Источники", "References")
        html.append(f"<h2>{title}</h2>")
        md.append("## " + title)
        for label, url in doc.links:
            html.append(f'<a href="{escape(url)}">{escape(label)}</a>')
            md.append(f"[{escape(label)}]({url})")
    html.append("</main></body></html>")
    return "\n".join(html).encode(), "\n\n".join(md).encode()


class Pages:
    """A4 page layout with bounded rows and explicit page breaks."""

    def __init__(self, pdf: PdfPages, g: Guide):
        self.pdf = pdf
        self.g = g
        self.page = 0
        self.fig: Figure | None = None
        self.y = 0.0

    def text(
        self,
        x: float,
        y: float,
        text: str,
        size: float = 11,
        color: str = INK,
        bold: bool = False,
        url: str | None = None,
    ) -> None:
        assert self.fig
        self.fig.text(
            x,
            1 - y,
            text,
            fontsize=size,
            color=color,
            va="top",
            weight="bold" if bold else "normal",
            url=url,
        )

    def new(self) -> None:
        self.save()
        self.page += 1
        self.fig = Figure(figsize=(8.27, 11.69), facecolor="white")
        self.text(0.07, 0.043, "RNA-seq  /  " + self.g.t("РЕЗУЛЬТАТЫ", "RESULTS"), 10, TEAL, True)
        self.text(0.87, 0.043, f"{self.page:02d}", 10, TEAL, True)
        self.fig.add_artist(Rectangle((0.07, 0.929), 0.86, 0.002, color=TEAL))
        self.text(
            0.07,
            0.956,
            self.g.t("Локальный отчёт", "Local report") + "   /   RNA-seq Assistant",
            9,
            MUTED,
        )
        self.y = 0.094

    def save(self) -> None:
        if self.fig:
            self.pdf.savefig(self.fig, dpi=160)  # type: ignore[no-untyped-call]
            self.fig.clear()
            self.fig = None

    def room(self, height: float) -> None:
        if self.y + height > 0.925:
            self.new()

    def paragraph(self, text: str, *, heading: bool = False, url: str | None = None) -> None:
        size = 14 if heading else 10.5
        lines = wrap(text, 45 if heading else 74) or [""]
        self.room(0.074 if heading else 0.032)
        for line in lines:
            self.room(0.03)
            self.text(0.07, self.y, line, size, TEAL if heading or url else INK, heading, url)
            self.y += 0.028 if heading else 0.021
        self.y += 0.009

    def metrics(self, doc: Document) -> None:
        self.text(0.07, self.y, doc.title, 24, INK, True)
        self.y += 0.05
        self.paragraph(doc.subtitle)
        self.y += 0.012
        for i, (label, value, unit) in enumerate(doc.metrics):
            self.room(0.047)
            assert self.fig
            self.fig.add_artist(
                Rectangle(
                    (0.07, 1 - self.y - 0.042),
                    0.86,
                    0.042,
                    color="#eaf4f3" if i % 2 == 0 else "#f5f8fa",
                )
            )
            self.text(0.085, self.y + 0.012, label, 10)
            self.text(0.46, self.y + 0.009, num(value), 12, TEAL, True)
            self.text(0.64, self.y + 0.012, unit, 9, MUTED)
            self.y += 0.044
        self.y += 0.024

    def figure(self, item: Artwork) -> None:
        self.room(0.407)
        assert self.fig
        axis = self.fig.add_axes((0.065, 1 - self.y - 0.323, 0.87, 0.323))
        axis.imshow(mpimg.imread(BytesIO(item.png), format="png"))
        axis.axis("off")
        self.y += 0.328
        self.paragraph(item.caption)
        self.y += 0.006


def printable(doc: Document, g: Guide, art: dict[str, Artwork]) -> bytes:
    stream = BytesIO()
    metadata: Data = {"Title": doc.title, "Creator": "RNA-seq Assistant", "CreationDate": None}
    with RENDER_LOCK, mpl.rc_context(STYLE), PdfPages(stream, metadata=metadata) as pdf:
        pages = Pages(pdf, g)
        pages.new()
        pages.metrics(doc)
        for title, rows in sections(doc, g, art):
            if rows is doc.methods:
                pages.new()
            pages.paragraph(title, heading=True)
            for row in rows:
                pages.paragraph(row)
        if doc.links:
            pages.paragraph(g.t("Источники", "References"), heading=True)
            for label, url in doc.links:
                pages.paragraph(label, url=url)
        available = [item for item in art.values() if item.png]
        if available:
            pages.new()
        for item in available:
            pages.figure(item)
        pages.save()
    return stream.getvalue()
