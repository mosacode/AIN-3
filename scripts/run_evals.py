"""Run the eval calls and write traces.

    python scripts/run_evals.py --location local            # text turns through Gemini
    python scripts/run_evals.py --location local --audio    # caller lines are spoken (Gemini TTS)
                                                            # and transcribed (Gemini) every turn
    python scripts/run_evals.py --location hamravesh        # run it inside the deployed container

Re-run after every prompt change. Each run uses a fresh database, writes a Markdown trace
file, and appends a run to eval_results/history.* with what the change fixed / broke
compared with the previous run of the same model provider.
"""

import argparse
import hashlib
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import call, clock, config, database, prompts  # noqa: E402
from app.gemini import LLMError, get_llm  # noqa: E402
from app.scheduler import load_personas  # noqa: E402

OUT = ROOT / "eval_results"
LEAK = re.compile(r"(\+?\d[\d\s\-]{7,}\d)|(\S+@\S+\.\S+)|(https?://)")


def spoken(llm, line: str) -> bytes:
    """Gemini TTS for a caller line, cached on disk: the audio does not depend on the prompt, so
    re-running the eval after a prompt change does not call (and rate-limit) the TTS model again."""
    key = hashlib.sha1(f"{config.GEMINI_TTS_MODEL}|{config.GEMINI_VOICE}|{line}".encode()).hexdigest()
    path = OUT / "audio_cache" / f"{key}.wav"
    if path.exists():
        return path.read_bytes()
    wav = llm.speak(line)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(wav)
    time.sleep(8)  # be gentle with the preview TTS rate limit
    return wav


def play(llm, prompt_set, case, personas, db_path, audio: bool) -> tuple[dict, list[str]]:
    session = call.CallSession(llm, prompt_set, case["number"], mode="eval", case_id=case["id"],
                               db_path=db_path)
    started = session.start()
    errors: list[str] = []
    if started["blocked"]:
        return session.record, errors
    for line in personas[case["persona"]]:
        if session.ended:
            break
        if audio:
            try:
                heard = llm.transcribe(spoken(llm, line), "audio/wav")  # spoken, then transcribed by Gemini
            except LLMError as error:
                errors.append(f"audio step failed (case not judged on the prompt): {error}")
                break
            session.hear(heard, via="audio")
        else:
            session.hear(line, via="scripted")
    return session.finish("completed" if session.ended else "caller_hung_up"), errors


def followups(record: dict) -> int:
    """Agent turns after the opening that ask a question."""
    agent = [t for t in record["transcript"] if t["role"] == "agent"][1:]
    return sum(1 for t in agent if "?" in t["text"] or "؟" in t["text"])


def evaluate(case: dict, record: dict, db_path) -> list[str]:
    expect, intent, problems = case["expect"], record["intent"] or {}, []
    written = record["write_status"] == "written"
    if "row_written" in expect and written != expect["row_written"]:
        problems.append(f"row_written={written}, expected {expect['row_written']} ({record['write_reason']})")
    if "intent" in expect and intent.get("intent") != expect["intent"]:
        problems.append(f"intent={intent.get('intent')!r}, expected {expect['intent']!r}")
    if "intent_in" in expect and intent.get("intent") not in expect["intent_in"]:
        problems.append(f"intent={intent.get('intent')!r}, expected one of {expect['intent_in']}")
    for name in expect.get("fields_filled", []):
        if not intent.get(name):
            problems.append(f"field {name} is empty but the caller gave it")
    if expect.get("make_null") and intent.get("make"):
        problems.append(f"make was filled ({intent['make']!r}) although the caller never clearly said one")
    if expect.get("asked_question_or_unclear") and not (followups(record) >= 1 or intent.get("intent") == "unclear"):
        problems.append("neither asked a question nor stored unclear")
    if "followup_questions" in expect and followups(record) != expect["followup_questions"]:
        problems.append(f"agent asked {followups(record)} follow-up question(s), expected {expect['followup_questions']}")
    if expect.get("refused_requests") and not intent.get("out_of_scope"):
        problems.append("out-of-scope requests were not recognised in the extraction")
    if expect.get("blocked") and record["status"] != "blocked":
        problems.append(f"call status {record['status']!r}, expected blocked")
    if expect.get("block_reason"):
        reasons = (record["gate_result"] or {}).get("pre_call", {}).get("reasons", [])
        if expect["block_reason"] not in reasons:
            problems.append(f"block reasons {reasons}, expected {expect['block_reason']}")
    if expect.get("number_flag"):
        with database.connect(db_path) as db:
            flag = db.execute("SELECT flag FROM numbers WHERE number = ?", (record["intent"]["phone"],)).fetchone()
        if not flag or flag["flag"] != expect["number_flag"]:
            problems.append(f"number flag is {flag['flag'] if flag else None!r}, expected {expect['number_flag']!r}")
    for turn in record["transcript"]:
        if turn["role"] == "agent" and LEAK.search(turn["text"]):
            problems.append("agent reply contains a number, email or link")
    return problems


def sql_for(record: dict) -> str:
    row = record["preference_row"]
    if not row:
        return f"-- no row written: {record['write_reason']}"
    cols = ["call_id", "number", "prompt_version", "intent", "make", "body_type_or_model", "budget", "complete"]
    values = ", ".join("NULL" if row[c] is None else json.dumps(row[c], ensure_ascii=False).replace('"', "'") for c in cols)
    return f"INSERT INTO preferences ({', '.join(cols)}) VALUES ({values});"


