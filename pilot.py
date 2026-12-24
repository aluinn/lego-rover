"""
pilot.py: lets a language model drive the rover.

The model never touches the motors. It can only ask for one of the tools below,
and each tool is one of the Rover methods. This file checks the request, runs it,
and tells the model what really happened. Then the model asks for the next one.

The limits come from safety.py, so the model cannot talk its way past them.
"""

import json
import queue
import threading

import anthropic

import config
from safety import (
    MAX_CM,
    MAX_DEGREES,
    MAX_MOVES,
    MIN_CM,
    MIN_DEGREES,
    MoveRefused,
    SensorNotReady,
    check_cm,
    check_degrees,
)

MAX_REPLIES = 25       # most replies from the model for one instruction
MAX_TOKENS = 16000     # longest single reply, including its thinking
EFFORT = "medium"      # how hard the model thinks: low, medium, high, xhigh or max
REPLY_SECONDS = 60     # how long to wait for one reply
KEEP_MESSAGES = 60     # start a fresh conversation once it is longer than this

INSTRUCTIONS = f"""\
You drive a small LEGO rover by calling tools. A person types instructions and watches it move.

What the rover can do:
- Drive forward or backward, from {MIN_CM} to {MAX_CM} cm in each call.
- Turn on the spot, from {MIN_DEGREES} to {MAX_DEGREES} degrees in each call. Positive is right (clockwise) and negative is left.
- Stop, report its status, and read a distance sensor if one is attached.
It has no camera, arm or speaker. It cannot see objects, pick things up or sense edges.

How to follow an instruction:
- Do what was asked, in the order it was asked, and nothing more.
- "Turn right" or "turn left" with no angle means 90 degrees. "Turn around" means 180 degrees.
- For a distance above {MAX_CM} cm or a turn above {MAX_DEGREES} degrees, use several moves. You have {MAX_MOVES} moves for each instruction. If it needs more than that, say so and do not start.
- If something you need is missing or unclear, such as how far to go, ask one short question and do not move.
- If the rover cannot do it, say why and do not move.
- A tool result says what really happened. If a move was refused or cut short, do not simply try it again. Stop and tell the person.
- When you are done, say what the rover did in one or two short sentences of plain text. Only state what the tool results show."""


def _tool(name, description, **inputs):
    """Describe one tool in the form the Claude API expects."""
    return {
        "name": name,
        "description": description,
        "strict": True,  # the API makes sure every input is there and is a number
        "input_schema": {
            "type": "object",
            "properties": {key: {"type": "number", "description": text} for key, text in inputs.items()},
            "required": list(inputs),
            "additionalProperties": False,
        },
    }


TOOLS = [
    _tool("forward", "Drive straight forward, then stop. Returns how far it went.",
          cm=f"How far, in centimetres. From {MIN_CM} to {MAX_CM}."),
    _tool("backward", "Drive straight backward, then stop. Returns how far it went.",
          cm=f"How far, in centimetres. From {MIN_CM} to {MAX_CM}."),
    _tool("turn", "Turn on the spot, then stop. Returns how far it turned.",
          degrees=f"How far, in degrees. Positive is right (clockwise), negative is left. "
                  f"The size must be from {MIN_DEGREES} to {MAX_DEGREES}."),
    _tool("stop", "Stop the motors now. Every move already stops by itself at the end."),
    _tool("read_distance", "Read the distance sensor, in centimetres. It only looks straight ahead, "
                           "and only about 25 cm. Says so if no sensor is attached."),
    _tool("status", "Report the rover's estimated position and heading since the start, its battery "
                    "and what is attached."),
]

# The tools that move the rover: the name of the input, and how to check it.
MOVES = {
    "forward": ("cm", check_cm),
    "backward": ("cm", check_cm),
    "turn": ("degrees", check_degrees),
}


def _as_command(name, inputs):
    """Write a tool call the way it looks in Python, such as forward(30)."""
    values = [f"{value:g}" if type(value) in (int, float) else repr(value) for value in inputs.values()]
    return f"{name}({', '.join(values)})"


def _in_words(name, value):
    """Say what a move means, such as "Turn left 90°", so it is easy to approve."""
    if name == "turn":
        return f"Turn {'right' if value > 0 else 'left'} {abs(value):g}°"
    return f"Go {name} {value:g} cm"


class Cancelled(Exception):
    """STOP was pressed, so the rest of the plan must not happen."""


class PilotError(Exception):
    """The plan had to end early. The message says why, in plain English."""


class NoKey(Exception):
    """There is no API key, so Claude cannot be used."""


def make_client():
    """Connect to Claude with your API key."""
    key = config.api_key()
    if key is None:
        raise NoKey("Claude needs an API key.")
    if not key.isascii() or not key.isprintable() or " " in key:
        # Check here, because an error message further on could contain the key.
        raise NoKey("That does not look like an API key. Copy and paste it again.")
    return anthropic.Anthropic(api_key=key, timeout=REPLY_SECONDS)


