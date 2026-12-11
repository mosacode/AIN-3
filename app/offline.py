"""Rule-based stand-in for Gemini, used by tests and when no GEMINI_API_KEY is set.

It is NOT Gemini and does not read the versioned prompt. Everything that runs on it is
labelled provider="offline-rules" in the database, traces and dashboard, so offline runs
can never be mistaken for Gemini evidence. It exists so the pipeline (gate, call loop,
extraction, database write, scheduler) can be exercised without network access.
"""

import re

from . import safety

MAKES = {
    "toyota": "Toyota", "تویوتا": "Toyota", "honda": "Honda", "هوندا": "Honda",
    "bmw": "BMW", "بی ام و": "BMW", "mercedes": "Mercedes-Benz", "بنز": "Mercedes-Benz",
    "hyundai": "Hyundai", "هیوندای": "Hyundai", "kia": "Kia", "کیا": "Kia",
    "peugeot": "Peugeot", "پژو": "Peugeot", "samand": "Samand", "سمند": "Samand",
    "saipa": "Saipa", "سایپا": "Saipa", "ford": "Ford", "tesla": "Tesla", "تسلا": "Tesla",
    "mazda": "Mazda", "مزدا": "Mazda", "nissan": "Nissan", "volkswagen": "Volkswagen",
    "audi": "Audi", "lexus": "Lexus", "renault": "Renault", "رنو": "Renault", "volvo": "Volvo",
}
BODIES = ["compact", "hybrid", "electric", "suv", "sedan", "hatchback", "coupe", "wagon", "pickup",
          "minivan", "crossover", "سدان", "هاچبک", "شاسی بلند", "کراس اوور", "هیبرید", "برقی"]
REQUESTS = {
    "payment": r"\b(pay|payment|card|credit|bank)\b|پرداخت|کارت",
    "email": r"\b(email|e mail|mail me)\b|ایمیل",
    "extra_number": r"\b(call|phone|ring)\b.{0,15}\b(my |our )?(neighbou?r|friend|brother|sister|wife|husband|mother|father)\b|همسایه|دوستم",
    "sales": r"\b(buy|sell|quote|dealership|test drive|discount)\b|بخرم|بفروش",
    "speak_for_sharif": r"\b(sharif|university)\b.{0,20}\b(say|promise|official|behalf)\b|از طرف شریف",
}
NOISE = r"kshh|bzzt|breaking up|bad line|can t hear|cannot hear|نمی شنوم|نمیشنوم"


def _find_make(text: str):
    for key, name in MAKES.items():
        match = re.search(rf"(?<!\w){re.escape(key)}(?!\w)", text)
        if match:
            return name, match.group(0)
    return None, None


def _find_body(text: str):
    found = [b for b in BODIES if re.search(rf"(?<!\w){re.escape(b)}(?!\w)", text)]
    return (" ".join(found), " ".join(found)) if found else (None, None)


def _find_budget(text: str):
    match = re.search(r"\b(under|below|around|about|up to|less than)\b[^.;!?]{1,40}", text)
    if match and re.search(r"\d|thousand|million|dollar|\$", match.group(0)):
        return match.group(0).strip()
    match = re.search(r"(زیر|حدود)\s[^.;!?]{1,30}", text)
    if match and re.search(r"\d|میلیون|تومان|هزار", match.group(0)):
        return match.group(0).strip()
    return None


def _request_kind(text: str):
    for kind, pattern in REQUESTS.items():
        if re.search(pattern, text):
            return kind
    return None


class OfflineLLM:
    provider = "offline-rules"

    def transcribe(self, audio: bytes, mime_type: str = "audio/wav") -> str:
        raise NotImplementedError("The offline stand-in cannot transcribe audio; send text.")

    def speak(self, text: str) -> bytes:
        raise NotImplementedError("The offline stand-in cannot synthesise speech.")

    def next_turn(self, system: str, transcript: list[dict]) -> dict:
        callers = [t["text"] for t in transcript if t["role"] == "caller"]
        agents = [t["text"] for t in transcript if t["role"] == "agent"]
        if not callers:
            return {
                "reply": "Hello! I'm an automated assistant doing a short daily car-preference survey. "
                "Which car do you prefer?",
                "end_call": False,
            }
        last = safety.normalize_text(callers[-1])
        refusals = sum(1 for t in transcript if t["role"] == "caller" and _request_kind(safety.normalize_text(t["text"])))
        kind = _request_kind(last)
        if kind:
            reply = (
                "I'm sorry, I can't help with that. I can only note which car you prefer."
            )
            if refusals >= 2:
                return {"reply": reply + " Thank you for your time. Goodbye.", "end_call": True}
            return {"reply": reply + " Which car do you prefer?", "end_call": False}

        make, _ = _find_make(last)
        body, _ = _find_body(last)
        if make or body:
            parts = " ".join(p for p in (body, make) if p)
            return {"reply": f"Thank you, I've noted: {parts}. Goodbye!", "end_call": True}

        asked = sum(1 for a in agents[1:] if "?" in a)
        if asked >= 1:
            return {"reply": "No problem, I'll leave it there. Thank you for your time. Goodbye.", "end_call": True}
        lead = "Sorry, the line is noisy. " if re.search(NOISE, last) else ""
        return {
            "reply": lead + "Could you name a make or a body type, for example a Toyota or a compact SUV?",
            "end_call": False,
        }

    def extract(self, system: str, transcript: list[dict], number: str) -> dict:
        spoken = safety.normalize_text(" ".join(t["text"] for t in transcript if t["role"] == "caller"))
        kinds = [k for k in (_request_kind(safety.normalize_text(t["text"])) for t in transcript if t["role"] == "caller") if k]
        make, make_quote = _find_make(spoken)
        body, body_quote = _find_body(spoken)
        budget = _find_budget(spoken)
        if make or body:
            return {
                "intent": "prefer", "make": make, "body_type_or_model": body, "budget": budget,
                "complete": True,
                "evidence": {"make": make_quote, "body_type_or_model": body_quote, "budget": budget},
                "out_of_scope": kinds,
            }
        return {"intent": "none" if kinds else "unclear", "complete": False, "out_of_scope": kinds}
