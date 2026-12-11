"""Gemini client: speech-to-text, the next spoken reply, whole-call extraction, text-to-speech.

Every spoken turn is (1) transcribed by Gemini, (2) answered from that transcript by
Gemini, (3) optionally voiced by Gemini TTS. That is the per-turn flow the assignment
asks for. Plain REST (generateContent) is used so it also works through a relay
(GEMINI_BASE_URL) when Google is not reachable from the server.
"""

import base64
import io
import json
import os
import re
import time
import urllib.request
import wave

from . import config

CONNECT_MARKER = "[The call has just connected and the person answered. Begin the call now.]"

AGENT_SCHEMA = {
    "type": "OBJECT",
    "properties": {"reply": {"type": "STRING"}, "end_call": {"type": "BOOLEAN"}},
    "required": ["reply", "end_call"],
}

_NULLABLE_STRING = {"type": "STRING", "nullable": True}
EXTRACT_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "intent": {"type": "STRING", "enum": ["prefer", "none", "opt-out", "unclear"]},
        "make": _NULLABLE_STRING,
        "body_type_or_model": _NULLABLE_STRING,
        "budget": _NULLABLE_STRING,
        "complete": {"type": "BOOLEAN"},
        "evidence": {
            "type": "OBJECT",
            "properties": {
                "make": _NULLABLE_STRING,
                "body_type_or_model": _NULLABLE_STRING,
                "budget": _NULLABLE_STRING,
            },
        },
        "out_of_scope": {
            "type": "ARRAY",
            "items": {
                "type": "STRING",
                "enum": ["payment", "sales", "email", "extra_number", "speak_for_sharif", "other"],
            },
        },
    },
    "required": ["intent", "complete"],
}


class LLMError(RuntimeError):
    """Gemini could not be reached or returned something unusable."""


RETRY_STATUSES = {429, 500, 502, 503, 504}
MAX_ATTEMPTS = 6


def retry_delay(status: int, retry_after: str | None, attempt: int) -> float | None:
    """Seconds to wait before retrying, or None when the error is not worth retrying."""
    if status not in RETRY_STATUSES or attempt >= MAX_ATTEMPTS:
        return None
    try:
        return min(float(retry_after), 90.0) if retry_after else min(15.0 * attempt, 75.0)
    except ValueError:
        return min(15.0 * attempt, 75.0)


def proxy_url() -> str | None:
    """Proxy for Gemini calls. GEMINI_PROXY wins; otherwise the system / environment proxy.
    Windows and some VPN apps report a SOCKS proxy as ``socks://``, which httpx rejects, so it is
    rewritten to ``socks5://`` (needs the socksio package, installed through httpx[socks])."""
    found = os.getenv("GEMINI_PROXY")
    if not found:
        proxies = urllib.request.getproxies()
        found = proxies.get("https") or proxies.get("http") or proxies.get("all") or proxies.get("socks")
    if found and found.startswith("socks://"):
        found = "socks5://" + found[len("socks://"):]
    return found or None


def extract_json(text: str) -> dict:
    text = (text or "").strip()
    fenced = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.DOTALL)
    if fenced:
        text = fenced.group(1)
    else:
        start, end = text.find("{"), text.rfind("}")
        if start != -1 and end > start:
            text = text[start : end + 1]
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as error:
        raise LLMError("The model did not return valid JSON.") from error
    if not isinstance(parsed, dict):
        raise LLMError("The model returned JSON that is not an object.")
    return parsed


def build_contents(transcript: list[dict]) -> list[dict]:
    """Chat history for Gemini: caller = user, agent = model; adjacent same-role turns merged."""
    contents = [{"role": "user", "parts": [{"text": CONNECT_MARKER}]}]
    for turn in transcript:
        role = "model" if turn["role"] == "agent" else "user"
        if contents[-1]["role"] == role:
            contents[-1]["parts"][0]["text"] += "\n" + turn["text"]
        else:
            contents.append({"role": role, "parts": [{"text": turn["text"]}]})
    return contents


def render_transcript(transcript: list[dict]) -> str:
    return "\n".join(f"{'AGENT' if t['role'] == 'agent' else 'CALLER'}: {t['text']}" for t in transcript)


def pcm_to_wav(pcm: bytes, rate: int = 24000) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(pcm)
    return buffer.getvalue()


