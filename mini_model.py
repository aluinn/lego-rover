"""
mini_model.py: our own tiny language model, built from scratch.

It is the same kind of machine as a large language model, a transformer, but
thousands of times smaller. It reads one letter at a time and guesses the next one:

    go forward 30 cm then turn right=f30 r90
                                    ^ from here on, the letters are the model's own

It has only ever seen the sentences in mini_data.py, so it knows nothing else.
"""

from pathlib import Path

import torch
import torch.nn as nn
import torch.nn.functional as F

MODEL_FILE = Path(__file__).parent / "mini_model.pt"

# Every letter the model knows. A letter's place in this list is its number.
END, ANSWER, UNKNOWN = "\n", "=", "~"   # the end, "now answer", and any letter not in the list
LETTERS = END + ANSWER + UNKNOWN + " abcdefghijklmnopqrstuvwxyz0123456789.,:;?!'-°"
NUMBER = {letter: i for i, letter in enumerate(LETTERS)}

LONGEST = 192   # the most letters it can look at, sentence and answer together
SIZE = {"width": 128, "layers": 4, "heads": 4}   # bigger means cleverer, but slower


def to_numbers(text):
    return [NUMBER.get(letter, NUMBER[UNKNOWN]) for letter in text]


class Layer(nn.Module):
    """One layer: first the letters look at each other, then each one thinks alone."""

    def __init__(self, width, heads):
        super().__init__()
        self.heads = heads
        self.norm1, self.norm2 = nn.LayerNorm(width), nn.LayerNorm(width)
        self.ask = nn.Linear(width, 3 * width)     # makes the queries, keys and values
        self.join = nn.Linear(width, width)
        self.think = nn.Sequential(nn.Linear(width, 4 * width), nn.GELU(), nn.Linear(4 * width, width))

    def forward(self, x):
        batch, length, width = x.shape
        query, key, value = (
            part.view(batch, length, self.heads, width // self.heads).transpose(1, 2)
            for part in self.ask(self.norm1(x)).chunk(3, dim=-1)
        )
        # is_causal: a letter may only look back, never ahead at the answer.
        looked = F.scaled_dot_product_attention(query, key, value, is_causal=True)
        x = x + self.join(looked.transpose(1, 2).reshape(batch, length, width))
        return x + self.think(self.norm2(x))


class MiniModel(nn.Module):
    def __init__(self, width, layers, heads):
        super().__init__()
        self.size = {"width": width, "layers": layers, "heads": heads}
        self.letter = nn.Embedding(len(LETTERS), width)   # what each letter means
        self.place = nn.Embedding(LONGEST, width)         # where it is in the sentence
        self.layers = nn.ModuleList(Layer(width, heads) for _ in range(layers))
        self.norm = nn.LayerNorm(width)
        self.guess = nn.Linear(width, len(LETTERS))       # a score for every possible next letter
        for part in self.modules():
            if isinstance(part, (nn.Linear, nn.Embedding)):
                nn.init.normal_(part.weight, std=0.02)

    def forward(self, numbers):
        x = self.letter(numbers) + self.place(torch.arange(numbers.shape[1], device=numbers.device))
        for layer in self.layers:
            x = layer(x)
        return self.guess(self.norm(x))

    @torch.no_grad()
    def write(self, sentence):
        """Write the answer, always taking the likeliest letter. So the same words give the same answer."""
        numbers = to_numbers(sentence.lower().replace("’", "'").strip() + ANSWER)
        start = len(numbers)
        while len(numbers) < LONGEST:
            scores = self(torch.tensor([numbers]))[0, -1]
            numbers.append(int(scores.argmax()))
            if LETTERS[numbers[-1]] == END:
                break
        return "".join(LETTERS[i] for i in numbers[start:]).strip()

    def parameters_count(self):
        return sum(part.numel() for part in self.parameters())


def save(model, about, path=MODEL_FILE):
    weights = {name: part.cpu() for name, part in model.state_dict().items()}
    torch.save({"size": model.size, "weights": weights, "about": about}, path)


def load(path=MODEL_FILE):
    """Load the trained model. Returns the model, and how it was trained."""
    # weights_only means the file can hold numbers and words, but never code.
    saved = torch.load(path, map_location="cpu", weights_only=True)
    model = MiniModel(**saved["size"])
    model.load_state_dict(saved["weights"])
    return model.eval(), saved["about"]
