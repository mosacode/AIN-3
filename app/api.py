"""Framework-free API logic (the Django views only translate HTTP to these calls)."""

import base64
import binascii
import threading
import time

from . import call, clock, config, database, extract, gate, phone, prompts, scheduler
from .gemini import LLMError, get_llm


class ApiError(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status, self.detail = status, detail


_sessions: dict[str, tuple[call.CallSession, float]] = {}
_lock = threading.Lock()
SESSION_TTL_SECONDS = 1800
MAX_AUDIO_BYTES = 2_000_000


def _llm():
    try:
        return get_llm()
    except LLMError as error:
        raise ApiError(503, str(error)) from error


def _evict() -> None:
    cutoff = time.monotonic() - SESSION_TTL_SECONDS
    for call_id in [k for k, (_, seen) in _sessions.items() if seen < cutoff]:
        session, _ = _sessions.pop(call_id)
        if not session.finished:
            session.finish("abandoned")


def state() -> dict:
    llm_provider = "gemini" if config.GEMINI_API_KEY else ("offline-rules" if config.ALLOW_OFFLINE_MODEL else "none")
    with database.connect() as db:
        numbers = database.rows(db, "SELECT id, number, label, flag, answered_on, persona FROM numbers ORDER BY id")
        jobs = database.rows(db, "SELECT * FROM job_runs ORDER BY day DESC LIMIT 14")
        counts = database.rows(db, "SELECT COUNT(*) AS n FROM preferences")[0]["n"]
    return {
        "provider": llm_provider,
        "model": config.GEMINI_MODEL if config.GEMINI_API_KEY else None,
        "prompt_version": prompts.current_version(),
        "prompt_versions": prompts.available(),
        "today": clock.day(),
        "daily_call_time": f"{config.DAILY_CALL_TIME} {config.TZ_NAME}",
        "scheduler_enabled": config.SCHEDULER_ENABLED,
        "numbers": numbers,
        "job_runs": jobs,
        "preference_rows": counts,
    }


def list_calls(limit: int = 50) -> list[dict]:
    with database.connect() as db:
        ids = [r["call_id"] for r in db.execute(
            "SELECT call_id FROM calls ORDER BY started_at DESC LIMIT ?", (max(1, min(limit, 200)),))]
    return [call.get_call(i) for i in ids]


def get_call(call_id: str) -> dict:
    found = call.get_call(call_id)
    if found is None:
        raise ApiError(404, "Unknown call.")
    return found


def list_preferences() -> list[dict]:
    with database.connect() as db:
        return database.rows(db, "SELECT * FROM preferences ORDER BY id DESC LIMIT 200")


def add_number(body: dict) -> dict:
    number = phone.normalize(body.get("number"))
    if number is None:
        raise ApiError(400, "That is not a valid phone number.")
    with database.connect() as db:
        db.execute("INSERT OR IGNORE INTO numbers (number, label, flag) VALUES (?, ?, 'eligible')",
                   (number, str(body.get("label") or "")[:60]))
    return {"number": number}


def run_job(force: bool = False) -> dict:
    return scheduler.run_daily_job(_llm(), force=force)


def start_call(body: dict) -> dict:
    llm = _llm()
    session = call.CallSession(llm, prompts.load(), body.get("number"), mode="web",
                               enforce_daily_limit=not config.ALLOW_REPEAT_CALLS)
    started = session.start()
    result = {**started, "provider": llm.provider, "prompt_version": session.prompts.version,
              "errors": [e for e in session.errors if not e.startswith("reply_")]}
    if started["blocked"]:
        result["record"] = session.record
        return result
    with _lock:
        _evict()
        _sessions[session.call_id] = (session, time.monotonic())
    result["audio_b64"] = _speech(llm, started["agent"])
    return result


def _speech(llm, text: str | None) -> str | None:
    if not text or llm.provider != "gemini":
        return None
    try:
        return base64.b64encode(llm.speak(text)).decode()
    except LLMError:
        return None  # the text reply is still shown


def _session(call_id: str) -> call.CallSession:
    with _lock:
        entry = _sessions.get(call_id)
        if entry is None:
            raise ApiError(404, "No live call with that id (it ended or expired).")
        _sessions[call_id] = (entry[0], time.monotonic())
        return entry[0]


def call_turn(call_id: str, body: dict) -> dict:
    session = _session(call_id)
    text, via = body.get("text"), "text"
    if body.get("audio_b64"):
        try:
            audio = base64.b64decode(body["audio_b64"], validate=True)
        except (binascii.Error, ValueError) as error:
            raise ApiError(400, "audio_b64 is not valid base64.") from error
        if len(audio) > MAX_AUDIO_BYTES:
            raise ApiError(413, "Audio clip is too long.")
        try:
            text = session.llm.transcribe(audio, str(body.get("mime_type") or "audio/wav"))
        except (LLMError, NotImplementedError) as error:
            raise ApiError(502, f"Speech-to-text failed: {error}") from error
        via = "audio"
    try:
        turn = session.hear(text or "", via=via)
    except call.CallEnded as error:
        raise ApiError(409, str(error)) from error
    result = {**turn, "audio_b64": _speech(session.llm, turn["agent"]),
              "errors": [e for e in session.errors if not e.startswith("reply_")]}
    if session.ended:
        result["record"] = _close(call_id)
    return result


def _close(call_id: str) -> dict:
    session = _session(call_id)
    record = session.finish("completed")
    with _lock:
        _sessions.pop(call_id, None)
    return record


def end_call(call_id: str) -> dict:
    return _close(call_id)
