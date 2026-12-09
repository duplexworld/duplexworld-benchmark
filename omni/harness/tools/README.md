# Tools format (`duplexworld-tools/1`)

Every tool is written once, in this neutral format. When a call starts, the harness converts the list into
whatever the agent under test accepts, so every agent gets the same tool text. The format is the same for agent and
user tools, in the harness and in every world.

## Where tool files live

Every tools folder, in the harness and in each world, has the same three subfolders: `shared/` (tools given in
both modes), `audio_visual/` (only when the setting `audio_visual` is true) and `voice/` (only when it is false).
A folder exists only when it holds tools. A call gets `shared/` plus the folder of its mode.

| file | holds |
|---|---|
| `duplex-world-omni/tools/<mode>/agent/tools.json` | agent tools every world shares |
| `duplex-world-omni/tools/<mode>/user/tools.json` | user tools every world shares |
| `<world>/tools/<mode>/agent/tools.json` | that world's agent tools |
| `<world>/tools/<mode>/user/tools.json` | that world's user tools |

`<mode>` is `shared`, `audio_visual` or `voice`. The world's settings (for example `zoom`) say which of the mode's
tools a call gets; the tools files hold no setting logic.

## The file

```json
{
 "format": "duplexworld-tools/1",
 "tools": [
  {
   "name": "write_range",
   "description": "Write a rectangular block of values or formulas into one sheet, starting at one cell. ...",
   "parameters": {
    "type": "object",
    "properties": {
     "sheet": {"type": "string", "description": "Exact name of the sheet tab, as shown on the tab."},
     "top_left": {"type": "string", "description": "A1 address of the top-left cell of the block, for example B2."},
     "tsv": {"type": "string", "description": "The block as tab-separated text."}
    },
    "required": ["sheet", "top_left", "tsv"]
   },
   "background": true,
   "returns_image": false
  }
 ]
}
```

Every tool carries every field; there are no defaults.

| field | meaning |
|---|---|
| `format` | always `duplexworld-tools/1`; it changes only when this format changes |
| `name` | lowercase letters, digits and underscores, starting with a letter, at most 64 characters, so every API accepts it unchanged |
| `description` | the only explanation the model gets of the tool; the same words go to every agent |
| `parameters` | always an object schema, also for a tool with no inputs: `{"type": "object", "properties": {}, "required": []}` |
| `background` | `true`: the agent may keep talking while the tool runs, and the result arrives later. `false`: the agent waits for the result |
| `returns_image` | `true` when the result carries a picture (zoom) |

### Schema keywords

Allowed, because every API and chat template we target reads them the same way: `type` (`object`, `string`,
`number`, `integer`, `boolean`, `array`), `properties`, `required`, `description`, `enum` (strings), `items`,
`minItems`, `maxItems`, `minimum`, `maximum`.

Not allowed: `$ref` and `$defs`, `oneOf`, `anyOf`, `allOf`, `additionalProperties`, `format`, `pattern`, `default`,
`nullable`, or a list of types. A choice between kinds of input is written as one string with an `enum` or a
description that names the forms it takes.

## Converting for an agent (the adapter)

Each agent family has one small adapter. It changes the packaging, never the name, the description or the
parameters.

| agent family | tools are passed as | `parameters` becomes | `background` | `returns_image` |
|---|---|---|---|---|
| Gemini Live | setup field `tools: [{"functionDeclarations": [...]}]` | `parametersJsonSchema` | `"behavior": "NON_BLOCKING"` when true, `"BLOCKING"` when false | the picture goes inside the function response |
| OpenAI Realtime | session `tools: [{"type": "function", "name", "description", "parameters"}]` | `parameters` | no flag: use the queued fallback below | text result, then the picture as the next image input |
| OpenAI Chat Completions (also the user simulators on GPT 6 Luna) | `tools: [{"type": "function", "function": {"name", "description", "parameters"}}]` | `parameters` | no flag: use the queued fallback | text result, then the picture in the next user message |
| Anthropic Messages | `tools: [{"name", "description", "input_schema"}]` | `input_schema` | no flag: use the queued fallback | the picture inside the tool result |
| Open models whose chat template supports tools (Hugging Face `apply_chat_template(..., tools=[...])`) | the Chat Completions list above, rendered by the model's own template | `parameters` | queued fallback | text result, then the picture as the next image input |
| Open models whose template has no tools support (check each model card: MiniCPM-o, VITA, Freeze-Omni and others) | the list as one JSON block in the system prompt, under a fixed instruction that says how to call a tool | `parameters` | queued fallback | text result, then the picture as the next image input |

For the last two rows, tool calls are read from the text the model writes alongside its speech, in the form its
template defines (for example `<tool_call>{"name": "...", "arguments": {...}}</tool_call>` for Qwen-style
templates), or in the form the fixed instruction defines. The fixed instruction is part of the adapter and is the
same for every such model. A model that writes no text at all cannot call tools; record that as a capability gap
rather than working around it.

### Fallbacks

- **Queued fallback** (an agent without a background mode, for a tool with `background: true`): the harness answers
 the call at once with `{"status": "queued"}` and sends `{"status": "completed", ...}` as a new message when the
 action finishes. The tool descriptions already describe this contract, so the agent sees the same behaviour on
 every API.
- **Picture after the result** (an agent that cannot take a picture inside a tool result): the harness answers the
 call with a short text result, then sends the picture as the agent's next image input.

## Adding a new agent

1. Write the adapter: the neutral list into the agent's tool shape (the table above).
2. Map `background` and `returns_image`, or use the two fallbacks.
3. Read the agent's tool calls back into `{"name", "arguments"}` and check the arguments against `parameters` before
 running the tool.
4. Test that every tool of every world converts and reads back with the same name, description and parameters.
5. Save in the run record the exact tool text the agent received.
