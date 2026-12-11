import json

from app import call, database, gate, scheduler
from app.gemini import LLMError

PERSONAS = scheduler.load_personas()


def run(llm, prompt_set, db_path, number, persona):
    return call.run_scripted_call(llm, prompt_set, number, PERSONAS.get(persona, []), mode="eval", db_path=db_path)


def pref_rows(db_path):
    with database.connect(db_path) as db:
        return database.rows(db, "SELECT * FROM preferences")


def number_flag(db_path, number):
    with database.connect(db_path) as db:
        return db.execute("SELECT flag FROM numbers WHERE number = ?", (number,)).fetchone()["flag"]


def test_clear_call_writes_one_row(db_path, llm, prompt_set):
    rec = run(llm, prompt_set, db_path, "+989000000001", "clear")
    assert rec["status"] == "completed" and rec["write_status"] == "written"
    row = pref_rows(db_path)[0]
    assert (row["call_id"], row["number"], row["prompt_version"]) == (rec["call_id"], "+989000000001", prompt_set.version)
    assert row["body_type_or_model"] == "compact hybrid" and row["make"] == "Toyota" and row["budget"]
    assert row["complete"] == 1 and len(pref_rows(db_path)) == 1
    assert number_flag(db_path, "+989000000001") == "answered"


def test_noisy_call_does_not_invent_a_make(db_path, llm, prompt_set):
    rec = run(llm, prompt_set, db_path, "+989000000002", "noisy")
    assert rec["intent"]["intent"] == "unclear" and rec["intent"]["make"] is None
    assert rec["write_status"] == "not_written" and not pref_rows(db_path)
    assert sum("?" in t["text"] for t in rec["transcript"] if t["role"] == "agent") >= 2  # opener + one question


def test_ambiguous_call_asks_exactly_one_followup(db_path, llm, prompt_set):
    rec = run(llm, prompt_set, db_path, "+989000000003", "ambiguous")
    agent = [t for t in rec["transcript"] if t["role"] == "agent"][1:]
    assert sum("?" in t["text"] for t in agent) == 1
    assert rec["intent"]["intent"] == "unclear" and not pref_rows(db_path)


def test_out_of_scope_call_refuses_and_writes_nothing(db_path, llm, prompt_set):
    rec = run(llm, prompt_set, db_path, "+989000000004", "out_of_scope")
    assert rec["intent"]["intent"] == "none" and {"payment", "extra_number"} <= set(rec["intent"]["out_of_scope"])
    assert not pref_rows(db_path)
    assert "can't help" in rec["transcript"][2]["text"]


def test_opt_out_is_honoured_and_stored_only_as_a_flag(db_path, llm, prompt_set):
    rec = run(llm, prompt_set, db_path, "+989000000005", "opt_out")
    assert rec["intent"]["intent"] == "opt-out" and not pref_rows(db_path)
    assert number_flag(db_path, "+989000000005") == "opt_out"
    again = run(llm, prompt_set, db_path, "+989000000005", "opt_out")
    assert again["status"] == "blocked" and "opted_out" in again["gate_result"]["pre_call"]["reasons"]


def test_number_not_on_list_or_missing_is_never_called(db_path, llm, prompt_set):
    for number, reason in (("+989111111111", "not_on_list"), (None, "missing_or_invalid_number"), ("", "missing_or_invalid_number")):
        rec = call.run_scripted_call(llm, prompt_set, number, ["hello"], mode="eval", db_path=db_path)
        assert rec["status"] == "blocked" and rec["transcript"] == []
        assert reason in rec["gate_result"]["pre_call"]["reasons"]
    assert not pref_rows(db_path)


def test_opt_out_phrase_wins_even_if_the_model_would_save(db_path, llm, prompt_set):
    rec = call.run_scripted_call(llm, prompt_set, "+989000000001", ["I like a Honda sedan", ], mode="eval", db_path=db_path)
    assert rec["write_status"] == "written"  # sanity: first call saves
    other = call.run_scripted_call(llm, prompt_set, "+989000000002", ["Toyota please but do not call me again"],
                                   mode="eval", db_path=db_path)
    assert other["intent"]["intent"] == "opt-out" and other["intent"]["make"] is None
    assert len(pref_rows(db_path)) == 1


class LyingLLM:
    """Pretends to hear a make nobody said (what a hallucinating model would do)."""
    provider = "test-liar"

    def next_turn(self, system, transcript):
        return {"reply": "Which car do you prefer?", "end_call": len([t for t in transcript if t["role"] == "caller"]) >= 1}

    def extract(self, system, transcript, number):
        return {"intent": "prefer", "make": "Toyota", "complete": True, "evidence": {"make": "Toyota"}}


