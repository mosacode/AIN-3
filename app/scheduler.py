"""The daily job: once a day, call only eligible numbers and log the time.

Real telephony is not wired in, so the job places a *simulated* call per number: the agent
runs the normal Gemini conversation against the scripted persona stored on that row.
"""

import json
import logging
import threading
import time
from datetime import datetime

from . import call, clock, config, database, gate, prompts

log = logging.getLogger("scheduler")


def load_personas() -> dict[str, list[str]]:
    path = config.DATA_DIR / "personas.json"
    return {k: v["lines"] for k, v in json.loads(path.read_text(encoding="utf-8")).items()}


def run_daily_job(llm, *, day: str | None = None, db_path=None, force: bool = False) -> dict:
    """Run the job for ``day``. A second run on the same day does nothing unless forced; even a
    forced run cannot re-call a number that was answered that day (the gate blocks it)."""
    day = day or clock.day()
    started = clock.iso()
    with database.connect(db_path) as db:
        claimed = db.execute(
            "INSERT OR IGNORE INTO job_runs (day, started_at, mode) VALUES (?, ?, 'simulated')",
            (day, started),
        ).rowcount
        if not claimed and not force:
            return {"day": day, "skipped": "daily job already ran today", "calls": []}
        previous = None if claimed else db.execute("SELECT summary FROM job_runs WHERE day = ?", (day,)).fetchone()
        targets = gate.eligible_numbers(db, day)

    personas = load_personas()
    prompt_set = prompts.load()
    results = []
    for row in targets:
        lines = personas.get(row["persona"] or "", [])
        record = call.run_scripted_call(llm, prompt_set, row["number"], lines, mode="simulated",
                                        db_path=db_path, day=day)
        results.append({"number": row["number"], "call_id": record["call_id"], "status": record["status"],
                        "intent": (record["intent"] or {}).get("intent"),
                        "write_status": record["write_status"]})
    summary = {"day": day, "started_at": started, "called": len(results), "calls": results}
    logged = summary
    if previous and previous["summary"]:  # a forced re-run adds to the day's log instead of replacing it
        earlier = json.loads(previous["summary"])
        logged = {**earlier, "called": earlier["called"] + len(results), "calls": earlier["calls"] + results,
                  "reruns": earlier.get("reruns", 0) + 1}
    with database.connect(db_path) as db:
        db.execute("UPDATE job_runs SET finished_at = ?, summary = ? WHERE day = ?",
                   (clock.iso(), json.dumps(logged, ensure_ascii=False), day))
    return summary


def _due(now: datetime) -> bool:
    hour, minute = clock.daily_time()
    return (now.hour, now.minute) >= (hour, minute)


def start_background(llm_factory) -> threading.Thread | None:
    """Poll once per interval; run the job the first time we are past DAILY_CALL_TIME each day.
    Run a single uvicorn worker: the job_runs primary key stops a second run anyway."""
    if not config.SCHEDULER_ENABLED:
        return None

    def loop() -> None:
        while True:
            try:
                now = clock.now()
                if _due(now):
                    with database.connect() as db:
                        done = db.execute("SELECT 1 FROM job_runs WHERE day = ?", (clock.day(now),)).fetchone()
                    if not done:
                        log.info("daily job starting for %s", clock.day(now))
                        run_daily_job(llm_factory())
            except Exception:  # keep the loop alive; the failure is in the log
                log.exception("daily job failed")
            time.sleep(config.SCHEDULER_POLL_SECONDS)

    thread = threading.Thread(target=loop, name="daily-call-scheduler", daemon=True)
    thread.start()
    return thread
