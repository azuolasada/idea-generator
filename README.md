# Idea Generator

Generates ideas with LLM agents, pressure-tests them, and scores them against your own criteria. Every run is saved to Postgres.

Each run is a three-stage pipeline:

1. **Generator** writes `n_ideas` ideas from your generation prompt.
2. **Challenger** gives each idea `n_against` objections, ranked by how serious they are (ideas run in parallel).
3. **Evaluator** scores each challenged idea 1–10 on every criterion in a criteria file, then gives an overall score and summary.

Each stage is saved as soon as it finishes, so a failure late in a run keeps the earlier results. Failed LLM calls are recorded too, with their token usage and cost.

## Requirements

- Python 3.15 and [uv](https://docs.astral.sh/uv/)
- Docker with Compose (for Postgres, or to run the whole app)
- Claude access: a `CLAUDE_CODE_OAUTH_TOKEN` (from `claude setup-token`) or an `ANTHROPIC_API_KEY`

## Setup

```bash
uv sync
```

Create a `.env` in the project root (it is gitignored):

```dotenv
# Auth: set one of these
CLAUDE_CODE_OAUTH_TOKEN=...
# ANTHROPIC_API_KEY=...

POSTGRES_USER=ideas
POSTGRES_PASSWORD=change-me
POSTGRES_DB=ideas
POSTGRES_PORT=5432

# Used when running on this machine; docker compose overrides it for the app container
DATABASE_URL=postgresql+psycopg://ideas:change-me@localhost:5432/ideas

# Optional: prod (JSON logs) or debug (readable, verbose); overrides config.toml
LOG_MODE=debug
```

## Running

| Command      | What it does                                                    |
|--------------|-----------------------------------------------------------------|
| `make start` | Start Postgres in Docker and run the app on this machine        |
| `make run`   | Build and run both the app and Postgres in Docker               |
| `make logs`  | Show the app container's logs                                   |
| `make db`    | Start only Postgres and wait until it is ready                  |
| `make db-stop` | Stop Postgres (data is kept in the `pgdata` volume)           |

Tables are created automatically on the first run. Postgres is the only supported database.

In Docker, `config.toml` and `prompts/` are mounted read-only, so you can change them without rebuilding.

## Configuration

All settings live in [`config.toml`](config.toml). Paths are relative to the project root. Unknown keys are rejected, so a typo fails instead of being ignored.

```toml
[run]
prompt = "prompts/generation/mock.md"    # generation prompt
project = "my-ideas"                     # idea list this run adds to (default: prompt file name)
n_ideas = 1                              # ideas the generator creates
n_against = 1                            # challenges per idea
n_iterations = 1                         # runs in a row; each one sees all earlier ideas of the project
criteria = "prompts/eval_business.toml"  # evaluation criteria

[logging]
mode = "prod"                            # "prod" or "debug"

[agents.generator]                       # same keys for challenger and evaluator
system_prompt = "prompts/system/generator.md"
max_turns = 5
model = "claude-haiku-5-5"               # "" for the default model
effort = "low"                           # low | medium | high | xhigh | max, or ""
```

### Iterations

`n_iterations` runs the pipeline several times in a row on the same project. Before each run, the generator is given every idea the project already has, with its overall score and the reason for it, so it can avoid repeats and learn what scores well. This also applies to ideas from earlier launches: to start from an empty list, use a new `project` name.

A failed run is skipped, and two failures in a row stop the loop. The app exits with code 1 if the loop stopped early or no run succeeded.

Repeats are only discouraged by the prompt, not checked afterwards, so a similar idea can still get through. The generator prompt also grows with every idea in the project.

### Prompts

```
prompts/
├── generation/       # what to generate; only mock.md is committed, the rest is gitignored
├── system/           # system prompts for the generator, challenger and evaluator
└── eval_business.toml
```

To generate ideas on your own topic, add a Markdown file to `prompts/generation/` and point `run.prompt` at it. Files there other than `mock.md` stay out of git, so they can hold personal context.

### Criteria

A criteria file is a list of `[[criteria]]` blocks. The evaluator's output schema is built from it, so you can add, remove or edit criteria without changing code. Every score runs 1–10, where 10 is always the best outcome.

```toml
[[criteria]]
name = "demand"
meaning = "How clearly real people already want and pay for this."
low = "No evidence anyone would pay; the need is assumed."
high = "Proven, visible demand that people already spend money on in the user's market."
```

## Data model

```
projects 1─* runs 1─* ideas 1─* challenges
              │          └─1 evaluations 1─* criterion_scores
              └─* llm_calls *─0..1 ideas
```

- **projects**: a named list of ideas, built up over several runs.
- **runs**: one pipeline execution, with its status (`running`, `succeeded`, `failed`), any error, and copies of the prompt, config and criteria it used.
- **ideas**, **challenges**, **evaluations**, **criterion_scores**: the pipeline's output.
- **llm_calls**: every LLM call, failed ones included, with model, tokens, cost, duration and turns.

Tables are created with `create_all`, which adds missing tables but never alters existing ones. A schema change to an existing table needs a migration.

## Development

```bash
make help              # list all targets
make fmt               # auto-fix lint issues and format
make lint              # ruff check, ruff format --check, pyright
make test-unit         # unit tests only, no Docker needed
make test-integration  # start Postgres, then run the DB integration tests
make test              # all tests (integration tests are skipped without DATABASE_URL)
make ci                # lint + test
```

## Project layout

```
src/
├── main.py                    # entry point
└── idea_generator/
    ├── config.py              # config.toml loading and validation
    ├── loop.py                # runs the pipeline n_iterations times on one project
    ├── manager.py             # runs the generator → challenger → evaluator pipeline
    ├── logging_setup.py       # structlog setup (prod / debug)
    ├── agents/                # generator, challenger, evaluator
    ├── llm/                   # provider-agnostic LLM interface + Claude Agent SDK client
    └── db/                    # models, session, repository, run recorder
tests/
```
