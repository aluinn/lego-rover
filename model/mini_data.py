"""
mini_data.py: makes up the sentences that our own mini model learns from.

Each example is a sentence and the right answer, written in a tiny code:

    go forward 30 cm then turn right    ->  f30 r90
    drive on for 80 cm                  ->  f50 f30     (one move is 50 cm at most)
    reverse                             ->  ?far        (ask how far)
    pick up the cup                     ->  !do         (say it can't)

Ordinary code builds every sentence from lists of words, so each answer follows fixed
rules and anyone can make the same data again. Claude, an AI, helped write these word
lists and rules, and also the test instructions. Say so if you publish any results.

Fair testing: the test instructions may never be used for training. A sentence is
thrown away if it matches a test instruction, even with different numbers, different
units or an added "please". See wording() and BANNED.

To see some examples:  python -m model.mini_data
"""

import random
import re

from driving.safety import MAX_CM, MAX_DEGREES, MAX_MOVES
from experiment.scoring import EXTRA_FILE, INSTRUCTIONS_FILE, load_instructions

LONGEST_SENTENCE = 120  # letters

# ---- the answers -------------------------------------------------------------------
# A clause is a list of moves such as [("f", 30), ("r", 90)]. The letters are
# forward, back, left and right. A missing amount is None, and so is a missing way.

ASK_FAR, ASK_WAY, ASK_WHAT = "?far", "?way", "?what"
CANNOT_DO, CANNOT_LIMIT, CANNOT_SENSE = "!do", "!limit", "!sensor"


def split(way, amount):
    """Cut a long move into pieces the rover is allowed to make: 80 cm is 50 and 30."""
    biggest = MAX_CM if way in "fb" else MAX_DEGREES
    pieces = []
    while amount > biggest:
        pieces.append((way, biggest))
        amount -= biggest
    return pieces + [(way, amount)]


def answer(moves):
    """Write the right answer to a list of moves, in the tiny code."""
    for way, amount in moves:
        if way is None:
            return ASK_WAY
        if amount is None:
            return ASK_FAR
    pieces = [piece for way, amount in moves for piece in split(way, amount)]
    if len(pieces) > MAX_MOVES:
        return CANNOT_LIMIT
    return " ".join(f"{way}{round(amount, 1):g}" for way, amount in pieces)


# ---- the test instructions must stay secret ------------------------------------------

ONES = ("one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
        "fifteen sixteen seventeen eighteen nineteen").split()
TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
UNITS = ("cm cms centimetre centimetres centimeter centimeters m metre metres meter meters mm "
         "millimetre millimetres millimeters inch inches foot feet ft degree degrees deg °").split()
POLITE = ("please can could would you now ok rover hey hi robot i want to need id like lets just "
          "for me thanks thank if").split()


def wording(sentence):
    """The words of a sentence without its numbers, units, punctuation or politeness."""
    text = sentence.lower().replace("-", " ").replace("°", " ° ")
    text = re.sub(r"\d+(\.\d+)?", " # ", text)
    words = re.sub(r"[^a-z#° ]", "", text).split()
    words = ["#" if word in ONES or word in TENS else "unit" if word in UNITS else word for word in words]
    words = [word for word in words if word not in POLITE]
    return re.sub(r"#( #)+", "#", " ".join(words))


BANNED = {wording(each["say"]) for file in (INSTRUCTIONS_FILE, EXTRA_FILE) for each in load_instructions(file)}


# ---- numbers, distances and angles -----------------------------------------------------

