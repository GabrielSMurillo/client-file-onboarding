# Client File Onboarding

Clients send the same data in different shapes: other headers, other languages, other date orders. This project maps each
file to one member schema, asks a person only about the columns that are unclear, and loads every file once or not at all.

**[Open the live demo](https://client-file-onboarding-73e3x5mexq-uc.a.run.app)**. It starts with
a guided tour. Your files stay private to your browser and are deleted after a day.

[![A file that failed five times and was set aside, with its event log](docs/live-demo.webp)](https://client-file-onboarding-73e3x5mexq-uc.a.run.app/#engineering)

> **All data is synthetic.** The demo has no upload and no free text, so nobody can send it real records.

```mermaid
flowchart LR
    A[Client file] --> B[Store<br/>SHA-256 per client]
    B --> Q[Pub/Sub<br/>at least once]
    Q --> C[Profile and map columns]
    C -- unclear or first file --> D[Person reviews]
    C -- layout already approved --> E
    D --> M[(Approved columns)]
    M --> C
    D --> E[Load in one transaction]
    E --> F[(Members)]
    E --> G[(Quarantined rows)]
    E -- 5 failed attempts --> H[Dead letter]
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

### With the optional Gemini suggestions

Measured on 2026-12-24 with `gemini-3.5-flash-lite` at temperature 0, on the same 26 columns under review:

| Right suggestion | Count |
|---|---|
| Rules alone | 16 of 26 |
| With Gemini | 24 of 26 |

- **Better: 10 columns.** Five had no suggestion from the rules (`Number`, `Tier`, `ID`, `Date 1`, `Date 2`). Five were
  decoys that the rules mapped to the member, such as `Broker Email` and `Subscriber DOB`.
- **Worse: 2 columns.** In the layout with abbreviated headers, `SUBSC_FNM` and `SUBSC_LNM` are the member's names. The
  rules suggest them correctly, and Gemini answers "none". The prompt gives a subscriber as an example of another person,
  which is a likely cause. The prompt was not changed after seeing this, because that would tune it to the test.
- **Unchanged:** the 60 columns accepted without review. The model is not asked about them.

Four runs gave the same count. They repeat the same 10 small layouts, so they show stable answers, not wider accuracy.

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
  The app holds no database connection while it waits for the answer.

## Deployment

The public demo runs on Cloud Run with a hosted Postgres. [`infra/`](infra) describes all of it in Terraform.

- **The queue is Pub/Sub.** The app publishes a file id, and Pub/Sub calls the app back until it answers with success. After
  five failures the message goes to a dead-letter topic, which sets the file aside for a person to replay. Every attempt
  shows in the file's event log.
- **The push endpoints check who is calling.** They accept only a token signed by Google, for this service and from one
  service account.
- **Each identity has only what it needs.** The app can publish to one topic and read one secret. Deploys use a
  short-lived token that Google issues only to [the deploy workflow](.github/workflows/deploy.yml) on `main`, so there is no
  stored key.
- **Abuse limits.** 60 changes and 600 reads per minute per visitor, 40 files per workspace, 50 events per file, and one
  instance at most. Files are deleted after a day, or sooner if the demo holds more than 5,000.

Without `PUBSUB_TOPIC`, the same interface uses an in-process queue, so tests and local runs need no cloud account.

### Run it in one container

```bash
docker build -t client-file-onboarding .
docker run --rm -p 8080:8080 client-file-onboarding    # http://localhost:8080
uv run python deploy/smoke.py http://localhost:8080    # in another terminal
```

This image adds a throwaway Postgres and uses the in-process queue. Its data does not survive a restart. CI builds it and
walks one file through it on every change.

## Limits

- Pub/Sub counts attempts approximately, so a file can get a few more than five before it is set aside.
- The rate limit lives in memory. It is exact only because the service runs one instance.
- Gemini suggestions are off in the live demo. Their accuracy is measured only on the 10 synthetic layouts above;
  `uv run python -m evals.run --model` repeats that with a key. CI does not run it.
- A refused or lost Gemini call is tried once more after two seconds, then the rule suggestions stay. That does not outlast a
  used-up quota: on the free tier, 8 of 32 requests sent four at a time were refused, seven of them for quota.
- If two files describe the same member, the last one loaded wins, even if it is older.
- CSV only, up to 1 MB and 5,000 rows.
