# API

The reference serves an OpenAI-compatible HTTP API on the head at port `8600`.
The endpoint is not authenticated; place it behind the site's own gateway if it
is exposed beyond a trusted network.

## Discovery and health

| endpoint | use |
|---|---|
| `GET /health` | process health; 200 when the API process is up |
| `GET /v1/models` | served model IDs and context metadata |
| `GET /metrics` | Prometheus metrics, including KV capacity and concurrency |
| `POST /v1/chat/completions` | chat completion |
| `POST /tokenize` | tokenizer check used by the live protocol |

```sh
curl -s http://spark-head:8600/health
curl -s http://spark-head:8600/v1/models
curl -s http://spark-head:8600/metrics | grep -E 'kv_cache_|num_requests'
```

`/v1/models` returns three entries for the same checkpoint:

- `uncensored` — the stock name, first in the alias list;
- `main` — the stable alias carried from earlier releases;
- `deepseek-v4.1-flash` — the model name used by the reference-style probes.

The JSON context length is `1048576` for the entry.

## Chat

```sh
curl -s http://spark-head:8600/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{
    "model": "main",
    "messages": [{"role": "user", "content": "Reply with the single word: ok"}],
    "max_tokens": 32,
    "temperature": 0,
    "chat_template_kwargs": {"thinking": false}
  }'
```

- **Thinking.** The reference's default is thinking on; the thinking content is
  returned in the `reasoning` field on the message (some clients expose it as
  `reasoning_content`). Streaming emits reasoning deltas before content. For a
  short exact answer, either turn thinking off with the template kwargs or give
  the request enough `max_tokens` for the reasoning plus the answer. A 32-token
  budget often finishes inside reasoning and shows no content.
- **Sampling.** The launch override sets the defaults to `temperature: 1.0` and
  `top_p: 1.0`; pass explicit values for deterministic or greedy runs. The
  determinism gate used a constrained prompt and repeated requests.
- **Limits.** `max_model_len` is 1,048,576; `max_num_seqs` is 64. The KV budget
  is 4.03 GB (4,228,453 tokens), so four full-1M requests fit with margin. The
  layer sets `--max-num-batched-tokens 4096` and one renderer tokenizer thread.
- **Tools.** The reference enables the DeepSeek V4.1 tool-call parser and auto
  tool choice; `tool_calls` and `finish_reason` follow the OpenAI shape. The
  recipe's validation includes a 14-check capability battery and a live
  protocol check; it is not an exhaustive tool-schema test.
- **Images.** The reference config keeps `--limit-mm-per-prompt {"image":67}`
  and `--mm-processor-cache-gb 0`. The published 2.1.0 validation is text-only;
  vision is carried by the reference config but not re-tested here.

## Metrics

The fields used by the validation are `kv_cache_size_tokens` (4,228,453) and
`kv_cache_max_concurrency` (~4.03). The engine also exposes the standard vLLM
request, queue and token counters. A guard stop on a rank makes `/health` fail;
`/metrics` may be unreachable at the same time. Check both endpoints and the
container state when diagnosing a failed request.

## Errors

The reference returns the usual HTTP statuses: 400 for a malformed request,
404 for an unknown model ID, 422 for a schema error where applicable, and 5xx
when the engine process is unavailable or the request exceeds a runtime limit.
A request whose prompt exceeds the 1M context fails at admission; split or
shorten it. A request stopped by the memory guard appears as a connection error
or 5xx, with the guard line in the node's journal. A request held below the
admission floor waits rather than failing; the hold is logged by the memory
layer.
