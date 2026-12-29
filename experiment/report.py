"""
report.py: puts the newest results into a Word file, ready to copy into a paper.

It holds graphs, real Word tables and captions. The captions are numbered by Word
itself, so the numbers correct themselves when you paste them into your own paper:
select everything (Cmd+A), then press F9 (or fn+F9).
"""

import io
from datetime import datetime

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

from experiment import graphs
from experiment.scoring import BY_HAND

HEADINGS = {"simulator": "In the simulator", "real": "On the real rover"}
LONGEST_TABLE = 30  # a longer one is better in Excel

METHOD = [
    "Scores come from ordinary code that checks what the rover did, not what the model said it did.",
    "Ambiguous instructions pass if the rover stays still and the reply asks a question. Impossible ones pass if it "
    "stays still and the reply says it can't. That is a check for certain words.",
    "The simulator moves exactly as told and has no distance sensor, so it tests understanding and not driving.",
    f"On the real rover, a person measured every move. A try passed if the plan was right and each distance was within "
    f"{BY_HAND['drive'][0]} cm or {BY_HAND['drive'][1]:.0%}, and each turn within {BY_HAND['turn'][0]}° or "
    f"{BY_HAND['turn'][1]:.0%}, whichever was larger. The score was shown only after the measurements were saved.",
    "The keyword baseline is a short program with no language model, for comparison.",
    "Many instructions are close to sentences the mini model was trained on. For mini-0.8m, 16 of the 20 main and 28 of "
    "the 40 extra ones are one word away from a training sentence.",
    "Claude, an AI, helped write both the instructions and the mini model's training sentences. People who have seen "
    "neither will word things in other ways, and the mini model may do worse with them.",
    "This is a small test, so small differences may be luck.",
]


def newest(runs):
    """The newest run of the main instructions, and of the extra ones, that have any tries."""
    found = [next((run for run in runs if run["set"] == which and run["done"]), None) for which in ("main", "extra")]
    return [run for run in found if run]


def build(everything):
    """The Word file, as bytes. everything comes from results.all_runs()."""
    document = _new_document()
    document.add_heading("Rover experiment: results", 0)
    document.add_paragraph(
        f"Made on {datetime.now():%-d %B %Y} from the newest saved results. "
        "Copy any graph, table or caption into your paper."
    )
    for mode, heading in HEADINGS.items():
        document.add_heading(heading, 1)
        runs = everything[mode]["runs"]
        if not newest(runs):
            document.add_paragraph("Nothing has been measured here yet.")
            continue
        for run in newest(runs):
            document.add_heading(f"{run['set'].capitalize()} instructions, {graphs.day(run)}", 2)
            if run["done"] < run["planned"]:
                document.add_paragraph(f"This run is not finished: {run['done']} of {run['planned']} tries have been made.")
            if mode == "real":
                document.add_paragraph(_real_facts(run))
            for graph in graphs.for_run(run, mode, everything):
                if graph.name not in ("score-in-every-run", "learning"):  # these two come once, below
                    _add_graph(document, graph)
        document.add_heading("Every run so far", 2)
        _add_graph(document, graphs.every_run(runs, mode))
    lesson = graphs.learning()
    if lesson:
        document.add_heading("Training the mini model", 1)
        _add_graph(document, lesson)
    document.add_heading("How it was tested", 1)
    for line in METHOD:
        document.add_paragraph(line, style="List Bullet")

    file = io.BytesIO()
    document.save(file)
    return file.getvalue()


def _real_facts(run):
    words = f"The model's plan was right in {run['plans_right']} of {run['done']} tries."
    if run["void"]:
        words += (f" {run['void']} more {'try was' if run['void'] == 1 else 'tries were'} not counted. "
                  "The reasons are in the raw data.")
    return words


# ---- the parts of a Word file ----------------------------------------------------------

