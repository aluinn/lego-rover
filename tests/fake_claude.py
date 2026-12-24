"""
A pretend Claude API.

The tests use the real Anthropic SDK, but its requests go to this class instead
of the internet. So they need no API key, cost nothing, and still check the
exact requests that would be sent.
"""

import copy
import json
import time

import anthropic
import httpx2


class FakeClaude:
    """
    Give it the replies to send, in order. Each can be:
      "some words"              the model says this and finishes
      ("forward", {"cm": 30})   the model calls this tool
      a number, such as 401     the API answers with this error
      a dictionary              anything else, used exactly as it is
    """

    def __init__(self, *replies, slow=0):
        self.replies = list(replies)
        self.slow = slow        # seconds to wait before each reply
        self.requests = []      # what was sent, as Python dictionaries
        self.headers = []
        self.client = anthropic.Anthropic(
            api_key="not-a-real-key",
            max_retries=0,
            http_client=httpx2.Client(transport=httpx2.MockTransport(self._answer)),
        )

    def _answer(self, request):
        self.requests.append(json.loads(request.content))
        self.headers.append(request.headers)
        time.sleep(self.slow)
        reply = self.replies.pop(0)
        number = len(self.requests)
        if isinstance(reply, int):
            body = {"type": "error", "error": {"type": "error", "message": "the reason"}}
            return httpx2.Response(reply, json=body)

        message = {
            "id": f"msg_{number}", "type": "message", "role": "assistant", "model": "a-model",
            "stop_sequence": None, "usage": {"input_tokens": 100, "output_tokens": 20},
        }
        # Real replies can start with thinking, which must be sent back unchanged.
        thinking = {"type": "thinking", "thinking": "", "signature": f"signature-{number}"}
        if isinstance(reply, str):
            message |= {"stop_reason": "end_turn", "content": [thinking, {"type": "text", "text": reply}]}
        elif isinstance(reply, tuple):
            name, inputs = reply
            call = {"type": "tool_use", "id": f"toolu_{number}", "name": name, "input": inputs}
            message |= {"stop_reason": "tool_use", "content": [thinking, call]}
        else:
            message |= copy.deepcopy(reply)
        return httpx2.Response(200, json=message)

    def results(self):
        """Every tool result the model was sent, oldest first, as (text, failed)."""
        last = self.requests[-1]["messages"]
        return [
            (block["content"], block["is_error"])
            for message in last if message["role"] == "user" and isinstance(message["content"], list)
            for block in message["content"]
        ]
