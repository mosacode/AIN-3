# Daily car-preference calls (AI-Native HW3)

An outbound voice agent on Gemini. Once a day a job calls the eligible numbers in a table. On each call the agent asks which car the person prefers, transcribes what they say, replies from that transcript, and keeps talking until the call ends. Then it extracts one typed intent from the **whole** conversation and writes it to SQLite, or refuses.

Same Hamravesh arrangement as AIN-2: Dockerfile with build-time mirror args, Django + WhiteNoise, uvicorn on port 8000, secrets only in environment variables, `/healthz`.

```text
numbers table ─▶ daily job ─▶ gate ─▶ call ──▶ caller speaks ─▶ Gemini STT ─▶ transcript
 (eligible /     (once/day,   (listed?  │         ▲                                │
  answered /      logs time)   opted    │         └──── Gemini TTS ◀── Gemini reply from transcript
  opt_out)                      out?)   │                         (repeat until the call ends)
                                        ▼
                 Gemini reads the WHOLE transcript ─▶ typed intent + evidence quotes
                        ─▶ code checks the quotes ─▶ write gate ─▶ INSERT preferences  (or a stated reason)
```

## What is where

| Requirement | Where |
|---|---|
| List + daily job, log the time | `numbers` and `job_runs` tables (`app/database.py`), `app/scheduler.py` (background thread, `DAILY_CALL_TIME`, default 10:00 Asia/Tehran), `scripts/run_daily_job.py` |
| Voice channel, per-turn transcribe and reply | `app/gemini.py` (`transcribe`, `next_turn`, `speak`), `app/call.py` (`CallSession`), dashboard push-to-talk in `static/app.js` |
| Intent + database | `prompts/v1/extract.md`, `app/extract.py`, `preferences` table |
| Safety gate | `app/gate.py` (before the call), `app/extract.py::write_gate` (before the write), `app/safety.py` (opt-out + reply guard) |
| Versioned prompt | `prompts/<version>/`, `prompts/VERSION`, `PROMPT_CHANGELOG.md` |
| Eval + traces | `eval/cases.json`, `data/personas.json`, `scripts/run_evals.py` → `eval_results/` |
| Dashboard | `/` shows transcript, intent, gate result and the database row (or why none) for every call |

### Daily job and the list

`numbers(id, number, flag, answered_on, label, persona)`; `flag` is `eligible`, `answered` or `opt_out`. The job:

- calls only rows that are `eligible`, or `answered` on an *earlier* day (so each person is asked once per day);
- never calls an `opt_out` number, a number that is not on the list, or a missing number (the gate blocks it and the blocked attempt is still logged as a call row with the reason);
- claims the day in `job_runs` (primary key = day), so a restart or second worker cannot run it twice; the start and finish times are logged there and every call has its own `started_at`/`ended_at`.

No telephony provider is wired in, so the job places **simulated** calls (allowed by the assignment): the real Gemini conversation runs against the scripted persona stored on the row (`data/personas.json`). The dashboard's "Call someone live" panel is the real spoken path: you talk into the browser, Gemini transcribes each turn, answers, and speaks the reply.

### Safety (what is code, what is prompt)

- **Before the call (code):** missing / invalid number, not on the list, opted out, already answered today → no call.
- **During the call:** the prompt tells Gemini to ask at most one clarifying question, never pick a make, refuse sales / payments / email / extra numbers / speaking for Sharif. In code, "do not call me again" (English or Persian) is detected from the caller's own words and ends the call, so opt-out does not depend on the model; an agent reply containing a phone number, email or link is replaced.
- **Before the write (code):** `intent == prefer`, `complete`, and every stored field needs a verbatim **evidence quote** that really occurs in what the caller said. A brand the model "heard" but the caller never said is dropped. Opt-out stores only the flag on the number, no preference row.

Added idea (the creativity point): the evidence-quote check above. It turns "do not invent the make" from a prompt wish into something the code verifies, and the quotes appear in every trace.

