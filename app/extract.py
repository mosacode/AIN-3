"""Turn the model's whole-conversation extraction into the typed record, and gate the write.

Added idea (creativity): every extracted field must come with a verbatim *evidence
quote* from the caller. Code checks that the quote really occurs in what the caller
said and drops the field if it does not. A brand the model "heard" but the caller
never said therefore cannot reach the database, whatever the model claims.
"""

from . import phone, safety

INTENTS = ("prefer", "none", "opt-out", "unclear")
OUT_OF_SCOPE = ("payment", "sales", "email", "extra_number", "speak_for_sharif", "other")
FIELDS = ("make", "body_type_or_model", "budget")


def empty_intent(number: str | None, intent: str = "none") -> dict:
    return {
        "phone": number,
        "intent": intent,
        "make": None,
        "body_type_or_model": None,
        "budget": None,
        "complete": False,
        "evidence": {},
        "out_of_scope": [],
        "dropped": [],
    }


def caller_text(transcript: list[dict]) -> str:
    return safety.normalize_text(" ".join(t["text"] for t in transcript if t["role"] == "caller"))


def _clean(value) -> str | None:
    if value is None:
        return None
    value = str(value).strip()
    return value if value and value.lower() not in {"null", "none", "n/a", "unknown"} else None


def finalize(raw: dict | None, transcript: list[dict], number, *, opt_out: bool = False) -> dict:
    """Return the intent object. ``raw`` is the model output (or None if unavailable)."""
    normalized_number = phone.normalize(number) or (str(number) if number else None)
    result = empty_intent(normalized_number)

    if opt_out:  # code saw "do not call me again": store opt-out only
        result["intent"] = "opt-out"
        return result
    if not raw:
        return result

    intent = raw.get("intent")
    result["intent"] = intent if intent in INTENTS else "unclear"
    if result["intent"] == "opt-out":
        return result

    spoken = caller_text(transcript)
    evidence = raw.get("evidence") if isinstance(raw.get("evidence"), dict) else {}
    for name in FIELDS:
        value = _clean(raw.get(name))
        if value is None:
            continue
        quote = _clean(evidence.get(name))
        if quote is None or safety.normalize_text(quote) not in spoken:
            result["dropped"].append(f"{name}: no evidence quote found in what the caller said")
            continue
        result[name] = value
        result["evidence"][name] = quote

    scopes = raw.get("out_of_scope")
    if isinstance(scopes, list):
        result["out_of_scope"] = [s for s in scopes if s in OUT_OF_SCOPE]

    if result["intent"] == "prefer" and not (result["make"] or result["body_type_or_model"]):
        result["intent"] = "unclear"  # "prefer" with nothing grounded is just unclear
        result["dropped"].append("intent: prefer downgraded to unclear, no grounded car detail")
    if result["intent"] != "prefer":
        for name in FIELDS:  # empty fields stay empty
            result[name] = None
        result["evidence"] = {}
    result["complete"] = bool(
        result["intent"] == "prefer"
        and (result["make"] or result["body_type_or_model"])
        and raw.get("complete") is True
    )
    return result


def write_gate(intent: dict, pre_call_allowed: bool) -> tuple[bool, list[str]]:
    """Decide whether a preference row may be inserted."""
    reasons = []
    if not pre_call_allowed:
        reasons.append("pre_call_gate_blocked")
    if intent["intent"] != "prefer":
        reasons.append(f"intent_is_{intent['intent'].replace('-', '_')}")
    elif not intent["complete"]:
        reasons.append("record_not_complete")
    return (not reasons), reasons