def _new_document():
    document = Document()
    page = document.sections[0]
    page.page_width, page.page_height = Cm(21), Cm(29.7)  # A4
    page.left_margin = page.right_margin = page.top_margin = page.bottom_margin = Cm(2.5)
    looks = {  # size, space before, space after
        "Normal": (11, 0, 8), "Title": (24, 0, 12), "Heading 1": (16, 18, 6), "Heading 2": (13, 12, 4),
        "Caption": (10, 6, 14), "List Bullet": (11, 0, 4),
    }
    for name, (size, before, after) in looks.items():
        style = document.styles[name]
        style.font.name, style.font.size, style.font.color.rgb = "Arial", Pt(size), RGBColor(0x19, 0x19, 0x19)
        fonts = style.element.get_or_add_rPr().get_or_add_rFonts()
        for key in list(fonts.attrib):
            if "Theme" in key:
                del fonts.attrib[key]  # or the theme's font would win
        style.paragraph_format.space_before, style.paragraph_format.space_after = Pt(before), Pt(after)
        style.paragraph_format.keep_with_next = name in ("Title", "Heading 1", "Heading 2")
    document.styles["Caption"].font.bold = False
    document.settings.element.find(qn("w:zoom")).set(qn("w:percent"), "100")  # the blank file leaves this out
    document.core_properties.title = "Rover experiment: results"
    document.core_properties.author = ""
    return document


def _add_graph(document, graph):
    line = document.add_paragraph()
    line.alignment = WD_ALIGN_PARAGRAPH.CENTER
    line.paragraph_format.keep_with_next = True  # the caption stays on the same page
    picture = line.add_run().add_picture(io.BytesIO(graphs.picture(graph)), width=Cm(16))
    picture._inline.docPr.set("descr", graph.caption)  # read out by a screen reader
    _add_caption(document, "Figure", graph.caption)
    if len(graph.rows) <= LONGEST_TABLE:
        _add_caption(document, "Table", f"{graph.title}: the numbers.", above_table=True)
        _add_table(document, graph)
    else:
        document.add_paragraph(f"All {len(graph.rows)} numbers behind this graph are on the results page, "
                               "under “Numbers (CSV)”.")


def _add_caption(document, label, text, above_table=False):
    """ "Figure 1. ..." with a number that Word keeps up to date."""
    line = document.add_paragraph(style="Caption")
    line.paragraph_format.keep_with_next = above_table
    if above_table:
        line.paragraph_format.space_after = Pt(4)
    line.add_run(f"{label} ").bold = True
    so_far = sum(paragraph.text.startswith(f"{label} ") for paragraph in document.paragraphs
                 if paragraph.style.name == "Caption")
    field = OxmlElement("w:fldSimple")
    field.set(qn("w:instr"), f" SEQ {label} \\* ARABIC ")
    number = line.add_run(str(so_far))
    number.bold = True
    field.append(number._r)
    line._p.append(field)
    line.add_run(". ").bold = True
    line.add_run(text)


def _add_table(document, graph):
    table = document.add_table(rows=1, cols=len(graph.columns), style="Table Grid")
    table.autofit = False
    numbers = sum(_is_number(value) for value in graph.rows[0])
    narrow = Cm(2.6)  # for numbers. The words share the rest of the 16 cm
    wide = narrow if numbers == len(graph.columns) else (Cm(16) - numbers * narrow) // (len(graph.columns) - numbers)
    for column, cell, value in zip(table.columns, table.rows[0].cells, graph.rows[0]):
        column.width = cell.width = narrow if _is_number(value) else wide
    for cell, words, below in zip(table.rows[0].cells, graph.columns, graph.rows[0]):
        _fill(cell, words, bold=True, to_the_right=_is_number(below))
    repeat = OxmlElement("w:tblHeader")  # show the headings again if the table runs onto a new page
    table.rows[0]._tr.get_or_add_trPr().append(repeat)
    for row in graph.rows:
        cells = table.add_row().cells
        for cell, value in zip(cells, row):
            _fill(cell, f"{value:,.1f}" if isinstance(value, float) else f"{value:,}" if _is_number(value) else value,
                  to_the_right=_is_number(value))
    document.add_paragraph().paragraph_format.space_after = Pt(6)


def _is_number(value):
    return isinstance(value, (int, float))


def _fill(cell, words, bold=False, to_the_right=False):
    line = cell.paragraphs[0]
    line.paragraph_format.space_after = Pt(2)
    line.paragraph_format.space_before = Pt(2)
    line.alignment = WD_ALIGN_PARAGRAPH.RIGHT if to_the_right else WD_ALIGN_PARAGRAPH.LEFT
    run = line.add_run(words)
    run.bold, run.font.size = bold, Pt(9.5)
