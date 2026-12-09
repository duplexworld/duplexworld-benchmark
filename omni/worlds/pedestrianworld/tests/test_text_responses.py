# the text agent reads both the message and the function calls of a Responses reply, and the street-sound note is gone
from types import SimpleNamespace as NS

from pedestrianworld.call.text import AstraAgent, TextEpisode, read_responses, to_responses_input, to_responses_tools


def test_a_reply_with_words_and_a_tool_call_keeps_both():
    r = NS(output=[NS(type="reasoning"),
                   NS(type="message", content=[NS(type="output_text", text="Heading to the corner now.")]),
                   NS(type="function_call", call_id="c1", name="get_directions", arguments='{"to": "s1"}')],
           usage=NS(input_tokens=1000, input_tokens_details=NS(cached_tokens=200), output_tokens=100))
    agent = AstraAgent()
    out = read_responses(r, agent)
    assert out["text"] == "Heading to the corner now."
    assert out["calls"] == [{"id": "c1", "name": "get_directions", "args": {"to": "s1"}}]
    assert abs(out["usd"] - (800 * 10 + 200 * 1 + 100 * 50) / 1e6) < 1e-12 and agent.usd == out["usd"]


def test_the_chat_history_becomes_responses_items():
    msgs = [{"role": "system", "content": "sys"},
            {"role": "user", "content": [{"type": "text", "text": "hi"}, {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,AA", "detail": "high"}}]},
            {"role": "assistant", "content": "ok", "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "zoom_map", "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": "c1", "name": "zoom_map", "content": "{\"ok\": true}"}]
    items = to_responses_input(msgs)
    assert items[0] == {"role": "system", "content": "sys"}
    assert items[1]["content"][1] == {"type": "input_image", "image_url": "data:image/jpeg;base64,AA", "detail": "high"}
    assert items[2] == {"role": "assistant", "content": "ok"}
    assert items[3] == {"type": "function_call", "call_id": "c1", "name": "zoom_map", "arguments": "{}"}
    assert items[4] == {"type": "function_call_output", "call_id": "c1", "output": "{\"ok\": true}"}
    assert to_responses_tools([{"type": "function", "function": {"name": "zoom_map", "description": "d", "parameters": {"type": "object"}}}]) == \
        [{"type": "function", "name": "zoom_map", "description": "d", "parameters": {"type": "object"}}]


def test_no_street_sound_note_in_text_mode():
    assert TextEpisode.CUE_POLICY == "audio-only cues not delivered, scored"
    assert "_cues" not in TextEpisode.__dict__   # the base Episode's cue firing only; nothing is added to the agent's inbox
