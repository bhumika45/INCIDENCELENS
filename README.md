# IncidentLens

**An AI log analyzer for production incidents.** IncidentLens reads application
logs from many services, groups similar errors, detects new errors and
spikes, works out which service failed first and which ones are only
symptoms, asks an LLM for the likely root cause and a fix, and posts the
result to Slack.

![Dashboard](docs/dashboard.png)

## What it does

| Step | How |
|---|---|
| **Parse** | JSON lines, plain-text logs, multi-line Java stack traces and Python tracebacks, across many files |
| **Group** | Masks ids, numbers, emails, IPs and URLs, then clusters messages with a simplified [Drain](https://jiemingzhu.github.io/pub/pjhe_icws2017.pdf) template miner |
| **Detect** | 5-minute windows with a baseline; alerts only on counts that are statistically surprising (Poisson tail test), so steady background errors stay quiet |
| **Correlate** | Merges incidents in different services that share request trace ids; the service that fails *first* in most shared requests is the cause, the rest are symptoms |
| **Match deploys** | Attaches deploys of the affected services from the 30 minutes before the incident |
| **Explain** | Sends redacted evidence to any OpenAI-compatible LLM, requires a JSON answer, validates it with Pydantic, retries on bad output, and falls back to a rule-based analyzer |
| **Alert** | Slack Block Kit message with severity, likely root cause and fixes |
| **Browse** | FastAPI REST API, single-page dashboard and a CLI |

![Incident detail](docs/incident.png)

## Architecture

```mermaid
flowchart LR
  A[Log files<br/>JSON, text, stack traces] --> B[Parser]
  B --> C[Template miner<br/>simplified Drain]
  C --> D[Incident detector<br/>windows + Poisson test]
  D --> E[Trace correlation<br/>cause vs symptoms]
  E --> F[Deploy matcher]
  F --> G[Root-cause analysis<br/>LLM + JSON validation<br/>offline rules fallback]
  G --> H[Slack alert]
  G --> I[(SQLite)]
  I --> J[FastAPI + dashboard]
```

## Results

Measured with `scripts/evaluate.py` on **20 simulated runs** of an e-commerce
system (6 microservices, about 27,000 log lines each). Every run injects the
same 6 incidents at different random traffic: a database connection pool
exhaustion that cascades into another service, a bug shipped in a deploy, a
Redis outage, SMS provider timeouts, a Kafka consumer misconfiguration and a
full disk, plus steady background errors that should never alert.

Results below use the built-in **offline rule-based analyzer** (no LLM):

| Metric | Result |
|---|---|
| Grouping purity | 100% |
| Groups per true error type (1.0 = ideal) | 1.00 |
| Incident recall | 100% |
| Alert precision | 99% (1 false alarm in 121 alerts) |
| Symptoms merged into their cause | 100% |
| Incidents before correlation → alerts | 8.1 → 6.0 per run (26% fewer alerts) |
| Root-cause category accuracy | 83% |
| Root cause names the real trigger | 50% |
| Pipeline time per run | 0.05 s |

The rules classify common error types but cannot name the specific trigger
(that Redis is down, that the SMS provider is timing out) or understand error
types they were never written for (the Kafka case scores 0/20). That gap is
what the LLM is for. Compare it yourself on the same data:

```bash
python scripts/evaluate.py --analyzer llm --seeds 1 2 3 --out eval/llm_results.md
```

> The simulator and the rules were written by the same person, so these are
> best-case numbers for a known environment, not a claim about arbitrary
> production logs.

## Quick start

Requires Python 3.10+.

```bash
git clone https://github.com/<your-username>/incidentlens.git
cd incidentlens
python -m venv .venv
# Windows: .venv\Scripts\activate     macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt

python -m incidentlens demo --offline     # simulated logs, analyzed in the terminal
python -m incidentlens serve              # dashboard at http://127.0.0.1:8000
```

In the dashboard, click **Run demo**, or **Analyze log files** to upload your own.

Other commands:

```bash
python -m incidentlens generate --out sample_logs          # logs + ground_truth.json
python -m incidentlens analyze sample_logs --json report.json
python -m incidentlens analyze path/to/app.log --notify    # also post to Slack
python -m pytest                                           # 34 tests
```

Or with Docker: `docker compose up --build`, then open http://localhost:8000.

## Use a real LLM

Copy `.env.example` to `.env` and set:

```ini
LLM_PROVIDER=openai
LLM_BASE_URL=https://api.groq.com/openai/v1   # any OpenAI-compatible endpoint
LLM_API_KEY=your-key
LLM_MODEL=a-model-from-your-provider
```

This works with OpenAI, Groq, Google Gemini's OpenAI-compatible endpoint,
OpenRouter, or a local [Ollama](https://ollama.com) server
(`http://localhost:11434/v1`, no key needed). Logs are redacted before
anything is sent: emails, phone numbers, card-like numbers, passwords, tokens
and API keys are removed.

## Send alerts to Slack

1. Create a Slack app at https://api.slack.com/apps and turn on **Incoming Webhooks**.
2. Add a webhook to a channel and copy its URL into `SLACK_WEBHOOK_URL` in `.env`.
3. Run `python -m incidentlens analyze sample_logs --notify`, or click
   **Send to Slack** on an incident in the dashboard.

Without a webhook, the dashboard shows a preview of the message instead.

## API

| Method | Path | Description |
|---|---|---|
| `GET` | `/api/health` | Status and active analyzer |
| `POST` | `/api/analyze` | Body `{"logs": [{"name": "app.log", "content": "..."}], "notify": false}` |
| `POST` | `/api/demo` | Generate simulated logs and analyze them |
| `GET` | `/api/report/latest` | Latest report |
| `GET` | `/api/incidents/{id}` | One incident |
| `POST` | `/api/incidents/{id}/notify` | Send to Slack (dry run without a webhook) |

Interactive docs are at `/docs` while the server is running.

## How it works

**Template mining.** Raw messages like `Payment failed for ORD-10293 after
5000ms` and `Payment failed for ORD-88812 after 4870ms` are masked to
`Payment failed for ORD-<NUM> after <NUM>ms`. Messages are bucketed by service,
level, exception type, top application stack frame, token count and first
token. Inside a bucket a message joins the most similar template when at least
half of its tokens match position by position, and differing tokens become
`<*>`. This is the core idea of Drain, the standard online log parser.

**Detection.** Each group's errors are counted per 5-minute window. A window
starts an incident when its count is at least 5, at least 4× the baseline (the
mean of the previous hour), and below a 0.1% probability under a Poisson model
of the baseline rate. The last check is what keeps random bursts of low-rate
business errors (like declined cards) from paging anyone.

**Correlation.** When the payment database fails, the order service logs `502
from payment-service` for the same requests. Incidents that overlap in time and
share at least 3 trace ids are merged. For each shared request we look at which
service logged the error first; the service that is first most often is the
root cause. One alert goes out instead of two.

**LLM analysis.** The prompt contains the template, samples, stack trace,
timeline, related symptoms with timing, and recent deploys, all redacted. The
model must answer with a fixed JSON schema, which Pydantic validates (unknown
categories are normalized, confidence is bounded). Invalid output is retried
once with the validation error; API failures fall back to the rule-based
analyzer, so an alert is never lost.

## Project structure

```
incidentlens/
  parser.py      log formats and multi-line stack traces
  text.py        masking, PII redaction, exception and frame extraction
  grouping.py    Drain-style template miner
  detector.py    windowed detection with a Poisson test
  correlate.py   trace-based correlation and deploy matching
  prompts.py     LLM prompt
  llm.py         OpenAI-compatible client
  analyzer.py    LLM analysis with validation, retries and rule-based fallback
  notifier.py    Slack Block Kit alerts
  pipeline.py    runs the steps end to end
  api.py         FastAPI service
  store.py       SQLite storage
  simulator.py   microservice log simulator with ground truth
  static/        dashboard
scripts/evaluate.py   metrics against the ground truth
tests/                unit and end-to-end tests
```

## Limitations and next steps

- Batch analysis of files; streaming ingestion (Kafka, OpenTelemetry, Loki) is the next step.
- Correlation needs trace ids in the logs. Without them, incidents are still detected but not merged.
- Evaluated on simulated logs. Public datasets such as [Loghub](https://github.com/logpai/loghub) would test grouping on real systems.
- Ideas: embeddings to merge near-duplicate templates, feedback buttons to learn from on-call engineers, linking incidents to metrics and recent commits.

## License

MIT
