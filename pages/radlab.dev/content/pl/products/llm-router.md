---
title: "LLM Router"
subtitle: "Otwarta brama AI do zarządzania ruchem między modelami językowymi"
slug: "llm-router"
description: "LLM Router to brama AI uruchamiana we własnej infrastrukturze. Udostępnia interfejs zgodny z OpenAI oraz endpoint Anthropic dla lokalnych silników i API chmurowe, z konfigurowalnymi wtyczkami, ochroną danych, równoważeniem obciążenia i rozliczaniem użycia."
icon: "router"
status: "Open Source · Apache-2.0"
version: "v1.1 · REST API & SDK"
tags: ["AI Gateway", "vLLM", "Ollama", "Anthropic", "PII Masking", "Load Balancing", "Guardrails", "Agentic Routing", "Kubernetes", "Self-Hosted"]
actions:
  - {label: "Strona projektu (llm-router.cloud)", href: "https://llm-router.cloud", style: primary}
  - {label: "GitHub (radlab-dev-group)", href: "https://github.com/radlab-dev-group/llm-router", style: quiet}
  - {label: "Dokumentacja techniczna", href: "https://llm-router.cloud/docs/", style: quiet}
  - {label: "PyPI (radlab-llm-router)", href: "https://pypi.org/project/radlab-llm-router/", style: quiet}
---

## Czym jest LLM Router?

**LLM Router** to otwarta brama AI uruchamiana we własnej infrastrukturze — na serwerach lokalnych, w prywatnej chmurze lub w środowisku odciętym od sieci. Stoi pomiędzy aplikacjami a skonfigurowanymi przez Ciebie dostawcami modeli.

Aplikacje korzystają z jednego interfejsu zgodnego z **OpenAI API** lub natywnego endpointu **Anthropic `/v1/messages`**. Router przekazuje zapytania do lokalnych silników, takich jak **vLLM**, **Ollama**, **llama.cpp** i **LM Studio**, oraz do dostawców chmurowych, takich jak **OpenAI**, **Anthropic**, **Google Vertex AI**, **AWS Bedrock** i **Azure OpenAI**. Po drodze może stosować autoryzację, maskowanie danych, guardraile i wybrane reguły kierowania ruchu. Etapy potoku włącza się w konfiguracji. Obok REST API udostępniany jest typowany **SDK Pythona** (`radlab-llm-router` na PyPI) z klientami synchronicznym i asynchronicznym.

---

## Kluczowe możliwości

### 1. Jeden interfejs do modeli
Router obsługuje m.in. endpointy `/v1/chat/completions`, `/v1/responses` i `/v1/embeddings`, a także `/v1/messages` dla klientów Anthropic i natywne trasy Ollavy, takie jak `/api/chat` i `/api/embed`. Wbudowane endpointy dodają sondy stanu i wersji, listy modeli, wielojęzyczną bibliotekę promptów oraz trasy do przepisywania zapytań, odpowiedzi RAG z cytatami, tłumaczenia, detekcji polaryzacji i upraszczania tekstów. Odpowiedzi mogą być przesyłane strumieniowo przez SSE. Modele, dostawców oraz działanie routera określa się w pliku konfiguracyjnym i zmiennych środowiskowych.

### 2. Konfigurowalny potok wtyczek
Wtyczki pozwalają włączać i układać etapy przetwarzania zapytań bez zmiany kodu aplikacji. Potoki (maskery → guardraile → narzędziowe) układa się zmiennymi środowiskowymi:

