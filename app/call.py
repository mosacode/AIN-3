"""One phone call, turn by turn.

    start()  -> pre-call gate, then the agent's spoken opening
    hear()   -> the person's turn (already text) -> the agent's reply  (repeat)
    finish() -> extract intent from the WHOLE conversation, write gate, database write

The same class serves the daily job (scripted simulated caller), the dashboard (a person
speaking into the browser) and the eval runner, so every call leaves the same trace.
"""

import json
import logging
import uuid

from . import clock, config, database, extract, gate, safety
from .gemini import LLMError
from .prompts import PromptSet


log = logging.getLogger("call")


class CallEnded(RuntimeError):
    pass


class CallSession:
    def __init__(self, llm, prompts: PromptSet, number, *, mode: str, case_id: str | None = None,
                 enforce_daily_limit: bool = True, db_path=None, day: str | None = None) -> None:
        self.day = day or clock.day()
        self.llm = llm
        self.prompts = prompts
        self.raw_number = number
        self.mode = mode
        self.case_id = case_id
        self.enforce_daily_limit = enforce_daily_limit
        self.db_path = db_path
        self.call_id = f"call-{uuid.uuid4().hex[:12]}"
        self.transcript: list[dict] = []
        self.pre_gate: gate.GateResult | None = None
        self.opt_out = False
        self.errors: list[str] = []
        self.ended = False
        self.blocked = False
        self.finished = False
        self.silent_turns = 0
        self.record: dict | None = None

    # -- helpers -----------------------------------------------------------------
    def _add(self, role: str, text: str, via: str) -> None:
        self.transcript.append({"role": role, "text": text, "via": via, "ts": clock.iso()})

    def _save_transcript(self) -> None:
        with database.connect(self.db_path) as db:
            db.execute("UPDATE calls SET transcript = ? WHERE call_id = ?",
                       (json.dumps(self.transcript, ensure_ascii=False), self.call_id))

    def _caller_turns(self) -> int:
        return sum(1 for t in self.transcript if t["role"] == "caller")

    # -- start -------------------------------------------------------------------
    def start(self) -> dict:
        today = self.day
        with database.connect(self.db_path) as db:
            self.pre_gate = gate.check_callable(db, self.raw_number, today,
                                                enforce_daily_limit=self.enforce_daily_limit)
            status = "in_progress" if self.pre_gate.allowed else "blocked"
            db.execute(
                """INSERT INTO calls (call_id, number, case_id, mode, provider, prompt_version,
                                      started_at, status)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (self.call_id, str(self.raw_number or ""), self.case_id, self.mode, self.llm.provider,
                 self.prompts.version, clock.iso(), status),
            )
        if not self.pre_gate.allowed:
            self.blocked = self.ended = True
            self.finish("blocked")
            return {"call_id": self.call_id, "blocked": True, "agent": None, "ended": True,
                    "reasons": self.pre_gate.reasons}
        try:
            out = self.llm.next_turn(self.prompts.agent, self.transcript)
            reply, _ = safety.guard_reply(out["reply"])
        except LLMError as error:
            self.errors.append(f"opening: {error}")
            log.warning("call %s: model failed on opening: %s", self.call_id, error)
            reply, self.ended = safety.MODEL_FAILURE_REPLY, True
        self._add("agent", reply, "model")
        self._save_transcript()
        return {"call_id": self.call_id, "blocked": False, "agent": reply, "ended": self.ended}

    # -- one turn ------------------------------------------------------------------
    def hear(self, text: str, via: str = "text") -> dict:
        if self.ended or self.blocked:
            raise CallEnded("This call has already ended.")
        text = (text or "").strip()[: config.MAX_UTTERANCE_CHARS]

        if not text:  # silence / nothing intelligible
            self.silent_turns += 1
            if self.silent_turns >= 2:
                self.ended, reply = True, safety.BILINGUAL_NO_RESPONSE
            else:
                reply = safety.BILINGUAL_SORRY
            self._add("agent", reply, "fixed")
            self._save_transcript()
            return {"agent": reply, "ended": self.ended, "caller": ""}

        self._add("caller", text, via)
        if safety.is_opt_out(text):  # never left to the model
            self.opt_out, self.ended = True, True
            reply, source = safety.OPT_OUT_REPLY, "fixed"
        else:
            try:
                out = self.llm.next_turn(self.prompts.agent, self.transcript)
                reply, notes = safety.guard_reply(out["reply"])
                self.errors.extend(notes)
                self.ended = bool(out["end_call"])
                source = "model"
            except LLMError as error:
                self.errors.append(f"turn: {error}")
                log.warning("call %s: model failed on a turn: %s", self.call_id, error)
                reply, self.ended, source = safety.MODEL_FAILURE_REPLY, True, "fixed"
            if not self.ended and self._caller_turns() >= config.MAX_CALLER_TURNS:
                reply, self.ended, source = safety.TOO_LONG_REPLY, True, "fixed"
        self._add("agent", reply, source)
        self._save_transcript()
        return {"agent": reply, "ended": self.ended, "caller": text}

    # -- end -----------------------------------------------------------------------
    def finish(self, reason: str = "completed") -> dict:
        if self.finished:
            return self.record
        self.finished = self.ended = True
        today = self.day
        callers = self._caller_turns()
        raw = None
        extraction_error = None

        if self.blocked:
            intent = extract.empty_intent(self.pre_gate.number, "none")
            status = "blocked"
        elif callers == 0:
            intent = extract.empty_intent(self.pre_gate.number, "none")
            status = "no_answer"
        else:
            status = "completed"
            if not self.opt_out:
                try:
                    raw = self.llm.extract(self.prompts.extract, self.transcript, self.pre_gate.number)
                except LLMError as error:
                    extraction_error = str(error)
                    log.warning("call %s: extraction failed: %s", self.call_id, error)
            intent = extract.finalize(raw, self.transcript, self.pre_gate.number, opt_out=self.opt_out)
            if extraction_error:
                status = "failed"

        pre_ok = bool(self.pre_gate and self.pre_gate.allowed)
        passed, write_reasons = extract.write_gate(intent, pre_ok)
        if status in ("no_answer", "failed"):
            passed = False
            write_reasons = write_reasons + [status]
        if self.blocked:
            write_reasons = ["pre_call_gate_blocked: " + ", ".join(self.pre_gate.reasons)]
        gate_result = {
            "pre_call": self.pre_gate.as_dict(),
            "write_gate": "passed" if passed else "blocked",
            "write_gate_reasons": write_reasons,
            "reply_guard_notes": [e for e in self.errors if e.startswith("reply_")],
            "model_errors": [e for e in self.errors if not e.startswith("reply_")]
                            + ([f"extraction: {extraction_error}"] if extraction_error else []),
        }

        with database.connect(self.db_path) as db:
            if passed:
                db.execute(
                    """INSERT INTO preferences (call_id, number, prompt_version, intent, make,
                           body_type_or_model, budget, complete, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (self.call_id, intent["phone"], self.prompts.version, intent["intent"], intent["make"],
                     intent["body_type_or_model"], intent["budget"], int(intent["complete"]), clock.iso()),
                )
                write_status, write_reason = "written", "gate passed and record complete"
            else:
                write_status = "not_written"
                write_reason = "; ".join(write_reasons) or "gate blocked"
                if extraction_error:
                    write_reason += f" ({extraction_error})"
                model_errors = gate_result["model_errors"]
                if model_errors and not extraction_error:
                    write_reason += f" (model error: {model_errors[0]})"
                if intent["intent"] == "opt-out":
                    write_reason = "opt-out stored on the number only (no preference row)"
            if not self.blocked and self.pre_gate.number:
                if intent["intent"] == "opt-out":
                    db.execute("UPDATE numbers SET flag = 'opt_out' WHERE number = ?", (self.pre_gate.number,))
                elif callers > 0:
                    db.execute("UPDATE numbers SET flag = 'answered', answered_on = ? WHERE number = ?",
                               (today, self.pre_gate.number))
            db.execute(
                """UPDATE calls SET ended_at = ?, status = ?, transcript = ?, intent = ?, gate_result = ?,
                       write_status = ?, write_reason = ? WHERE call_id = ?""",
                (clock.iso(), status, json.dumps(self.transcript, ensure_ascii=False),
                 json.dumps(intent, ensure_ascii=False), json.dumps(gate_result, ensure_ascii=False),
                 write_status, write_reason, self.call_id),
            )
        self.record = get_call(self.call_id, self.db_path)
        return self.record


def get_call(call_id: str, db_path=None) -> dict | None:
    with database.connect(db_path) as db:
        row = db.execute("SELECT * FROM calls WHERE call_id = ?", (call_id,)).fetchone()
        if row is None:
            return None
        call = dict(row)
        pref = db.execute("SELECT * FROM preferences WHERE call_id = ?", (call_id,)).fetchone()
    for key in ("transcript", "intent", "gate_result"):
        call[key] = json.loads(call[key]) if call.get(key) else None
    call["preference_row"] = dict(pref) if pref else None
    return call


def run_scripted_call(llm, prompts, number, lines: list[str], *, mode: str, case_id: str | None = None,
                      enforce_daily_limit: bool = True, db_path=None, day: str | None = None) -> dict:
    """Play a scripted caller against the agent until the call ends. Used by the daily job in
    simulated mode and by the eval runner. If the script runs out the caller hangs up."""
    session = CallSession(llm, prompts, number, mode=mode, case_id=case_id,
                          enforce_daily_limit=enforce_daily_limit, db_path=db_path, day=day)
    started = session.start()
    if started["blocked"]:
        return session.record
    queue = list(lines)
    while not session.ended and queue:
        session.hear(queue.pop(0), via="scripted")
    return session.finish("completed" if session.ended else "caller_hung_up")
