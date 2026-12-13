---
title: "LLM Router"
subtitle: "Open-source AI gateway for routing requests across language models"
slug: "llm-router"
description: "LLM Router is an AI gateway you run in your own infrastructure. It offers an OpenAI-compatible interface and an Anthropic endpoint for local engines and cloud APIs, with configurable plugins, data protection, load balancing, and usage accounting."
icon: "router"
status: "Open Source · Apache-2.0"
version: "v1.1 · REST API & SDK"
tags: ["AI Gateway", "vLLM", "Ollama", "Anthropic", "PII Masking", "Load Balancing", "Guardrails", "Agentic Routing", "Kubernetes", "Self-Hosted"]
actions:
  - {label: "Official website (llm-router.cloud)", href: "https://llm-router.cloud", style: primary}
  - {label: "GitHub (radlab-dev-group)", href: "https://github.com/radlab-dev-group/llm-router", style: quiet}
  - {label: "Technical documentation", href: "https://llm-router.cloud/docs/", style: quiet}
  - {label: "PyPI (radlab-llm-router)", href: "https://pypi.org/project/radlab-llm-router/", style: quiet}
---

## What is LLM Router?

**LLM Router** is an open-source AI gateway running in your own infrastructure — on local servers, in private clouds, or in air-gapped environments. It sits between your applications and the model providers you configure.

Applications use one **OpenAI-compatible API** or the native **Anthropic `/v1/messages`** endpoint. The gateway forwards requests to local engines such as **vLLM**, **Ollama**, **llama.cpp**, and **LM Studio**, or to cloud providers including **OpenAI**, **Anthropic**, **Google Vertex AI**, **AWS Bedrock**, and **Azure OpenAI**. Along the way, it can apply authentication, data masking, guardrails, and routing rules. Pipeline stages are enabled through configuration. A typed **Python SDK** (`radlab-llm-router` on PyPI) with sync and async clients ships alongside the REST API.

---

## Key Capabilities

### 1. One Interface for Models
The gateway supports endpoints including `/v1/chat/completions`, `/v1/responses`, and `/v1/embeddings`, as well as `/v1/messages` for Anthropic clients and native Ollama routes such as `/api/chat` and `/api/embed`. Built-in utilities add health and version probes, model listings, a language-aware prompt library, and endpoints for query rewriting, cited RAG answers, translation, polarity detection, and text simplification. Responses can stream via SSE. Models, providers, and gateway behaviour are set in a configuration file and environment variables.

### 2. Configurable Plugin Pipeline
Plugins let you enable and arrange request-processing stages without changing application code. Ordered pipelines (maskers → guardrails → utilities) are composed from environment variables:

* **PII masking:** `fast_masker` is a local regex masker with **30+ rule types**, including checksum-validated Polish identifiers (PESEL, NIP, KRS, REGON, IBAN); `pii_masker` calls a remote **ML NER service** for context-aware detection, with an in-memory cache for repeated texts.
* **Guardrails:** `nask_guard` (NASK-PIB **HerBERT-PL-Guard**) and `sojka_guard` (SpeakLeash **Bielik-Guard-0.1B**) check requests before the model is called; the first unsafe verdict short-circuits the pipeline.
* **Semantic routing:** With `model: "auto"`, `simple_semantic_routing` scores intent and complexity against an ordered model pool, while `semantic_biencoder_routing` matches the request against FAISS-indexed embedding targets (`google/embeddinggemma-300m`) and records the chosen target and similarity.
* **Agentic routing:** `agentic_routing_codex` routes **Codex CLI** traffic (trigger `auto_codex`) by work mode — plan, implement, test, git review, code review, debug, thread titles, compaction — through a deterministic cascade with an optional embedding layer; it fails open and can keep shared session memory in Redis. `agentic_routing_claude_code` maps the versioned model IDs **Claude Code** sends (fable / opus / sonnet / haiku tiers) onto the models you serve.
* **Knowledge & RAG:** the `agentic_knowledge` layer injects verified fixes, dead ends, mined recipes, and repository documentation retrieved from a semantic search engine, and can escalate a looping agent to a stronger model; `langchain_rag` retrieves document chunks from a FAISS vector store; `codex_mcp_compat` restores namespaced MCP tool names on the way back.
* **Extensions:** all pipelines are registry-based, so you can register and chain your own plugins.