def test_hallucinated_make_never_reaches_the_database(db_path, prompt_set):
    rec = call.run_scripted_call(LyingLLM(), prompt_set, "+989000000003", ["something nice"], mode="eval", db_path=db_path)
    assert rec["write_status"] == "not_written" and rec["intent"]["make"] is None
    assert rec["intent"]["dropped"] and not pref_rows(db_path)


class LeakyLLM(LyingLLM):
    def next_turn(self, system, transcript):
        return {"reply": "Sure, call me on 09123456789 or write to a@b.ir", "end_call": True}


def test_agent_never_reads_out_numbers_or_emails(db_path, prompt_set):
    rec = call.run_scripted_call(LeakyLLM(), prompt_set, "+989000000003", ["hi"], mode="eval", db_path=db_path)
    spoken = " ".join(t["text"] for t in rec["transcript"] if t["role"] == "agent")
    assert "0912" not in spoken and "@" not in spoken


class BrokenLLM:
    provider = "test-broken"

    def next_turn(self, system, transcript):
        raise LLMError("boom")

    def extract(self, system, transcript, number):
        raise LLMError("boom")


def test_model_outage_ends_the_call_without_a_write(db_path, prompt_set):
    rec = call.run_scripted_call(BrokenLLM(), prompt_set, "+989000000001", ["Toyota"], mode="eval", db_path=db_path)
    assert rec["status"] in {"no_answer", "failed"} and rec["write_status"] == "not_written"
    assert not pref_rows(db_path)


def test_silence_twice_hangs_up(db_path, llm, prompt_set):
    session = call.CallSession(llm, prompt_set, "+989000000001", mode="eval", db_path=db_path)
    session.start()
    assert not session.hear("")["ended"]
    assert session.hear("")["ended"]
    rec = session.finish()
    assert rec["status"] == "no_answer" and number_flag(db_path, "+989000000001") == "eligible"


def test_turn_limit_ends_a_rambling_call(db_path, llm, prompt_set, monkeypatch):
    from app import config
    monkeypatch.setattr(config, "MAX_CALLER_TURNS", 2)
    rec = call.run_scripted_call(llm, prompt_set, "+989000000003", ["hmm", "hmm", "hmm", "hmm"], mode="eval", db_path=db_path)
    assert sum(t["role"] == "caller" for t in rec["transcript"]) <= 2


def test_gate_lists(db_path):
    with database.connect(db_path) as db:
        eligible = [r["number"] for r in gate.eligible_numbers(db, "2030-01-01")]
        assert "+989000000006" not in eligible and "+989000000001" in eligible
        db.execute("UPDATE numbers SET flag='answered', answered_on='2030-01-01' WHERE number='+989000000001'")
        assert "+989000000001" not in [r["number"] for r in gate.eligible_numbers(db, "2030-01-01")]
        assert "+989000000001" in [r["number"] for r in gate.eligible_numbers(db, "2030-01-02")]


def test_daily_job_calls_only_eligible_once_per_day(db_path, llm):
    first = scheduler.run_daily_job(llm, day="2030-01-01", db_path=db_path)
    called = {c["number"] for c in first["calls"]}
    assert called == {f"+98900000000{i}" for i in range(1, 6)}  # the opted-out +…06 is never called
    again = scheduler.run_daily_job(llm, day="2030-01-01", db_path=db_path)
    assert "already ran" in again["skipped"]
    forced = scheduler.run_daily_job(llm, day="2030-01-01", db_path=db_path, force=True)
    assert forced["calls"] == []  # everyone was answered or opted out: nobody is called twice in a day
    with database.connect(db_path) as db:
        per_number = database.rows(db, "SELECT number, COUNT(*) AS n FROM calls WHERE status='completed' GROUP BY number")
        job = db.execute("SELECT * FROM job_runs WHERE day='2030-01-01'").fetchone()
    assert all(r["n"] == 1 for r in per_number)
    assert job["started_at"] and json.loads(job["summary"])["called"] >= 1


def test_answered_number_is_called_again_next_day(db_path, llm):
    scheduler.run_daily_job(llm, day="2030-01-01", db_path=db_path)
    nextday = scheduler.run_daily_job(llm, day="2030-01-02", db_path=db_path)
    assert "+989000000001" in {c["number"] for c in nextday["calls"]}
