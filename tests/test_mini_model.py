"""Our own tiny model: how it is put together. These need PyTorch, but no trained model."""

import pytest

torch = pytest.importorskip("torch", reason="pip install -r requirements.txt")

from model import mini_model
from model import mini_train
from model.mini_data import LONGEST_SENTENCE, examples
from model.mini_model import ANSWER, END, LETTERS, LONGEST, UNKNOWN, MiniModel

TINY = {"width": 16, "layers": 1, "heads": 2}
MANY = examples(seed=11, count=5000)


def test_it_knows_every_letter_it_is_taught():
    used = {letter for sentence, answer in MANY for letter in sentence + answer}
    assert used <= set(LETTERS)
    assert not used & {END, ANSWER, UNKNOWN}  # these three have special meanings


def test_the_longest_sentence_and_answer_fit():
    longest_answer = max(len(answer) for _, answer in MANY)
    assert LONGEST_SENTENCE + len(ANSWER) + longest_answer + len(END) <= LONGEST


def test_only_the_answer_is_marked():
    reads, nexts = mini_train.to_tensors([("go on 5", "f5"), ("back", "?far")])
    for row, (sentence, answer) in enumerate([("go on 5", "f5"), ("back", "?far")]):
        read = "".join(LETTERS[i] for i in reads[row]).rstrip(END)
        marked = "".join(LETTERS[i] for i in nexts[row] if i != mini_train.IGNORE)
        assert read == sentence + ANSWER + answer
        assert marked == answer + END


def test_a_letter_cannot_look_ahead():
    model = MiniModel(**TINY).eval()
    first = torch.tensor([mini_model.to_numbers("go forward 30=f30")])
    second = first.clone()
    second[0, -3:] = torch.tensor(mini_model.to_numbers("b99"))
    with torch.no_grad():
        assert torch.allclose(model(first)[0, :-3], model(second)[0, :-3])


@pytest.mark.parametrize("sentence", ["", "go", "GO FORWARD 30 CM", "¿fly? 🙂 “now”", "x" * 500])
def test_it_always_writes_something_short(sentence):
    code = MiniModel(**TINY).eval().write(sentence)
    assert isinstance(code, str) and len(code) <= LONGEST


def test_the_same_words_always_give_the_same_answer():
    model = MiniModel(**TINY).eval()
    assert model.write("turn left") == model.write("turn left") == model.write("  Turn LEFT ")


def test_training_saves_a_model_that_can_be_loaded(tmp_path):
    path, said = tmp_path / "tiny.pt", []
    mark = mini_train.train(steps=3, size=TINY, path=path, exam_every=2, exam_size=50, say=lambda text, **_: said.append(text))
    model, about = mini_model.load(path)
    assert 0 <= mark <= 1 and about["exam"] == round(mark, 4)
    assert model.size == TINY and about["parameters"] == model.parameters_count()
    assert isinstance(model.write("go forward 10 cm"), str)
    assert "exam" in said[-1]
    assert path.with_suffix(".csv").read_text().splitlines()[0].startswith("step,sentences,exam_percent")


def test_the_exam_is_never_taught():
    exam = examples(mini_train.EXAM_SEED, 300)
    supply = mini_train.lessons(seed=mini_train.EXAM_SEED, exam=exam)  # the same seed, so it would meet them all
    taught = {sentence for _ in range(32) for sentence, _ in next(supply)}
    assert not taught & {sentence for sentence, _ in exam}


@pytest.mark.skipif(not mini_model.MODEL_FILE.exists(), reason="not trained yet: python -m model.mini_train")
@pytest.mark.parametrize("sentence, code", [
    ("roll ahead 24 cm", "f24"), ("swivel left by 60 degrees", "l60"), ("travel backwards 70 cm", "b50 b20"),
])
def test_the_saved_model_can_drive(sentence, code):
    model, about = mini_model.load()
    assert model.write(sentence) == code
    assert about["parameters"] == model.parameters_count()
