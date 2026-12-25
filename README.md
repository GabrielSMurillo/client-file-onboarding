# Client File Onboarding

Clients send the same data in different shapes: other headers, other languages, other date orders. This project maps each
file to one member schema, asks a person only about the columns that are unclear, and loads every file once or not at all.

**[Open the live demo](https://client-file-onboarding-73e3x5mexq-uc.a.run.app)**. It runs on Cloud Run and starts empty after a quiet period.

> **All data is synthetic.** The demo has no upload and no free text, so nobody can send it real records.

```mermaid
flowchart LR
    A[Client file] --> B[Store<br/>SHA-256 per client]
    B --> Q[Broker<br/>at least once]
    Q --> C[Profile and map columns]
    C -- unclear or first file --> D[Person reviews]
    C -- layout already approved --> E
    D --> M[(Approved columns)]
    M --> C
    D --> E[Load in one transaction]
    E --> F[(Members)]
    E --> G[(Quarantined rows)]
    E -- 4 failed attempts --> H[Dead letter]
    H -- replay --> E
```

## Run it locally

Needs [uv](https://docs.astral.sh/uv/). There is nothing else to install: Postgres comes as a Python package.

```bash
make serve   # http://localhost:8010
make all     # lint, tests and evals
```

The page opens with a guided tour that needs no technical background: a first file, a layout change, a file that loads
alone, and a database failure with a replay.

Each file can be read from three points of view. The view is part of the address, so a link can open the right one:

| View | Answers |
|---|---|
| `/#business` | How many members are ready? What was held back, and why? |
| `/#operations` | What does each column mean? Which ones need a decision? Which rows go back to the client? |
| `/#engineering` | What happened on each attempt? What does a second delivery of the same message do? |

**Build your own messy file** lets a visitor play the client: choose the language of the headers, the date order and the
mistakes, send month 1, then change something in month 2. The options are fixed lists, so no real data can come in.

## Mapping results

The costly mistake is a wrong column that nobody was asked about, so the evals count those first.

| 10 layouts, 86 columns | Count |
|---|---|
| Accepted without review | 60 |
| **Accepted but wrong** | **0** |
| Sent to review | 26 |
| Sent to review with the right suggestion | 16 |

The layouts include Spanish and Portuguese headers, abbreviations, and decoys such as a broker's email next to the
member's. The [expected mappings](evals/layouts.py) were committed before the mapper existed. The first run exposed two
defects: the generator produced emails with spaces, and ISO dates passed as phone numbers. Both were fixed without
changing the expected mappings. The layouts and the mapper have the same author, so these numbers do not predict results
on a real client's files. CI fails if any column is accepted but wrong.

## Design decisions

- **A column skips review only if** its header is a known name, its values fit, and no other column claims the same
  target. The first file from a client always waits for approval.
- **Ambiguous dates are never guessed.** If every date in a column is valid both as `MM/DD` and as `DD/MM`, a person
  chooses.
- **Approvals are remembered per client**, and checked again on each file. If a known column changes its date format, it
  goes back to review.
- **Idempotent steps.** Each step locks the file row and commits the data with the new status. A test sends 16 extra
  deliveries of one file in parallel, and it loads once.
- **Bad rows do not block good ones.** They are quarantined with a row number and reasons.
- **The model is optional and cannot approve anything.** With `GEMINI_API_KEY` set, Gemini suggests targets for columns
  under review. It receives headers and value statistics, never cell values. If it fails, the rule suggestions stay.

## Demo container

```bash
docker build -t client-file-onboarding .
docker run --rm -p 8080:8080 client-file-onboarding    # http://localhost:8080
uv run python deploy/smoke.py http://localhost:8080    # in another terminal
```

The image holds the app and a throwaway Postgres, so the public demo needs no paid database. This is a demo setup, not a
production one:

- **Data does not survive a restart.** Durability is off on purpose, because every record is synthetic.
- **One instance at most.** The database and the queue live inside it. If either process stops, the container stops too.
- **CPU stays on between requests**, because retries run there. [`deploy/service.yaml`](deploy/service.yaml) has the Cloud
  Run settings.

CI builds the image and runs the smoke test on every change: a review, a failed attempt, a load and a second delivery.

## Limits

- The broker runs in memory, so queued messages are lost on restart. A production deployment needs a durable queue behind
  the same `publish` interface.
- Gemini suggestions are tested against a fake server only. Their accuracy has not been measured;
  `uv run python -m evals.run --model` does that with a key.
- If two files describe the same member, the last one loaded wins, even if it is older.
- CSV only, up to 1 MB and 5,000 rows.