* **Maskowanie PII:** `fast_masker` to lokalny masker regexowy z **30+ typami reguł**, m.in. z walidacją sumą kontrolną polskich identyfikatorów (PESEL, NIP, KRS, REGON, IBAN); `pii_masker` wywołuje zdalny **serwis NER (ML)** do wykrywania kontekstowego i cache'uje powtórzone teksty.
* **Guardraile:** `nask_guard` (**HerBERT-PL-Guard**, NASK-PIB) i `sojka_guard` (**Bielik-Guard-0.1B**, SpeakLeash) sprawdzają zapytanie przed wywołaniem modelu; pierwsza ocena „niebezpieczny" przerywa potok.
* **Routing semantyczny:** Dla `model: "auto"` wtyczka `simple_semantic_routing` ocenia intencję i złożoność względem uszeregowanej puli modeli, a `semantic_biencoder_routing` dopasowuje zapytanie do indeksów FAISS celów osadzonych (`google/embeddinggemma-300m`) i zapisuje wybrany cel oraz podobieństwo.
* **Routing agentowy:** `agentic_routing_codex` kieruje ruchem z **Codex CLI** (wyzwalacz `auto_codex`) według trybu pracy — plan, implementacja, testy, git review, code review, debug, tytuły wątków, kompaktacja — kaskadą deterministyczną z opcjonalną warstwą osadzeń; fail-open i opcjonalną pamięcią sesji w Redis. `agentic_routing_claude_code` mapuje wersjonowane identyfikatory modeli, które wysyła **Claude Code** (poziomy fable / opus / sonnet / haiku), na modele, które obsługujesz.
* **Wiedza i RAG:** Warstwa `agentic_knowledge` wstrzykuje zweryfikowane naprawy, ślepe uliczki, wyekstrahowane przepisy i dokumentację repozytorium pobierane z silnika wyszukiwania semantycznego oraz może eskalować zapętlonego agenta na mocniejszy model; `langchain_rag` pobiera fragmenty dokumentów z magazynu FAISS; `codex_mcp_compat` przywraca nazwy narzędzi MCP z przestrzenią nazw po drodze powrotnej.
* **Rozszerzenia:** Wszystkie potoki działają na rejestrze, więc możesz rejestrować i łączyć własne wtyczki.

```bash
export LLM_ROUTER_MASKING_STRATEGY_PIPELINE="fast_masker,pii_masker"
export LLM_ROUTER_FORCE_MASKING=1
export LLM_ROUTER_FORCE_GUARDRAIL_REQUEST=1
export LLM_ROUTER_UTILS_PLUGINS_PIPELINE="simple_semantic_routing"
```

### 3. Strategie równoważenia obciążenia
Strategia wybiera **dostawcę wskazanego modelu**, gdy ten ma więcej niż jednego dostawcę:

1. **`balanced` (domyślna):** Wybiera dostawcę, który dotąd obsłużył najmniej zapytań dla danego modelu.
2. **`weighted`:** Rozdziela ruch według skonfigurowanych, stałych wag dostawców.
3. **`dynamic_weighted` (beta):** Dostosowuje wagi z uwzględnieniem obserwowanych opóźnień.
4. **`first_available`:** Przydziela pierwszego dostępnego dostawcę na wyłączność; wymaga Redis do koordynacji między workerami.
5. **`first_available_optim`:** Preferuje hosty, na których model był już uruchomiony, aby ograniczyć ponowne ładowanie; korzysta z Redis.
6. **`first_available_optim_nworkers`:** Pozwala przydzielić dostawcy do `nworkers` równoległych zapytań i wybiera dostawcę z najmniejszą liczbą zajętych slotów; sloty są koordynowane w Redis.