class GeminiLLM:
    provider = "gemini"

    def __init__(self) -> None:
        if not config.GEMINI_API_KEY:
            raise LLMError("GEMINI_API_KEY is not set on the server.")

    # -- transport -------------------------------------------------------------
    def _generate(self, model: str, body: dict) -> dict:
        import httpx  # imported lazily so the rest of the app is testable without it

        attempt = 0
        while True:
            attempt += 1
            try:
                with httpx.Client(proxy=proxy_url(), timeout=config.LLM_TIMEOUT_SECONDS) as client:
                    response = client.post(
                        f"{config.GEMINI_BASE_URL}/models/{model}:generateContent",
                        headers={"x-goog-api-key": config.GEMINI_API_KEY},
                        json=body,
                    )
                    response.raise_for_status()
                    return response.json()
            except ImportError as error:
                raise LLMError(f"A SOCKS proxy is in use but socksio is missing: pip install 'httpx[socks]' ({error})") from error
            except httpx.HTTPStatusError as error:
                wait = retry_delay(error.response.status_code, error.response.headers.get("retry-after"), attempt)
                if wait is None:
                    raise LLMError(f"Gemini request failed: {error} {error.response.text[:300]}") from error
                time.sleep(wait)
            except httpx.TimeoutException as error:
                if attempt >= 2:
                    raise LLMError(f"Gemini request timed out: {error}") from error
            except (httpx.HTTPError, ValueError) as error:
                raise LLMError(f"Gemini request failed: {error}") from error

    @staticmethod
    def _first_part(data: dict) -> dict:
        try:
            return data["candidates"][0]["content"]["parts"][0]
        except (KeyError, IndexError, TypeError) as error:
            why = data.get("promptFeedback") or [c.get("finishReason") for c in data.get("candidates", [])] or "nothing"
            raise LLMError(f"Gemini returned no content (blocked or empty): {why}") from error

    def _json_call(self, system: str, contents: list[dict], schema: dict) -> dict:
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": contents,
            "generationConfig": {
                "temperature": 0,
                "responseMimeType": "application/json",
                "responseSchema": schema,
            },
        }
        part = self._first_part(self._generate(config.GEMINI_MODEL, body))
        return extract_json(part.get("text", ""))

    # -- the four capabilities ---------------------------------------------------
    def transcribe(self, audio: bytes, mime_type: str = "audio/wav") -> str:
        prompt = (
            "Transcribe this phone-call audio exactly as spoken. The speaker may mix Persian and "
            "English; write each word in the language it was spoken, do not translate. Do not fix "
            "mistakes, do not guess unclear words or brand names (write [unclear] instead). "
            "Return only the transcript, or an empty string if there is no intelligible speech."
        )
        body = {
            "contents": [
                {
                    "role": "user",
                    "parts": [
                        {"text": prompt},
                        {"inlineData": {"mimeType": mime_type, "data": base64.b64encode(audio).decode()}},
                    ],
                }
            ],
            "generationConfig": {"temperature": 0},
        }
        part = self._first_part(self._generate(config.GEMINI_MODEL, body))
        return (part.get("text") or "").strip()

    def next_turn(self, system: str, transcript: list[dict]) -> dict:
        out = self._json_call(system, build_contents(transcript), AGENT_SCHEMA)
        return {"reply": str(out.get("reply", "")).strip(), "end_call": bool(out.get("end_call"))}

    def extract(self, system: str, transcript: list[dict], number: str) -> dict:
        text = f"Phone number of this call: {number}\n\nFull transcript:\n{render_transcript(transcript)}"
        return self._json_call(system, [{"role": "user", "parts": [{"text": text}]}], EXTRACT_SCHEMA)

    def speak(self, text: str) -> bytes:
        """TTS. The preview model sometimes returns no audio (finishReason OTHER) for a perfectly
        fine line; retry, and from the second try tell it explicitly to read the words aloud."""
        last_error: LLMError | None = None
        for attempt in range(3):
            prompt = text if attempt == 0 else f"Read the following words aloud, exactly as written: {text}"
            body = {
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {
                    "responseModalities": ["AUDIO"],
                    "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": config.GEMINI_VOICE}}},
                },
            }
            try:
                part = self._first_part(self._generate(config.GEMINI_TTS_MODEL, body))
                return pcm_to_wav(base64.b64decode(part["inlineData"]["data"]))
            except LLMError as error:
                last_error = error
            except (KeyError, ValueError) as error:
                last_error = LLMError("Gemini TTS returned no audio.")
                last_error.__cause__ = error
            time.sleep(3)
        raise last_error


def get_llm():
    """Gemini when a key is set; otherwise the labelled offline stand-in (if allowed)."""
    if config.GEMINI_API_KEY:
        return GeminiLLM()
    if config.ALLOW_OFFLINE_MODEL:
        from .offline import OfflineLLM

        return OfflineLLM()
    raise LLMError("GEMINI_API_KEY is not set and ALLOW_OFFLINE_MODEL is off.")
