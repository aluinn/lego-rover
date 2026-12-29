"""The graphs, their numbers and the Word file. All the results here are made up, in temporary folders."""

import csv
import io

import pytest
from docx import Document
from PIL import Image

from experiment import evaluate
from experiment import graphs
from experiment import report
from experiment import results
from experiment.measure import Measuring
from experiment.scoring import EXTRA_FILE, load_instructions


class SameEveryTime:
    """A pretend model that gets a few instructions right."""

    def write(self, words):
        return {"go forward 30 cm": "f30", "back up 15 cm": "b15", "turn right": "r90"}.get(words, "?what")


def measure_some(folder, tries):
    """Pretend to score the real rover. tries is a list of (asked, measured, whether it counts)."""
    measuring = Measuring("mini-test", folder / "real")
    measuring.begin("main", 1)
    for asked, measured, counts in tries:
        measuring.go()
        measuring.plan = [asked]
        measuring.moves = [{"asked": asked, "measured": measured}]
        measuring.reply = "Done."
        measuring.ended()
        measuring.save() if counts else measuring.do_not_count("It was bumped")
        measuring.next()


@pytest.fixture
def folder(tmp_path):
    evaluate.evaluate(load_instructions(), ["mini", "baseline"], 2, tmp_path / "simulator",
                      mini=("mini-test", SameEveryTime()), say=lambda text: None)
    return tmp_path


@pytest.fixture
def measured(folder):
    measure_some(folder, [
        (("forward", 30), ("forward", 29), True),
        (("backward", 15), ("backward", 99), False),   # bumped, so it must not be in any graph
        (("backward", 15), ("forward", 14), True),     # went the wrong way
        (("right", 90), ("right", 80), True),          # too far out
    ])
    return folder


def graphs_of(folder, mode):
    everything = results.all_runs(folder)
    return {graph.name: graph for graph in graphs.for_run(everything[mode]["runs"][0], mode, everything)}


def test_the_numbers_match_the_saved_results(folder):
    found = graphs_of(folder, "simulator")
    totals = results.all_runs(folder)["simulator"]["runs"][0]["totals"]
    last = {row[1]: row[2:4] for row in found["score-by-type"].rows if row[0] == "All"}
    assert last == {name: [totals[driver]["passed"], totals[driver]["scored"]]
                    for driver, name in (("mini", "Mini model, simulator"), ("baseline", "Keyword baseline"))}
    assert "20 main instructions were each tried 2 times" in found["score-by-type"].caption
    assert "repeated tries always match" in found["score-by-type"].caption


def test_the_simulator_never_shows_real_rover_graphs(folder):
    assert set(graphs_of(folder, "simulator")) == {"score-by-type", "score-in-every-run", "learning"}


def test_real_moves_are_drawn_as_they_were_measured(measured):
    found = graphs_of(measured, "real")
    assert [row[2:] for row in found["asked-and-measured-distance"].rows] == [
        ["forward", 30, 29, -1], ["backward", 15, -14, -29],  # the wrong way is below zero
    ]
    assert "2 measured drives" in found["asked-and-measured-distance"].caption
    assert "went the wrong way" in found["asked-and-measured-distance"].caption
    assert [row[2:] for row in found["asked-and-measured-turn"].rows] == [["right", 90, 80, -10]]
    assert "1 measured turn," in found["asked-and-measured-turn"].caption


def test_real_and_simulated_scores_are_compared_fairly(measured):
    """Only the instructions tried in both places, and never added together."""
    graph = graphs_of(measured, "real")["simulator-and-real"]
    assert [row for row in graph.rows if row[0] == "All"] == [
        ["All", "Mini model, simulator", 6, 6, 100.0], ["All", "Mini model, real rover", 1, 3, 33.3],
    ]
    assert "same 3 main instructions" in graph.caption


def test_another_model_is_not_compared(measured):
    for path in (measured / "simulator").glob("*.csv"):
        path.write_text(path.read_text().replace("mini-test", "mini-other"))
    assert "simulator-and-real" not in graphs_of(measured, "real")


def test_only_tries_that_did_not_count_gives_no_graphs(tmp_path):
    measure_some(tmp_path, [(("forward", 30), ("forward", 3), False)])
    assert graphs_of(tmp_path, "real") == {}
    assert Document(io.BytesIO(report.build(results.all_runs(tmp_path))))  # and the Word file still works


@pytest.mark.parametrize("mode", ["simulator", "real"])
def test_every_graph_can_be_drawn_and_read_by_excel(measured, mode):
    for graph in graphs_of(measured, mode).values():
        image = Image.open(io.BytesIO(graphs.picture(graph)))
        assert image.width == 1890 and image.height > 700
        text = graphs.numbers(graph)
        assert text.startswith(b"\xef\xbb\xbf")  # without this, Excel gets ° wrong
        lines = list(csv.reader(io.StringIO(text.decode("utf-8-sig"))))
        assert lines[0] == graph.columns and len(lines) == len(graph.rows) + 1


def test_too_many_runs_says_so(folder):
    run = results.all_runs(folder)["simulator"]["runs"][0]
    graph = graphs.every_run([run] * 12, "simulator")
    assert len({row[0] for row in graph.rows}) == graphs.MOST_RUNS and "Only the newest 10" in graph.caption


def test_the_learning_graph_uses_the_real_record():
    rows = graphs.learning().rows
    assert rows[-1] == [2_560_000, 98.0] and len(rows) == 10


@pytest.mark.parametrize("contents", [None, "", "step,sentences\n1,2\n", "sentences,exam_percent\nx,y\n"])
def test_no_training_record_means_no_graph(tmp_path, contents):
    path = tmp_path / "mini_model.csv"
    if contents is not None:
        path.write_text(contents)
    assert graphs.learning(path) is None


# ---- the Word file --------------------------------------------------------------------------

def words_in(document):
    return [paragraph.text for paragraph in document.paragraphs]


def test_the_word_file_has_graphs_tables_and_numbered_captions(measured):
    (path,) = (measured / "simulator").glob("*.csv")
    path.rename(path.with_name("2026-01-01-000000.csv"))  # files are named by the second, so keep them apart
    evaluate.evaluate(load_instructions(EXTRA_FILE), ["mini"], 1, measured / "simulator",
                      mini=("mini-test", SameEveryTime()), which="extra", say=lambda text: None)
    document = Document(io.BytesIO(report.build(results.all_runs(measured))))
    captions = [line.text for line in document.paragraphs if line.style.name == "Caption"]
    figures = [line for line in captions if line.startswith("Figure")]
    assert len(document.inline_shapes) == len(figures) == 9
    assert document.element.xml.count("SEQ Figure") == 9
    assert len(document.tables) == sum(line.startswith("Table") for line in captions)
    assert any("1 more try was not counted" in line for line in words_in(document))


def test_the_word_file_says_when_nothing_was_measured(folder):
    lines = words_in(Document(io.BytesIO(report.build(results.all_runs(folder)))))
    assert lines[lines.index("On the real rover") + 1] == "Nothing has been measured here yet."
