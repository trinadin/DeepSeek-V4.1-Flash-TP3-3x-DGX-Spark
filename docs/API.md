# API examples

The engine speaks the OpenAI-compatible API on `:8600`. There is no API key
and no TLS in the process; treat it as a management-LAN service or put a
proxy in front. `SERVED_MODEL_NAME` is `main` in the shipped config.

## Models

```sh
curl -s http://HEAD_IP:8600/v1/models
```

The payload lists the served alias(es). Use the exact `id` in requests.

## Chat, non-streaming

```sh
curl -s http://HEAD_IP:8600/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{"model":"main","messages":[{"role":"user","content":"Reply with the single word: ready"}],"max_tokens":8,"temperature":0}'
```

`temperature: 0` is the deterministic path used by the gates. A short reply
returns `finish_reason: "stop"`; a capped reply returns `"length"`.

## Chat, streaming (SSE)

```sh
curl -N http://HEAD_IP:8600/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{"model":"main","messages":[{"role":"user","content":"Count from 1 to 20."}],"max_tokens":64,"temperature":0,"stream":true}'
```

Each event is `data: {...}`; the terminal event is `data: [DONE]`. Parse
`choices[0].delta.content` (and `reasoning_content` when the parser emits it)
until the terminal event.

## Tool calls

```sh
curl -s http://HEAD_IP:8600/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{"model":"main","messages":[{"role":"user","content":"What is the weather in Dallas? Use the weather tool."}],"tools":[{"type":"function","function":{"name":"weather","description":"Current weather","parameters":{"type":"object","properties":{"city":{"type":"string"}},"required":["city"]}}}],"tool_choice":"auto","max_tokens":128,"temperature":0}'
```

The response carries `choices[0].message.tool_calls`; the `TOOL_CALL_PARSER`
is `deepseek_v41`, so the model's tool syntax is parsed into that field. A
tool result can be sent back as a `role: "tool"` message with the matching
`tool_call_id`.

## Vision

```sh
curl -s http://HEAD_IP:8600/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{"model":"main","messages":[{"role":"user","content":[{"type":"text","text":"Describe this image."},{"type":"image_url","image_url":{"url":"data:image/png;base64,<BASE64>"}}]}],"max_tokens":128,"temperature":0}'
```

The image cap is 1024 (`LIMIT_MM`), with an image-cache ceiling of 0.5 GiB
per process; a larger image is processed without caching, never refused.
The prompt must contain the image token/placeholder expected by the
processor; the model's own template inserts it for the standard content
array. Vision counting drifts at large batch sizes.

## Reasoning content

`REASONING_PARSER=deepseek_v41` strips the model's reasoning wrapper into
`choices[0].message.reasoning_content`; the visible answer is
`choices[0].message.content`. Both fields can be present; clients should
render `content` and treat `reasoning_content` as optional.

## Errors and limits

- HTTP 400 for malformed JSON or an unknown model id.
- HTTP 500 for an engine-side failure; check `logs head`.
- The context window is `CTX=1048576`; a request whose prompt plus
  `max_tokens` exceeds it is rejected rather than silently truncated.
- `MAX_NUM_SEQS=12` is a live-sequence cap; excess requests wait, they are
  not rejected.
- A new generation request can also be held at the API server's front door
  for up to 180 s while `MemAvailable` is below 1200 MiB (the shipped
  admission gate); it is a delay, not a rejection. `/health` and `/metrics`
  still answer during a hold.
- `/health` is liveness; a 200 does not prove generation. `/metrics` carries
  the scheduler counters.