Pełne zachowanie i wymagania opisuje [dokumentacja strategii balansowania](https://github.com/radlab-dev-group/llm-router/blob/main/llm_router_api/docs/LB_STRATEGIES.md).

Liczniki użycia strategii `balanced` przechowywane są w Redis, więc każdy worker Gunicorn i każda replika współdzieli ten sam stan; przy niedostępnym Redis strategia przechodzi na liczniki w procesie.

### 4. Dostępność i kontrola ruchu
* **Obsługa błędów dostawców:** Router próbuje kolejnych dostawców **tego samego modelu**. Dopiero gdy nie może on obsłużyć zapytania, można użyć skonfigurowanego osobno `fallback_model`. Nie jest to strategia balansowania ani automatyczne przełączanie na chmurę.
* **Budżet failoveru:** Łańcuch ponowień ogranicza liczba prób oraz budżet czasu ściennego (`LLM_ROUTER_REQUEST_DEADLINE`, domyślnie dwukrotność `LLM_ROUTER_EXTERNAL_TIMEOUT`), więc seria zawieszonych dostawców nie utrzyma zapytania w nieskończoność.

### 5. Rozliczanie tokenów i kosztów
Każda odpowiedź jest zliczana, strumieniowo czy nie. Prometheus otrzymuje `llm_router_tokens_total` oraz `llm_router_cost_usd_total` wyceniane z bloku `pricing` dostawcy, który odpowiedział, a rejestr w Redis na klucz API pokazuje, co dany klucz wydał w danym miesiącu — odczytasz go przez `GET /api/usage` i `llm-router usage show`, a brama `budget_monthly_tokens` egzekwuje te same liczby.

### 6. Bezpieczeństwo i kontrola dostępu
* **Klucze API:** Autoryzacja opiera się na kluczach z uprawnieniami do endpointów; domyślnie publiczne są tylko `/metrics` i `/health`.
* **Limity zapytań:** Limity w oknie przesuwnym oparte na Redis, nakładane na klucz i adres IP; odpowiedź 429 niesie nagłówek `Retry-After`.
* **Skanalizacja błędów:** Komunikaty błędów zwracane wywołującemu są pozbawione wewnętrznych adresów IP, nazw hostów, URL-i i portów, a logi po stronie serwera zachowują pełny, nieskanalizowany wyjątek.

### 7. Obserwowalność i audyt
* **Prometheus:** Po włączeniu `/metrics` udostępnia liczniki wywołań, błędów, ponowień i tokenów oraz histogramy opóźnień dostawców; w repozytorium jest też dashboard Grafany do zaimportowania.
* **Audyt GPG:** Decyzje maskowania i guardraili można zapisywać jako szyfrowane wpisy w `logs/auditor/`, wraz ze skryptami generowania kluczy i odszyfrowywania.

### 8. Operacje: CLI, interfejsy web i Kubernetes
* **CLI `llm-router`:** Zarządzanie kluczami API, politykami endpointów i presetami limitów, anonimizacja tekstów oraz odczyt rejestru użycia z linii poleceń.
* **Interfejsy web (`llm-router-web`):** Config Manager (port 8081) do wieloużytkownikowej konfiguracji modeli ze snapshotami i przywracaniem oraz Anonymizer (port 8082) z trybami anonimizacji regex, ML i hybrydową oraz czatem strumieniowym.
* **Kubernetes:** Chart Helm z dołączonym sub-chartem Redis, konfiguracją modeli montowaną jako ConfigMap, sondami readiness i liveness oraz obrazem kontenera uruchamianym bez roota. Projekt obsługuje Pythona 3.10–3.14.

---

## Szybki start (Quickstart)

LLM Router można uruchomić jako kontener Docker i podłączyć do klienta OpenAI przez zmianę `base_url`. Obsługa konkretnych funkcji API zależy również od wybranego dostawcy modelu.

### 1. Uruchomienie kontenera

Przykład zakłada działający na hoście serwer vLLM na porcie `8000`, udostępniający model pod nazwą `llama-3.1-8b`. Router nie uruchamia modelu za Ciebie. Zapisz jako `config.json`:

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

Tag `rc1` i zmienne pochodzą z [instrukcji Docker w repozytorium](https://github.com/radlab-dev-group/llm-router#-docker). Model musi być osiągalny z kontenera; na Linuksie backend nasłuchujący wyłącznie na `127.0.0.1` nie wystarczy. Przykład bramy jest dostępny tylko lokalnie; przed udostępnieniem jej w sieci włącz autoryzację i TLS zgodnie z [dokumentacją uwierzytelniania](https://github.com/radlab-dev-group/llm-router/blob/main/llm_router_api/docs/AUTHENTICATION.md).

Do Kubernetes służy chart z repozytorium (`helm_charts/llm-router/`) z dołączonym sub-chartem Redis i konfiguracją modeli montowaną jako ConfigMap — dostawców można zmieniać bez przebudowywania obrazu.

### 2. Instalacja jako pakiet Pythona

Bramę oraz typowany SDK Pythona (klienci synchroniczny i asynchroniczny z automatycznymi ponowieniami) publikuje na PyPI pakiet `radlab-llm-router`:

```bash
pip install "radlab-llm-router[api,metrics]"   # rdzeń + REST API + metryki Prometheus

LLM_ROUTER_MINIMUM=1 python3 -m llm_router_api.rest_api
```

Gotowe szablony integracji z LangChain, LlamaIndex, Haystack, OpenAI i LiteLLM znajdziesz w katalogu `examples/` repozytorium.

### 3. Integracja w Pythonie (OpenAI SDK)

```python
from openai import OpenAI

# Wystarczy podmienić base_url na adres bramy LLM Router
client = OpenAI(
    base_url="http://localhost:5555/v1",
    api_key="twoj-klucz-api"  # lub dowolny ciąg przy wyłączonej autoryzacji
)

response = client.chat.completions.create(
    model="llama-3.1-8b",
    messages=[
        {"role": "system", "content": "Jesteś pomocnym asystentem inżynierskim."},
        {"role": "user", "content": "Jak skonfigurować bezpieczny routing zapytań LLM?"}
    ],
    temperature=0.7,
    stream=True
)

for chunk in response:
    if chunk.choices and chunk.choices[0].delta.content:
        print(chunk.choices[0].delta.content, end="", flush=True)
```

### 4. Zapytanie przez cURL

```bash
curl http://localhost:5555/v1/chat/completions \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer twoj-klucz-api" \
  -d '{
    "model": "llama-3.1-8b",
    "messages": [
      {"role": "user", "content": "Cześć! Opowiedz krótko o architekturze routera."}
    ]
  }'
```

---

## Porównanie z alternatywami (Differentiators)

| Cecha / Funkcjonalność | LLM Router | LiteLLM | Ollama (standalone) | Portkey / Cloud Gateways |
| :--- | :--- | :--- | :--- | :--- |
| **Model wdrożenia** | Self-hosted; air-gapped z lokalnymi modelami i zależnościami; obraz Docker, chart Helm, pakiet PyPI | Self-hosted / usługi zarządzane | Lokalny serwer modeli | Otwarta brama self-hosted / platforma SaaS |
| **Maskowanie PII i guardraile** | Konfigurowalne wtyczki FastMasker (30+ reguł z walidacją sumą kontrolną: PESEL, NIP, KRS, IBAN), masker PII oparty o NER (ML), NASK Guard (HerBERT-PL) i Sójka Guard (Bielik-Guard) | Integracje guardraili, m.in. Presidio; zakres zależy od integracji i edycji | Wymaga dodatkowej warstwy aplikacji | Integracje guardraili; zakres zależy od wdrożenia i planu |
| **Routing i Load Balancing** | 6 strategii balansowania (wagi, sloty workerów, koordynacja Redis) oraz routing we wtyczkach: heurystyka intencji, osadzenia FAISS i routing trybów pracy dla Codex CLI i Claude Code | Strategie losowe/ważone, latencja, użycie i least-busy | Obsługuje własny serwer, nie zastępuje bramy wielu dostawców | Load balancing, fallback i routing warunkowy |
| **Obsługa standardów API** | Klienci OpenAI-compatible + Anthropic `/v1/messages`; backendy vLLM, Ollama, LM Studio, OpenAI, Anthropic, Vertex AI, Bedrock, Azure OpenAI; natywny SDK Pythona (sync/async) | Ujednolicone API OpenAI-compatible dla wielu dostawców; SDK Pythona i proxy | Ollama API / zgodność z częścią OpenAI API | Ujednolicone API dla wielu dostawców |
| **Bezpieczeństwo i dostęp** | Klucze API z uprawnieniami do endpointów, limity okna przesuwnego w Redis, skanalizacja komunikatów błędów | Klucze wirtualne, budżety i limity zapytań | Brak (lokalny serwer) | Klucze bramy i kontrole dostępu SaaS |
| **Obserwowalność i audyt** | Opcjonalny Prometheus `/metrics` z dashboardem Grafany, liczniki tokenów i kosztów z rejestrem użycia per klucz, szyfrowany audyt GPG | Metryki, logowanie i śledzenie kosztów | Logi serwera | Funkcje obserwowalności platformy zależne od planu |
| **Licencja** | Apache 2.0 | Rdzeń MIT; funkcje enterprise na osobnych warunkach | MIT | Otwarta brama MIT; platforma komercyjna osobno |

Wyróżnikiem LLM Routera jest zestaw polskich wtyczek, routing zbudowany dla agentów kodujących (Codex CLI, Claude Code) i kontrola nad lokalną infrastrukturą, nie wyłączność na routing czy self-hosting. Porównanie dotyczy modelu działania, nie benchmarku wydajności. Źródła: [LLM Router](https://github.com/radlab-dev-group/llm-router), [wtyczki LLM Router](https://github.com/radlab-dev-group/llm-router-plugins), [routing LiteLLM](https://docs.litellm.ai/docs/routing), [brama Portkey](https://github.com/Portkey-AI/gateway), [zgodność API Ollama](https://docs.ollama.com/api/openai-compatibility).

---

## Architektura systemu

```text
[ Twoje Aplikacje / Agenci AI ]
             │ (OpenAI / Anthropic API format)
             ▼
   ┌────────────────────────────────────────────────────────┐
   │                     LLM ROUTER                         │
   │                                                        │
   │  ┌──────────────────────────────────────────────────┐  │
   │  │ Pre-inference Pipeline                           │  │
   │  │ ├─ Auth & Rate Limiting (opcjonalnie)             │  │
   │  │ ├─ Maskowanie PII                                 │  │
   │  │ ├─ Guardraile                                    │  │
   │  │ └─ Routing semantyczny i agentowy                │  │
   │  └────────────────────────┬─────────────────────────┘  │
   │                           ▼                            │
   │  ┌──────────────────────────────────────────────────┐  │
   │  │ Routing Engine & Load Balancer                   │  │
   │  │ (np. balanced · weighted · first_available)      │  │
   │  └────────────┬────────────────────────┬────────────┘  │
   └───────────────┼────────────────────────┼───────────────┘
                   ▼                        ▼
       [ Silniki lokalne GPU ]    [ Dostawcy chmurowi ]
       ├─ vLLM                    ├─ OpenAI / Anthropic
       ├─ Ollama                  ├─ Google Vertex AI
       └─ LM Studio / llama.cpp   └─ AWS Bedrock / Azure OpenAI
```

---

## Zasoby i dokumentacja

* **Oficjalna strona projektu:** [llm-router.cloud](https://llm-router.cloud)
* **Repozytorium GitHub:** [radlab-dev-group/llm-router](https://github.com/radlab-dev-group/llm-router)
* **Pakiet Pythona:** [radlab-llm-router na PyPI](https://pypi.org/project/radlab-llm-router/)
* **Ekosystem wtyczek:** [radlab-dev-group/llm-router-plugins](https://github.com/radlab-dev-group/llm-router-plugins) — maskery, guardraile, routing semantyczny i agentowy, RAG oraz warstwa wiedzy agentowej, każdy z przewodnikiem operatora
* **Repozytoria towarzyszące:** [llm-router-web](https://github.com/radlab-dev-group/llm-router-web) (interfejsy Config Manager i Anonymizer), [llm-router-services](https://github.com/radlab-dev-group/llm-router-services) (usługi guardraili i maskera PII), [llm-router-utils](https://github.com/radlab-dev-group/llm-router-utils) (narzędzia CLI i konfiguracje wdrożeń)
* **Kluczowa dokumentacja:** [ENV_DEFINITIONS](https://github.com/radlab-dev-group/llm-router/blob/main/llm_router_api/docs/ENV_DEFINITIONS.md) · [Uwierzytelnianie](https://github.com/radlab-dev-group/llm-router/blob/main/llm_router_api/docs/AUTHENTICATION.md) · [Konfiguracja modeli](https://github.com/radlab-dev-group/llm-router/blob/main/llm_router_api/docs/MODELS_CONFIG.md) · [Tworzenie endpointów](https://github.com/radlab-dev-group/llm-router/blob/main/llm_router_api/docs/ENDPOINT_DEV.md)
* **Licencja:** Apache 2.0 (dozwolone zastosowania komercyjne i niekomercyjne)