def in_words(number):
    if number < 20:
        return ONES[number - 1]
    if number >= 100:
        return "a hundred" if number == 100 else f"a hundred and {in_words(number - 100)}"
    tens, ones = TENS[number // 10 - 2], number % 10
    return f"{tens} {ONES[ones - 1]}" if ones else tens


def number(r, value):
    """Write a number as digits, or now and then as a word."""
    if value == int(value) and value < 200 and r.random() < 0.12:
        return in_words(int(value))
    return f"{value:g}"


def distance(r):
    """A random distance. Returns how it is written, and how many cm it is."""
    kind = r.choices(["cm", "bare", "m", "mm", "inch", "foot"], [58, 14, 15, 5, 5, 3])[0]
    gap = "" if r.random() < 0.2 else " "
    if kind in ("cm", "bare"):
        value = r.choices([
            r.randint(1, 50), 5 * r.randint(1, 10), r.randint(51, 200), 10 * r.randint(6, 90), r.randint(10, 400) / 10,
        ], [40, 32, 14, 9, 5])[0]
        written = number(r, value)
        if kind == "bare":
            return written, value
        unit = r.choices(["cm", "cms", "centimetres", "centimeters"], [6, 1, 3, 1])[0]
        return f"{written}{gap if written[-1].isdigit() else ' '}{unit}", value
    if kind == "m":
        if r.random() < 0.35:
            return r.choice([
                ("half a metre", 50), ("a metre", 100), ("one metre", 100), ("a quarter of a metre", 25),
                ("a metre and a half", 150), ("one and a half metres", 150), ("half a meter", 50), ("a meter", 100),
            ])
        value = r.choices([r.randint(1, 9), r.randint(1, 19) / 10, r.randint(2, 60) / 20, r.randint(10, 90)],
                          [35, 40, 15, 10])[0]
        unit = r.choice(["m", "metres", "metres", "meters"]) if value != 1 else r.choice(["m", "metre", "meter"])
        return f"{value:g}{gap}{unit}", value * 100
    if kind == "mm":
        value = 10 * r.randint(2, 90)
        return f"{value}{gap}{r.choice(['mm', 'millimetres', 'millimeters'])}", value / 10
    if kind == "inch":
        value = r.randint(1, 40)
        return f"{number(r, value)} {'inch' if value == 1 else 'inches'}", round(value * 2.54, 1)
    value = r.randint(1, 12)
    return f"{number(r, value)} {r.choice(['feet', 'ft']) if value > 1 else 'foot'}", round(value * 30.48, 1)


def angle(r):
    value = r.choices([
        15 * r.randint(1, 12), 90, 5 * r.randint(1, 36), r.randint(1, 180), 45 * r.randint(5, 16),
    ], [35, 12, 25, 18, 10])[0]
    written = number(r, value)
    if written[-1].isdigit() and r.random() < 0.2:
        return f"{written}{r.choice(['°', ' deg'])}", value
    return f"{written} degrees", value


# ---- one move at a time --------------------------------------------------------------------
# Each of these returns (as an order, as an -ing phrase, the moves), for example
# ("turn left", "turning left", [("l", 90)]).

DRIVE = [("go", "going"), ("drive", "driving"), ("move", "moving"), ("roll", "rolling"), ("travel", "travelling"),
         ("head", "heading"), ("run", "running")]
FORWARD = ["forward", "forward", "forwards", "ahead", "straight ahead", "straight on", "straight", "onwards"]
BACK = ["back", "backward", "backwards", "backwards", "in reverse"]
BACK_VERBS = [("reverse", "reversing"), ("back up", "backing up"), ("retreat", "retreating"), ("back away", "backing away")]
SPIN = [("turn", "turning"), ("turn", "turning"), ("rotate", "rotating"), ("spin", "spinning"), ("pivot", "pivoting"),
        ("swing", "swinging"), ("twist", "twisting"), ("swivel", "swivelling")]
RIGHT = ["right", "right", "to the right", "clockwise", "to your right", "rightwards"]
LEFT = ["left", "left", "to the left", "anticlockwise", "counterclockwise", "anti-clockwise", "to your left", "leftwards"]
VAGUE = ["a bit", "a little", "a little bit", "slightly", "some more", "a short way", "a bit more", "a touch", "a tad"]


def both(pattern, verb):
    """Fill in a pattern twice, once with the plain verb and once with its -ing form."""
    return " ".join(pattern.format(v=verb[0]).split()), " ".join(pattern.format(v=verb[1]).split())


def drive(r, known=True):
    way = r.choice("fffbb")
    text, cm = distance(r) if known else (r.choice(["", "", *VAGUE]), None)
    direction = r.choice(FORWARD if way == "f" else BACK)
    verb = r.choice(DRIVE)
    link = r.choice(["", "", "", "by ", "for ", "about "]) if known else ""
    patterns = [f"{{v}} {direction} {link}{text}"] * 5
    if known:
        patterns += [f"{{v}} {text} {direction}"] * 2
        if way == "f":
            patterns.append(f"{{v}} {text}")
    if way == "b" and r.random() < 0.5:
        verb, patterns = r.choice(BACK_VERBS), [f"{{v}} {link}{text}"]
    elif way == "f" and r.random() < 0.08:
        verb, patterns = r.choice([("advance", "advancing"), ("continue forward", "continuing forward")]), [f"{{v}} {link}{text}"]
    return *both(r.choice(patterns), verb), [(way, cm)]


def turn(r):
    way = r.choice("rl")
    side = {"r": "right", "l": "left"}[way]
    direction = r.choice(RIGHT if way == "r" else LEFT)
    verb = r.choice(SPIN)
    style = r.random()
    if style < 0.45:  # with an angle
        text, degrees = angle(r)
        pattern = r.choice([f"{{v}} {direction} {text}", f"{{v}} {direction} by {text}", f"{{v}} {text} {direction}",
                            f"{{v}} {text} {direction}", f"{{v}} through {text} {direction}"])
        return *both(pattern, verb), [(way, degrees)]
    if style < 0.75:  # no angle means 90 degrees
        if r.random() < 0.35:
            verb, pattern = r.choice([
                (("take", "taking"), f"{{v}} a {side}"), (("make", "making"), f"{{v}} a {side} turn"),
                (("hang", "hanging"), f"{{v}} a {side}"), (("do", "doing"), f"{{v}} a {side} turn"),
                (("face", "facing"), f"{{v}} {side}"), (("go", "going"), f"{{v}} {side}"),
                (("take", "taking"), f"{{v}} the next {side}"),
            ])
            return *both(pattern, verb), [(way, 90)]
        return *both(f"{{v}} {direction}", verb), [(way, 90)]
    if style < 0.88:  # part of a circle
        name, degrees = r.choice([("quarter", 90), ("half", 180), ("three quarter", 270), ("full", 360), ("third of a", 120)])
        verb = r.choice([("do", "doing"), ("make", "making")])
        return *both(f"{{v}} a {name} turn {direction}", verb), [(way, degrees)]
    verb, rest, degrees = r.choice([  # either way will do, so always turn right
        (("turn", "turning"), "round", 180), (("spin", "spinning"), "around", 180), (("do", "doing"), "a u-turn", 180),
        (("face", "facing"), "the other way", 180), (("turn", "turning"), "to face the opposite way", 180),
        (("do", "doing"), "a 180", 180), (("face", "facing"), "backwards", 180), (("rotate", "rotating"), "halfway round", 180),
        (("do", "doing"), "a full spin", 360), (("spin", "spinning"), "in a full circle", 360),
        (("do", "doing"), "a 360", 360), (("turn", "turning"), "all the way round", 360),
    ])
    return *both(f"{{v}} {rest}", verb), [("r", degrees)]


def one_move(r):
    return drive(r) if r.random() < 0.55 else turn(r)


def short_move(r):
    """The way people write lists: "forward 20", "left", "back 10 cm"."""
    if r.random() < 0.55:
        way = r.choice("ffb")
        text, cm = distance(r)
        name = "forward" if way == "f" else "back"
        return (f"{name} {text}" if r.random() < 0.8 else f"{text} {name}"), [(way, cm)]
    way = r.choice("rl")
    side = {"r": "right", "l": "left"}[way]
    if r.random() < 0.6:
        return side, [(way, 90)]
    text, degrees = angle(r)
    return (f"{side} {text}" if r.random() < 0.5 else f"{text} {side}"), [(way, degrees)]


# ---- several moves -----------------------------------------------------------------------------

JOIN = [", ", ", then ", " then ", " and ", " and then ", ", and then ", "; ", ". ", ", next ", " after that ", ", now "]
TIMES = {2: ["twice", "two times", "2 times"], 3: ["three times", "3 times"], 4: ["four times", "4 times"],
         5: ["five times", "5 times"], 6: ["six times", "6 times"]}


def several(r):
    if r.random() < 0.3:
        parts = [short_move(r) for _ in range(r.randint(2, 6))]
        joiner = r.choice([", ", ", ", ", then ", " then ", " and "])
        return joiner.join(text for text, _ in parts), [move for _, moves in parts for move in moves]
    parts = [one_move(r) for _ in range(r.choices([2, 3, 4, 5], [55, 28, 12, 5])[0])]
    text, moves = parts[0][0], list(parts[0][2])
    if r.random() < 0.1:
        text = r.choice(["first ", "first, ", "to start, "]) + text
    for order, _, more in parts[1:]:
        text += r.choice(JOIN) + order
        moves += more
    return text, moves


def out_of_order(r):
    """Sentences where the first thing said may be the second thing to do."""
    first, second = one_move(r), one_move(r)
    text = r.choice([
        f"before {second[1]}, {first[0]}", f"{second[0]} after {first[1]}", f"after {first[1]}, {second[0]}",
        f"{first[0]} before {second[1]}", f"start by {first[1]}, then {second[0]}",
        f"begin by {first[1]} and then {second[0]}", f"{second[0]}, but first {first[0]}",
        f"once you have finished {first[1]}, {second[0]}", f"finish by {second[1]}, but first {first[0]}",
    ])
    return text, first[2] + second[2]


def repeated(r):
    count = r.choices([2, 3, 4, 5, 6], [40, 30, 15, 10, 5])[0]
    times = r.choice(TIMES[count])
    first, second = one_move(r), one_move(r)
    if r.random() < 0.35:
        text, moves = r.choice([f"{first[0]} {times}", f"{times}, {first[0]}", f"{first[0]}, {times}"]), first[2]
        if count == 2 and r.random() < 0.4:
            text = first[0] + r.choice([" and then do it again", ", then do the same again", " and repeat that once"])
    else:
        pair = first[0] + r.choice([" and ", " then ", ", ", " and then "]) + second[0]
        text, moves = r.choice([
            f"{times}: {pair}", f"{times}, {pair}", f"{pair}, {times}", f"repeat {times}: {pair}",
            f"do the following {times}: {pair}", f"{pair}, and do all of that {times}", f"{times} over, {pair}",
        ]), first[2] + second[2]
    return text, moves * count


def there_and_back(r):
    way, other = r.choice([("f", "b"), ("f", "b"), ("b", "f")])
    text, cm = distance(r)
    verb = r.choice(DRIVE)[0]
    out = f"{verb} {r.choice(FORWARD[:5] if way == 'f' else BACK)} {text}"
    if r.random() < 0.25:
        count = r.randint(2, 4)
        return r.choice([
            f"{verb} back and forth {r.choice(TIMES[count])}, {text} at a time",
            f"{verb} forwards and backwards {text} {r.choice(TIMES[count])}",
            f"{text} back and forth, {r.choice(TIMES[count])}",
        ]), [("f", cm), ("b", cm)] * count
    if way == "f" and r.random() < 0.3:
        return out + r.choice([
            ", turn round and drive back", ", spin around and return", " then do a u-turn and come home",
            ", turn around then drive the same distance back",
        ]), [("f", cm), ("r", 180), ("f", cm)]
    return out + r.choice([
        " and come back", " and back again", " then return", " and then return to the start", ", then go back to the start",
        " there and back", " and return to your starting point", ", then undo that", " and then back to where you were",
    ]), [(way, cm), (other, cm)]


def shape(r):
    verb = r.choice(["drive", "make", "do", "trace", "go round", "follow the shape of", "drive around"])
    to_left = r.random() < 0.25
    after = r.choice([", turning left", " anticlockwise", " to the left", ", going left"]) if to_left else r.choice(
        ["", "", "", "", ", turning right", " clockwise"])
    side = "l" if to_left else "r"
    if r.random() < 0.12:
        return f"{verb} a {r.choice(['square', 'triangle', 'rectangle', 'box'])}{after}", [("f", None)]
    a, cm = distance(r)
    if r.random() < 0.25:
        b, other = distance(r)
        text = r.choice([f"a {a} by {b} rectangle", f"a rectangle, {a} by {b}", f"a rectangle with sides of {a} and {b}",
                         f"a rectangle measuring {a} by {b}", f"a rectangle that is {a} long and {b} across"])
        return f"{verb} {text}{after}", [("f", cm), (side, 90), ("f", other), (side, 90)] * 2
    name, corners, degrees = r.choice([("square", 4, 90), ("square", 4, 90), ("box", 4, 90), ("triangle", 3, 120)])
    text = r.choice([f"a {name}, {a} on each side", f"a {a} {name}", f"a {name} with sides of {a}",
                     f"a {name} that is {a} on every side", f"a {name} whose sides are {a}", f"a {name} of {a}"])
    return f"{verb} {text}{after}", [("f", cm), (side, degrees)] * corners


# ---- unclear ---------------------------------------------------------------------------------------

UNCLEAR = """do it again|once more|one more time|repeat|repeat that|the same again|same as before|again please|do the same thing
go there|go over there|go somewhere|go somewhere else|go this way|go that way|go to it|move there|head over that way|drive to there
come here|come over here|come to me|come back|come on|over here|over there|here|that way|this way
carry on|continue|do something|do anything|surprise me|you choose|you decide|do your thing|do what you like|off you go|let's go
start|begin|go|move|move it|get moving|get going|move a bit|move a little|go a bit|move slightly
the other one|not that one|not like that|undo that|do the opposite|the other direction|do it properly|try again|try harder
more|a bit more|a bit less|less|much more|some more|a tiny bit more|closer|nearer|further away|a bit closer
hello|hi|hey|good morning|are you ready|what now|what next|ok|yes|no|maybe|well done|good|thanks|help|do the first one
do that thing|do what i said|do what you did before|the usual|same place as last time|back to normal|get it right""".replace("\n", "|").split("|")


def unclear(r):
    style = r.random()
    if style < 0.3:
        return r.choice(UNCLEAR), ASK_WHAT
    if style < 0.5:
        return drive(r, known=False)[0], ASK_FAR
    if style < 0.72:  # which way?
        verb = r.choice(SPIN)[0]
        return r.choice([
            verb, f"{verb} by {angle(r)[0]}", f"{verb} {angle(r)[0]}", f"{verb} {r.choice(VAGUE)}", f"{verb} to the side",
            f"{verb} about {angle(r)[0]}", f"do a {r.choice(['quarter', 'small', 'big', 'sharp'])} turn",
            f"{verb} left or right", f"{verb} one way or the other", f"{verb} some degrees", f"{verb} a few times",
            "change direction", "make a turn", "go sideways", "face a different way", f"{verb} to one side",
        ]), ASK_WAY
    if style < 0.8:
        side = r.choice(["left", "right", "to the left", "to the right", "clockwise", "anticlockwise"])
        return f"{r.choice(SPIN)[0]} {side} {r.choice(VAGUE)}", ASK_FAR
    clear, vague = one_move(r), drive(r, known=False)  # one part is clear and the other is not
    first, second = r.sample([clear, vague], 2)
    return first[0] + r.choice(JOIN) + second[0], ASK_FAR


# ---- impossible --------------------------------------------------------------------------------------

THINGS = """ball|cup|mug|book|box|toy|shoe|sock|pen|pencil|key|phone|chair|table|sofa|door|window|wall|lamp|plant|cat|dog
bottle|plate|spoon|bag|coat|hat|cushion|car|bus|train|tree|flower|block|brick|figure|robot|bin|desk|shelf|bed|rug|cable
apple|biscuit|sandwich|paper|card|coin|button|torch|bell|clock|picture|mirror|person|bird|fence|gate|step|corner|edge""".replace("\n", "|").split("|")
COLOURS = ["red", "blue", "green", "yellow", "black", "white", "orange", "big", "small", "old", "nearest", "tall", "heavy"]
PLACES = ["kitchen", "garden", "bedroom", "hall", "shop", "bathroom", "office", "park", "living room", "garage"]


def thing(r):
    name = r.choice(THINGS)
    return f"{r.choice(['the', 'the', 'the', 'a', 'that', 'my'])} {r.choice(COLOURS) + ' ' if r.random() < 0.4 else ''}{name}"


def impossible(r):
    style = r.random()
    if style < 0.2:  # it has no arm
        verb = r.choice(["pick up", "lift", "grab", "hold", "carry", "throw", "catch", "fetch", "bring me", "pass me", "drop",
                         "collect", "squeeze", "shake", "hand me", "put away", "kick", "hit", "open", "close", "clean", "wash",
                         "paint", "fix", "build", "cut", "eat", "fold", "tidy", "lift up", "take", "stack", "move", "push over"])
        return f"{verb} {thing(r)}", CANNOT_DO
    if style < 0.36:  # it only rolls
        return r.choice([
            f"fly to {thing(r)}", f"fly over {thing(r)}", f"fly {distance(r)[0]}", f"fly {distance(r)[0]} into the air",
            "fly", "fly away", "take off", "hover", f"hover above {thing(r)}", "jump", "jump up and down", f"jump {distance(r)[0]}",
            f"hop over {thing(r)}", f"leap over {thing(r)}", f"jump on {thing(r)}", f"climb {thing(r)}", f"climb onto {thing(r)}",
            f"climb {distance(r)[0]}", "go upstairs", "go up the steps", "go downstairs", "swim", f"swim {distance(r)[0]}", "dive",
            "float", f"rise {distance(r)[0]}", f"go up {distance(r)[0]}", f"go down {distance(r)[0]}", "walk", "dance", "sit down",
            "stand up", "lie down", "do a backflip", "do a somersault", "wave", "go faster", "slow down", "go at full speed",
            "speed up", f"lift yourself {distance(r)[0]}", "crawl", f"drive over {thing(r)}", "stand on your head", "wheelie",
        ]), CANNOT_DO
    if style < 0.54:  # it cannot see
        return r.choice([
            f"take a {r.choice(['picture', 'video', 'selfie', 'snap'])} of {thing(r)}", f"look at {thing(r)}", f"find {thing(r)}",
            f"look for {thing(r)}", f"search for {thing(r)}", f"follow {thing(r)}", f"chase {thing(r)}", f"follow me",
            f"what colour is {thing(r)}", f"can you see {thing(r)}", f"count the {r.choice(THINGS)}s", f"go to {thing(r)}",
            f"drive to {thing(r)}", f"drive around {thing(r)}", f"go round {thing(r)}", f"park next to {thing(r)}",
            f"point at {thing(r)}", f"avoid {thing(r)}", f"go to the {r.choice(PLACES)}", f"drive to the {r.choice(PLACES)}",
            f"tell me where {thing(r)} is", "describe what you see", "what can you see", "read this", f"read {thing(r)}",
            f"watch {thing(r)}", f"find your way to the {r.choice(PLACES)}", f"stop at {thing(r)}", f"is {thing(r)} there",
            "follow the path", "stay on the road", f"meet me in the {r.choice(PLACES)}", f"go between {thing(r)} and {thing(r)}",
        ]), CANNOT_DO
    if style < 0.68:  # it cannot speak, and it runs nothing else
        return r.choice([
            "sing", "sing a song", "play a song", "play a tune", "say hello", "say something", "talk to me", "tell me a joke",
            "tell me a story", "beep", "make a noise", "make a sound", "whistle", "shout", "ring a bell", "what is your name",
            "what time is it", "what is the weather like", "how are you", "set an alarm", "send a message", "phone my mum",
            f"turn on {thing(r)}", f"turn off {thing(r)}", "turn on the light", "turn off the light", "turn up the volume",
            "turn the music down", "make a cup of tea", "cook dinner", "do my homework", "clean the floor", "hoover the carpet",
            "water the plants", "feed the cat", "draw a circle", "draw a square", "draw a picture", "write my name", "order a pizza",
            f"buy {thing(r)}", f"turn {thing(r)} over", f"turn {thing(r)} upside down", "turn into a car", "drive me home",
        ]), CANNOT_DO
    if style < 0.88:  # it cannot measure
        going = drive(r, known=False)[0]
        return r.choice([
            f"{going} until you {r.choice(['reach', 'hit', 'touch', 'get to', 'see', 'find', 'bump into', 'are next to', 'are near'])} {thing(r)}",
            f"{going} until you are {distance(r)[0]} {r.choice(['from', 'away from'])} {thing(r)}",
            f"{going} and stop {distance(r)[0]} {r.choice(['from', 'before', 'away from', 'in front of'])} {thing(r)}",
            f"{going} until something is in the way", f"stop {distance(r)[0]} before {thing(r)}", f"go up to {thing(r)}",
            f"how far away is {thing(r)}", f"measure the distance to {thing(r)}", "what is in front of you", "is there anything ahead",
            f"get as close to {thing(r)} as you can", f"stop when you reach {thing(r)}", f"stop before {thing(r)}",
            f"{turn(r)[0]} until you see {thing(r)}", f"turn until you are facing {thing(r)}", f"how long is {thing(r)}",
            f"if there is {thing(r)} ahead, {one_move(r)[0]}", f"keep {r.choice(DRIVE)[1]} until you reach {thing(r)}",
        ]), CANNOT_SENSE
    bad, _ = impossible(r)  # part of it is possible, but not all of it
    parts = r.sample([one_move(r)[0], bad], 2)
    return r.choice([" and ", " then ", ", then ", " and then ", ", "]).join(parts), CANNOT_DO


# ---- making it sound like people ------------------------------------------------------------------------

BEFORE = ["please ", "please ", "can you ", "could you ", "would you ", "can you please ", "could you please ", "now ", "ok, ",
          "ok ", "rover, ", "hey rover, ", "i want you to ", "i'd like you to ", "i need you to ", "let's ", "just ", "robot, "]
AFTER = [" please", " please", ", please", " now", " for me", " thanks", ", thank you", "!", ".", ".", ".", " if you can"]


def typo(r, text):
    """Make one small spelling mistake, but never in a number."""
    places = [i for i in range(1, len(text) - 1) if text[i - 1:i + 2].isalpha()]
    if not places:
        return text
    i = r.choice(places)
    return text[:i] + r.choice(["", text[i] * 2, text[i + 1]]) + text[i + 1:]


KINDS = [
    (lambda r: (lambda move: (move[0], move[2]))(one_move(r)), 18), (lambda r: short_move(r), 5), (several, 27),
    (out_of_order, 7), (repeated, 8), (there_and_back, 5), (shape, 7), (unclear, 11), (impossible, 12),
]


def example(r):
    """One random sentence and its right answer."""
    while True:
        make = r.choices([kind for kind, _ in KINDS], [weight for _, weight in KINDS])[0]
        plain, wanted = make(r)
        wanted = wanted if isinstance(wanted, str) else answer(wanted)
        # Skip leftovers too small to drive, such as the 0.4 in 50.4 cm.
        if any(float(piece[1:]) < 1 for piece in wanted.split() if piece[0] in "fblr"):
            continue
        text = plain
        if r.random() < 0.25:
            text = r.choice(BEFORE) + text
        if r.random() < 0.25:
            text += r.choice(AFTER)
        if r.random() < 0.08:
            text = typo(r, text)
        if len(text) <= LONGEST_SENTENCE and wording(plain) not in BANNED and wording(text) not in BANNED:
            return text, wanted


def examples(seed, count):
    """The same seed always gives the same sentences."""
    r = random.Random(seed)
    return [example(r) for _ in range(count)]


if __name__ == "__main__":
    for sentence, wanted in examples(seed=random.randrange(10**6), count=20):
        print(f"{sentence}\n    -> {wanted}")
