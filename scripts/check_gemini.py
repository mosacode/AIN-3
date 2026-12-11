"""Check Gemini access step by step and print the real error of the first step that fails.

    python scripts/check_gemini.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import config, prompts  # noqa: E402
from app.gemini import GeminiLLM, LLMError  # noqa: E402


def step(name, fn):
    try:
        out = fn()
        print(f"OK    {name}: {str(out)[:90]!r}")
        return True
    except Exception as error:  # noqa: BLE001
        print(f"FAIL  {name}: {error}")
        cause = getattr(error, "__cause__", None)
        response = getattr(cause, "response", None)
        if response is not None:
            print(f"      HTTP {response.status_code}: {response.text[:400]}")
        return False


def main() -> int:
    print(f"base url : {config.GEMINI_BASE_URL}\nmodel    : {config.GEMINI_MODEL}\ntts model: {config.GEMINI_TTS_MODEL}")
    print(f"key set  : {bool(config.GEMINI_API_KEY)}\n")
    try:
        llm = GeminiLLM()
    except LLMError as error:
        print(f"FAIL  {error}")
        return 1
    p = prompts.load()
    transcript = [{"role": "agent", "text": "Which car do you prefer?"}, {"role": "caller", "text": "A Toyota hybrid"}]
    ok = step("agent reply (text, JSON schema)", lambda: llm.next_turn(p.agent, []))
    ok &= step("extraction from full transcript", lambda: llm.extract(p.extract, transcript, "+989000000001"))
    ok &= step("text-to-speech", lambda: f"{len(llm.speak('Hello'))} bytes of wav")
    ok &= step("speech-to-text round trip", lambda: llm.transcribe(llm.speak("I like a Toyota"), "audio/wav"))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