```bash
export LLM_ROUTER_MASKING_STRATEGY_PIPELINE="fast_masker,pii_masker"
export LLM_ROUTER_FORCE_MASKING=1
export LLM_ROUTER_FORCE_GUARDRAIL_REQUEST=1
export LLM_ROUTER_UTILS_PLUGINS_PIPELINE="simple_semantic_routing"
```

### 3. Load Balancing Strategies
A strategy chooses a **provider for the requested model** when more than one provider serves it:

1. **`balanced` (default):** Selects the provider used least often for that model.
2. **`weighted`:** Distributes requests according to configured, static provider weights.
3. **`dynamic_weighted` (beta):** Adjusts weights using observed latency.
4. **`first_available`:** Grants exclusive use of the first available provider; requires Redis for coordination between workers.
5. **`first_available_optim`:** Prefers hosts that have already loaded the model to avoid repeated loading; uses Redis.
6. **`first_available_optim_nworkers`:** Allows up to `nworkers` concurrent requests per provider and selects the provider with the fewest occupied slots; Redis coordinates the leases.

See the [load balancing strategy documentation](https://github.com/radlab-dev-group/llm-router/blob/main/llm_router_api/docs/LB_STRATEGIES.md) for full behaviour and requirements.

Usage counters for `balanced` live in Redis, so every Gunicorn worker and every replica shares them; when Redis is unavailable, the strategy degrades to in-process counters.

### 4. Availability & Traffic Control
* **Provider errors:** The gateway tries other providers **of the same model** first. Only when that model cannot serve the request can a separately configured `fallback_model` take over. This is not a balancing strategy or an automatic switch to a cloud model.
* **Failover budget:** The failover chain is bounded by an attempt count and a wall-clock deadline (`LLM_ROUTER_REQUEST_DEADLINE`, default twice `LLM_ROUTER_EXTERNAL_TIMEOUT`), so a chain of hanging providers cannot hold a request open indefinitely.

### 5. Token Usage & Cost Accounting
Every answer is counted, streamed or not. Prometheus receives `llm_router_tokens_total` and `llm_router_cost_usd_total`, priced from the `pricing` block of the provider that answered, and a per-key ledger in Redis tracks what a key has spent this month — readable through `GET /api/usage` and `llm-router usage show`, and enforced by the `budget_monthly_tokens` gate.

### 6. Security & Access Control
* **API keys:** Authentication uses keys with per-endpoint permissions; out of the box only `/metrics` and `/health` are public.
* **Rate limits:** Redis-backed sliding-window request limits are applied per key and client IP, returning `Retry-After` on 429 responses.
* **Error sanitization:** Error messages returned to callers are stripped of internal IPs, hostnames, URLs, and ports, while server-side logs keep the full, unsanitized exception.

### 7. Observability & Auditing
* **Prometheus:** When enabled, `/metrics` exposes provider call, error, retry, and token counters as well as latency histograms; a ready-to-import Grafana dashboard ships in the repository.
* **GPG audit logs:** Masking and guardrail decisions can be stored as encrypted entries under `logs/auditor/`, with scripts for key generation and decryption.

### 8. Operations: CLI, Web UIs & Kubernetes
* **`llm-router` CLI:** Manage API keys, endpoint policies, and rate-limit presets, anonymize text, and read the usage ledger from the command line.
* **Companion web UIs (`llm-router-web`):** the Config Manager (port 8081) for multi-user model configuration with snapshot history and restore, and the Anonymizer (port 8082) with regex, ML, and hybrid anonymization modes plus streaming chat.
* **Kubernetes:** a Helm chart with a bundled Redis sub-chart, ConfigMap-mounted model configuration, readiness and liveness probes, and a non-root container image. The project supports Python 3.10–3.14.

---

## Quickstart

LLM Router runs as a Docker container and connects to OpenAI clients through a changed `base_url`. Support for individual API features also depends on the selected model provider.

### 1. Run via Docker

This example assumes a vLLM server running on the host on port `8000`, serving a model named `llama-3.1-8b`. The router does not start the model for you. Save this as `config.json`:

```json
{
  "local_models": {
    "llama-3.1-8b": {
      "providers": [{
        "id": "local-vllm",
        "api_host": "http://host.docker.internal:8000/",
        "api_token": "",
        "api_type": "vllm",
        "model_path": "llama-3.1-8b",
        "input_size": 4096,
        "weight": 1.0,
        "nworkers": 1
      }]
    }
  },
  "active_models": {"local_models": ["llama-3.1-8b"]}
}
```

```bash
docker run -d \
  --name llm-router \
  -p 127.0.0.1:5555:8080 \
  --add-host=host.docker.internal:host-gateway \
  -e LLM_ROUTER_SERVER_PORT=8080 \
  -e LLM_ROUTER_MODELS_CONFIG=/srv/cfg.json \
  -v "$(pwd)/config.json:/srv/cfg.json:ro" \
  quay.io/radlab/llm-router:rc1
```

The `rc1` tag and variables follow the [repository's Docker instructions](https://github.com/radlab-dev-group/llm-router#-docker). The model must be reachable from the container; on Linux a backend bound only to `127.0.0.1` is not sufficient. This gateway example is localhost-only; before exposing it on a network, enable authentication and TLS as described in the [authentication documentation](https://github.com/radlab-dev-group/llm-router/blob/main/llm_router_api/docs/AUTHENTICATION.md).

For Kubernetes, the repository ships a Helm chart (`helm_charts/llm-router/`) with a bundled Redis sub-chart and the model config mounted as a ConfigMap, so providers can change without rebuilding the image.

### 2. Install as a Python Package

The gateway and its typed Python SDK (sync and async clients with automatic retries) are published on PyPI as `radlab-llm-router`:

```bash
pip install "radlab-llm-router[api,metrics]"   # core + REST API + Prometheus metrics

LLM_ROUTER_MINIMUM=1 python3 -m llm_router_api.rest_api
```

Integration boilerplates for LangChain, LlamaIndex, Haystack, OpenAI, and LiteLLM live in the repository's `examples/` directory.

### 3. Python Client (OpenAI SDK)

```python
from openai import OpenAI

# Direct your requests to LLM Router gateway
client = OpenAI(
    base_url="http://localhost:5555/v1",
    api_key="your-api-key"  # or any string if auth is disabled
)

response = client.chat.completions.create(
    model="llama-3.1-8b",
    messages=[
        {"role": "system", "content": "You are a helpful software engineering assistant."},
        {"role": "user", "content": "How do I configure resilient LLM routing?"}
    ],
    temperature=0.7,
    stream=True
)

for chunk in response:
    if chunk.choices and chunk.choices[0].delta.content:
        print(chunk.choices[0].delta.content, end="", flush=True)
```

### 4. cURL Example

```bash
curl http://localhost:5555/v1/chat/completions \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer your-api-key" \
  -d '{
    "model": "llama-3.1-8b",
    "messages": [
      {"role": "user", "content": "Hello! Explain the gateway architecture briefly."}
    ]
  }'
```

---

## Comparison with Alternatives (Differentiators)

| Feature / Capability | LLM Router | LiteLLM | Ollama (standalone) | Portkey / Cloud Gateways |
| :--- | :--- | :--- | :--- | :--- |
| **Deployment Model** | Self-hosted; air-gapped with local models and dependencies; Docker image, Helm chart, PyPI package | Self-hosted / managed services | Local model server | Open self-hosted gateway / SaaS platform |
| **PII Masking & Guardrails** | Configurable Polish plugins: FastMasker with 30+ checksum-validated rules (PESEL, NIP, KRS, IBAN), ML NER PII masker, NASK Guard (HerBERT-PL), Sójka Guard (Bielik-Guard) | Guardrail integrations including Presidio; scope depends on integration and edition | Requires an additional application layer | Guardrail integrations; scope depends on deployment and plan |
| **Routing & Load Balancing** | 6 balancing strategies (weights, worker slots, Redis coordination) plus plugin routing: intent heuristics, FAISS embeddings, and work-mode routing for Codex CLI and Claude Code | Random/weighted, latency-based, usage-based, and least-busy strategies | Serves its own models, not a multi-provider gateway | Load balancing, fallbacks, and conditional routing |
| **API & Provider Support** | OpenAI-compatible + Anthropic `/v1/messages` clients; vLLM, Ollama, LM Studio, OpenAI, Anthropic, Vertex AI, Bedrock, Azure OpenAI backends; native Python SDK (sync/async) | Unified OpenAI-compatible API for many providers; Python SDK and proxy | Ollama API / partial OpenAI compatibility | Unified API for multiple providers |
| **Security & Access Control** | Per-endpoint API-key permissions, Redis sliding-window rate limits, error-message sanitization | Virtual keys, budgets, and rate limits | None (local server) | Gateway keys and SaaS access controls |
| **Observability & Audit** | Optional Prometheus `/metrics` with a bundled Grafana dashboard, token/cost counters with a per-key usage ledger, encrypted GPG audit | Metrics, logging, and spend tracking | Server logs | Platform observability features depend on plan |
| **License** | Apache 2.0 | MIT core; enterprise features under separate terms | MIT | MIT open gateway; commercial platform separately |

LLM Router stands out through its Polish plugin ecosystem, routing built for coding agents (Codex CLI, Claude Code), and control over local infrastructure, not exclusive support for routing or self-hosting. This compares operating models, not performance benchmarks. Sources: [LLM Router](https://github.com/radlab-dev-group/llm-router), [LLM Router plugins](https://github.com/radlab-dev-group/llm-router-plugins), [LiteLLM routing](https://docs.litellm.ai/docs/routing), [Portkey gateway](https://github.com/Portkey-AI/gateway), [Ollama API compatibility](https://docs.ollama.com/api/openai-compatibility).

---

## Architecture Overview

```text
[ Client Applications & AI Agents ]
                 │ (OpenAI / Anthropic API format)
                 ▼
   ┌────────────────────────────────────────────────────────┐
   │                     LLM ROUTER                         │
   │                                                        │
   │  ┌──────────────────────────────────────────────────┐  │
   │  │ Pre-inference Pipeline                           │  │
   │  │ ├─ Auth & Rate Limiting (optional)                │  │
   │  │ ├─ PII Masking                                   │  │
   │  │ ├─ Guardrails                                    │  │
   │  │ └─ Semantic & Agentic Routing                    │  │
   │  └────────────────────────┬─────────────────────────┘  │
   │                           ▼                            │
   │  ┌──────────────────────────────────────────────────┐  │
   │  │ Routing Engine & Load Balancer                   │  │
   │  │ (e.g. balanced · weighted · first_available)     │  │
   │  └────────────┬────────────────────────┬────────────┘  │
   └───────────────┼────────────────────────┼───────────────┘
                   ▼                        ▼
       [ Local Inference Engines ]   [ Cloud Model APIs ]
       ├─ vLLM                       ├─ OpenAI / Anthropic
       ├─ Ollama                     ├─ Google Vertex AI
       └─ LM Studio / llama.cpp      └─ AWS Bedrock / Azure OpenAI
```

---

## Resources & Links

* **Official Website:** [llm-router.cloud](https://llm-router.cloud)
* **GitHub Repository:** [radlab-dev-group/llm-router](https://github.com/radlab-dev-group/llm-router)
* **Python Package:** [radlab-llm-router on PyPI](https://pypi.org/project/radlab-llm-router/)
* **Plugins Ecosystem:** [radlab-dev-group/llm-router-plugins](https://github.com/radlab-dev-group/llm-router-plugins) — maskers, guardrails, semantic and agentic routing, RAG, and the agentic knowledge layer, each with an operator guide
* **Companion Repositories:** [llm-router-web](https://github.com/radlab-dev-group/llm-router-web) (Config Manager & Anonymizer UIs), [llm-router-services](https://github.com/radlab-dev-group/llm-router-services) (guardrail and PII services), [llm-router-utils](https://github.com/radlab-dev-group/llm-router-utils) (CLI tools and deployment configs)
* **Key Documentation:** [ENV_DEFINITIONS](https://github.com/radlab-dev-group/llm-router/blob/main/llm_router_api/docs/ENV_DEFINITIONS.md) · [Authentication](https://github.com/radlab-dev-group/llm-router/blob/main/llm_router_api/docs/AUTHENTICATION.md) · [Models Config](https://github.com/radlab-dev-group/llm-router/blob/main/llm_router_api/docs/MODELS_CONFIG.md) · [Endpoint Development](https://github.com/radlab-dev-group/llm-router/blob/main/llm_router_api/docs/ENDPOINT_DEV.md)
* **License:** Apache 2.0 (commercial and non-commercial friendly)