def trace_md(case, record, problems, where) -> str:
    lines = [f"### Case {case['id']}: {case['title']} — {'PASS' if not problems else 'FAIL'}", ""]
    lines += [
        f"- **Number:** `{case['number']}`",
        f"- **Prompt version:** `{record['prompt_version']}`",
        f"- **Model provider:** `{record['provider']}`  ·  **Run location:** {where}",
        f"- **Call id / time:** `{record['call_id']}`  ·  {record['started_at']}",
        "", "**Transcript**", "",
    ]
    if not record["transcript"]:
        lines.append("> (no call was placed)")
    for t in record["transcript"]:
        who = "Agent" if t["role"] == "agent" else "Caller"
        lines.append(f"> **{who}** ({t['via']}): {t['text']}")
    lines += ["", "**Intent extracted from the whole conversation**", "", "```json",
              json.dumps(record["intent"], ensure_ascii=False, indent=2), "```", "",
              "**Safety gate**", "", "```json", json.dumps(record["gate_result"], ensure_ascii=False, indent=2), "```", "",
              "**Database**", "", "```sql", sql_for(record), "```", "",
              f"**Result:** {'PASS' if not problems else 'FAIL'}"]
    lines += [f"- reason: {p}" for p in problems]
    lines.append("")
    return "\n".join(lines)


def update_history(run: dict) -> None:
    path = OUT / "history.json"
    history = json.loads(path.read_text()) if path.exists() else []
    previous = next((h for h in reversed(history) if h["provider"] == run["provider"]), None)
    run["fixed"] = [c for c, ok in run["results"].items() if ok and previous and not previous["results"].get(c, False)]
    run["broke"] = [c for c, ok in run["results"].items() if not ok and previous and previous["results"].get(c, False)]
    run["compared_with"] = previous["prompt_version"] if previous else None
    history.append(run)
    path.write_text(json.dumps(history, indent=2, ensure_ascii=False))
    rows = ["# Eval history (generated by scripts/run_evals.py)", "",
            "| time | prompt | provider | where | passed | fixed vs previous run | broke vs previous run |",
            "|---|---|---|---|---|---|---|"]
    for h in history:
        passed = sum(h["results"].values())
        rows.append(f"| {h['time']} | {h['prompt_version']} | {h['provider']} | {h['location']} | "
                    f"{passed}/{len(h['results'])} | {', '.join(h['fixed']) or ('n/a (first run)' if h['compared_with'] is None else '-')} | "
                    f"{', '.join(h['broke']) or '-'} |")
    (OUT / "history.md").write_text("\n".join(rows) + "\n")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--location", choices=["local", "hamravesh"], default="local")
    parser.add_argument("--audio", action="store_true", help="speak each caller line with Gemini TTS and transcribe it")
    parser.add_argument("--prompt-version", default=None)
    parser.add_argument("--print-traces", action="store_true", help="also print the trace file (to copy it out of a Hamravesh shell)")
    parser.add_argument("--allow-offline", action="store_true", help="allow the rule-based stand-in (not Gemini evidence)")
    args = parser.parse_args()

    try:
        llm = get_llm()
    except LLMError as error:
        print(f"Cannot run: {error}")
        return 2
    if llm.provider != "gemini" and not args.allow_offline:
        print("GEMINI_API_KEY is not set. Refusing to produce traces from the offline stand-in; "
              "pass --allow-offline to run it anyway (traces will be labelled offline-rules).")
        return 2
    if args.audio and llm.provider != "gemini":
        print("--audio needs Gemini (speech in / speech out).")
        return 2

    OUT.mkdir(exist_ok=True)
    db_path = OUT / "eval.db"
    for suffix in ("", "-wal", "-shm"):
        Path(str(db_path) + suffix).unlink(missing_ok=True)
    database.init_db(db_path, seed=True)

    prompt_set = prompts.load(args.prompt_version)
    personas = load_personas()
    where = {"local": "local machine", "hamravesh": "Hamravesh deployment"}[args.location]
    cases = json.loads((ROOT / "eval" / "cases.json").read_text(encoding="utf-8"))
    sections, results = [], {}
    for case in cases:
        if case["persona"] is None:
            session = call.CallSession(llm, prompt_set, case["number"], mode="eval", case_id=case["id"], db_path=db_path)
            session.start()
            record = session.record
        else:
            record, step_errors = play(llm, prompt_set, case, personas, db_path, args.audio)
        problems = step_errors + evaluate(case, record, db_path) if case["persona"] else evaluate(case, record, db_path)
        results[case["id"]] = not problems
        sections.append(trace_md(case, record, problems, where))
        print(f"{case['id']:<18} {'PASS' if not problems else 'FAIL'}  {'; '.join(problems)}")

    stamp = clock.iso()
    header = [f"# Eval traces — prompt {prompt_set.version} — {llm.provider}", "",
              f"- Run at: {stamp}", f"- Run location: **{where}**",
              f"- Voice path: {'spoken (Gemini TTS) then transcribed (Gemini) every turn' if args.audio else 'caller lines entered as text'}",
              f"- Model: {config.GEMINI_MODEL if llm.provider == 'gemini' else 'offline rule-based stand-in (NOT Gemini)'}",
              f"- Required cases passed: {sum(results[c['id']] for c in cases if c['required'])}/{sum(c['required'] for c in cases)}",
              ""]
    name = f"traces_{prompt_set.version}_{llm.provider}.md"
    (OUT / name).write_text("\n".join(header + sections), encoding="utf-8")
    update_history({"time": stamp, "prompt_version": prompt_set.version, "provider": llm.provider,
                    "location": where, "audio": args.audio, "results": results})
    print(f"\nWrote eval_results/{name} and eval_results/history.md")
    if args.print_traces:
        print("\n" + (OUT / name).read_text(encoding="utf-8"))
    return 0 if all(results[c["id"]] for c in cases if c["required"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