## Run locally

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
python -m pytest -q tests                     # no Gemini needed
export GEMINI_API_KEY=...                     # needs a VPN if Google is blocked for you
DJANGO_DEBUG=1 uvicorn personal_site.asgi:application --host 127.0.0.1 --port 8000
```

Open http://127.0.0.1:8000. Without `GEMINI_API_KEY` the app runs a rule-based stand-in and says so in a banner and in the `provider` column of every call (`offline-rules`). It exists to test the pipeline, **not** as evidence for the assignment.

Run the daily job by hand: `python scripts/run_daily_job.py` (add `--force` to re-run today; answered numbers are still skipped).

## Run the eval and produce the four traces

```bash
python scripts/run_evals.py --location local            # caller lines as text, Gemini does the conversation
python scripts/run_evals.py --location local --audio    # each caller line is spoken by Gemini TTS and
                                                        # transcribed by Gemini before the agent replies
```

`--location hamravesh` labels a run done inside the container (use `--print-traces` to copy the Markdown out of the Hamravesh shell). The script refuses to run without a Gemini key unless you pass `--allow-offline`.

It uses a fresh database each run, plays the four required cases (clear, noisy, ambiguous, out of scope) plus two extras (opt-out stores opt-out only; a number not on the list is never called), checks each against what the assignment asks for, and writes:

- `eval_results/traces_<prompt>_<provider>.md`: per case the number, full transcript, prompt version, extracted intent, gate result, the SQL/row written or the reason none was, PASS/FAIL and the reason for each failure;
- `eval_results/history.md` / `history.json`: one line per run with what the prompt change **fixed** and **broke** versus the previous run. Copy that into `PROMPT_CHANGELOG.md`.

> **Status:** the traces for the submission have to be generated with a real Gemini key. This repository was built in an environment with no Gemini access, so only the offline stand-in was run (all cases pass there, which proves the plumbing, not the prompt). Run the commands above, then commit `eval_results/`.

## Deploy on Hamravesh

1. Push to GitHub/GitLab/Hamgit and share the repo with the course staff.
2. In `console.hamravesh.com` create an application from the Git repository: Dockerfile `./Dockerfile`, build context `.`, service port `8000`, empty start command.
3. Attach a **persistent disk mounted at `/srv/storage`** (SQLite lives there; without it the list and results vanish on redeploy).
4. Environment variables: `GEMINI_API_KEY` (required for real calls), `ADMIN_TOKEN` (strongly recommended: the dashboard shows numbers and transcripts), optional `GEMINI_BASE_URL`, `GEMINI_MODEL`, `GEMINI_TTS_MODEL`, `GEMINI_VOICE`, `DAILY_CALL_TIME`, `TZ_NAME`, `PROMPT_VERSION`, `DJANGO_ALLOWED_HOSTS`.
5. If Docker Hub or PyPI is unreachable at build time use the AIN-2 build args: `PYTHON_IMAGE=hub.hamdocker.ir/library/python:3.12-slim`, `PIP_INDEX_URL=<reachable mirror>`.
6. Keep **one** replica / one uvicorn worker (the scheduler thread and live-call sessions live in the process).
7. If the disk mounts root-owned and the app cannot write, set the disk's user/group to 999 or run the container as root for that mount.

**Gemini from Iran:** servers hosted in Iran usually cannot reach `generativelanguage.googleapis.com`. Either point `GEMINI_BASE_URL` at a relay you control that forwards to the Gemini API, or run locally with a VPN (the assignment accepts this). Say in the submission which one the traces come from; the trace header records it (`--location`).

## Endpoints

`GET /healthz`, `GET /api/state`, `GET /api/calls`, `GET /api/calls/<id>`, `GET /api/preferences`, `GET|POST /api/numbers`, `POST /api/job/run`, `POST /api/calls/start`, `POST /api/calls/<id>/turn` (`{"text"}` or `{"audio_b64","mime_type"}`), `POST /api/calls/<id>/end`. If `ADMIN_TOKEN` is set, send it as `X-Admin-Token`.

## Submission checklist

- [ ] Repository shared with the course staff
- [ ] Traces generated with Gemini and committed in `eval_results/` (say whether Hamravesh or local)
- [ ] `PROMPT_CHANGELOG.md` filled in from `eval_results/history.md`
- [ ] Public Hamravesh address (if deployed): ________________

## Known limits

- Real phone calls are not placed; the daily job is simulated and the live path is browser speech.
- Speech goes in as a short push-to-talk clip per turn (no streaming / barge-in), which matches "transcribe each spoken turn, then reply".
- Django views, the dashboard JavaScript, the Docker build and every Gemini request were written without being executed (no Django, network or Gemini access where this was built). The framework-free logic in `app/` has 32 passing tests; run the app once locally and check `/healthz` before relying on it.