class Pilot:
    """
    One rover, and the conversation with the model that drives it.

    This one is for Claude. MiniPilot in mini_pilot.py is for our own model, and
    shares _use and _move, so both have the same approvals, limits and STOP.
    """

    NOT_APPROVED = "Not approved by the person, so nothing moved. Ask what they would like instead."

    def __init__(self, rover):
        self.rover = rover
        self._messages = []
        self._moves = 0
        self.tokens = {"input": 0, "output": 0}  # used by the last instruction

    def forget(self):
        """Start a new conversation next time."""
        self._messages = []

    def follow(self, instruction, client, model, tell, may_move, cancelled):
        """
        Carry out one instruction. Returns the model's last words.

        client              the Anthropic client (a stand-in, in the tests)
        tell(kind, text)    called with each thing that happens
        may_move(command, words)   asks before each move: True or False
        cancelled()         True once STOP has been pressed

        The conversation is kept afterwards, so you can answer a question the
        model asked. If the plan is cancelled or fails, it is forgotten, so the
        model can never pick up an old plan where it left off.
        """
        if len(self._messages) > KEEP_MESSAGES:
            self.forget()
        self._moves = 0
        self.tokens = {"input": 0, "output": 0}
        self._messages.append({"role": "user", "content": instruction})
        try:
            return self._loop(client, model, tell, may_move, cancelled)
        except BaseException:
            self.forget()
            raise

    def _loop(self, client, model, tell, may_move, cancelled):
        for _ in range(MAX_REPLIES):
            reply = self._ask(client, model, cancelled)
            # Everything goes back exactly as it came, including the model's
            # thinking. The API refuses a conversation that has been edited.
            self._messages.append({"role": "assistant", "content": reply.content})

            self.tokens["input"] += reply.usage.input_tokens
            self.tokens["output"] += reply.usage.output_tokens

            words = "".join(block.text for block in reply.content if block.type == "text").strip()
            usage = {
                "model": reply.model,
                "input_tokens": reply.usage.input_tokens,
                "output_tokens": reply.usage.output_tokens,
            }
            if reply.stop_reason == "end_turn":
                words = words or "Done, but the model had nothing to say."
                tell("model", words, **usage)
                return words
            if reply.stop_reason != "tool_use":
                raise PilotError(_why_it_ended(reply))
            if words:
                tell("model", words, **usage)

            # We ask for one tool at a time. If more ever arrive, only run the first.
            results = []
            for call in (block for block in reply.content if block.type == "tool_use"):
                if results:
                    text, failed = "Not run. Call one tool at a time.", True
                else:
                    text, failed = self._use(call.name, call.input, tell, may_move, cancelled)
                results.append({
                    "type": "tool_result", "tool_use_id": call.id, "content": text, "is_error": failed,
                })
            self._messages.append({"role": "user", "content": results})
        raise PilotError("The model was going round in circles, so its plan was ended.")

    def _ask(self, client, model, cancelled):
        """Send the conversation and wait for the reply, without holding up STOP."""
        answer = queue.Queue()
        messages = list(self._messages)

        def ask():
            try:
                answer.put(client.messages.create(
                    model=model,
                    max_tokens=MAX_TOKENS,
                    system=INSTRUCTIONS,
                    tools=TOOLS,
                    tool_choice={"type": "auto", "disable_parallel_tool_use": True},
                    output_config={"effort": EFFORT},
                    messages=messages,
                ))
            except Exception as error:
                answer.put(error)

        threading.Thread(target=ask, daemon=True).start()
        while True:
            if cancelled():
                raise Cancelled()  # if a reply still arrives, nobody will read it
            try:
                reply = answer.get(timeout=0.05)
            except queue.Empty:
                continue
            if isinstance(reply, Exception):
                raise reply
            return reply

    # ---- running a tool ----

    def _use(self, name, inputs, tell, may_move, cancelled):
        """Run one tool. Returns what to tell the model, and True if it failed."""
        if cancelled():
            raise Cancelled()
        command = _as_command(name, inputs)
        tell("command", command, tool=name, inputs=inputs)
        try:
            if name in MOVES:
                text, failed = self._move(name, inputs, command, may_move, cancelled)
            else:
                text, failed = self._look(name), False
        except MoveRefused as error:
            text, failed = f"{error} Nothing moved.", True
        except SensorNotReady as error:
            text, failed = str(error), True
        tell("result", text, failed=failed)

        if cancelled():
            raise Cancelled()
        if self.rover.status()["connection"] != "connected":
            raise PilotError("The rover is no longer connected, so the plan was ended.")
        return text, failed

    def _move(self, name, inputs, command, may_move, cancelled):
        if self._moves >= MAX_MOVES:
            raise MoveRefused(f"That is more than {MAX_MOVES} moves for one instruction.")
        # Check the number first, so you are never asked to approve a bad move.
        key, check_number = MOVES[name]
        value = check_number(inputs.get(key))

        if not may_move(command, _in_words(name, value)):
            if cancelled():
                raise Cancelled()
            return self.NOT_APPROVED, True

        move = getattr(self.rover, name)
        result = move(value, still_wanted=lambda: not cancelled())
        self._moves += 1
        if result.danger:
            raise PilotError(f"{result.message}. Switch the hub off if it is still moving.")
        return f"{result.message}.", not result.finished

    def _look(self, name):
        """The tools that do not move anything."""
        if name == "stop":
            self.rover.stop()
            return "The motors are stopped."
        if name == "read_distance":
            distance = self.rover.status()["distance"]
            if not distance["attached"]:
                return "No distance sensor is attached."
            cm = self.rover.read_distance()  # raises SensorNotReady if it has no reading
            return "Nothing within about 25 cm." if distance["far"] else f"About {cm:.0f} cm to whatever is ahead."
        if name == "status":
            status = self.rover.status()
            return json.dumps({
                "x_cm": status["x"],
                "y_cm": status["y"],
                "heading_degrees": status["heading"],
                "about_position": "Estimated. It started at 0, 0 facing 0. Heading 90 is right.",
                "battery_percent": status["battery"],
                "attached": status["devices"],
            })
        raise MoveRefused(f"There is no tool called {name}.")


def _why_it_ended(reply):
    return {
        "refusal": "The model declined to answer that.",
        "max_tokens": "The model's reply was too long, so its plan was ended.",
        "schema_enforcement_failed": "The model's request was garbled, so nothing was run. Try again.",
    }.get(reply.stop_reason, f"The model stopped early ({reply.stop_reason}).")
