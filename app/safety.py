"""Deterministic safety net around the model: opt-out detection and reply guarding.

The prompt tells Gemini to refuse out of scope requests; this module makes sure the
two things that must never fail (honouring "do not call me again", never reading a
number / email / link aloud) do not depend on the model behaving.
"""

import re

_ARABIC_TO_PERSIAN = str.maketrans({"ي": "ی", "ك": "ک", "‌": " ", "‏": ""})
_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")

BILINGUAL_SORRY = "Sorry, I didn't catch that. ببخشید، متوجه نشدم. What car do you prefer? چه ماشینی را ترجیح می‌دهید؟"
BILINGUAL_NO_RESPONSE = "I can't hear you, so I'll end the call. Goodbye. صدایی نمی‌شنوم، خداحافظ."
OPT_OUT_REPLY = "Understood. I won't call you again. Goodbye. متوجه شدم، دیگر تماس نمی‌گیرم. خداحافظ."
MODEL_FAILURE_REPLY = "Sorry, I have a technical problem and must end the call. Goodbye. ببخشید، مشکل فنی دارم. خداحافظ."
GUARD_REPLY = "I can't share numbers, emails or links, I can only note your car preference. What car do you prefer?"
TOO_LONG_REPLY = "Thank you for your time. I have what I need. Goodbye. ممنون، خداحافظ."


def normalize_text(text: str) -> str:
    """Lowercase, unify Persian/Arabic letters and digits, drop punctuation."""
    text = (text or "").translate(_ARABIC_TO_PERSIAN).translate(_DIGITS).lower()
    text = re.sub(r"[^\w\s$]", " ", text, flags=re.UNICODE)
    return re.sub(r"\s+", " ", text).strip()


_OPT_OUT_PATTERNS = [
    r"\b(do not|dont|don t|never|stop)\b.{0,12}\bcall(ing)?\b.{0,12}\b(me|again|anymore|more)\b",
    r"\bstop calling\b",
    r"\bremove (me|my number)\b",
    r"\b(unsubscribe|opt ?out)\b",
    r"\btake me off\b",
    r"دیگه (بهم )?زنگ نزن",
    r"دیگر (بهم )?زنگ نزن",
    r"(بهم |به من )?زنگ نزن(ید)?",
    r"تماس نگیر(ید)?",
    r"شماره( ?ام| م)? ?(را|رو) حذف",
    r"مزاحم نشو",
]


def is_opt_out(text: str) -> bool:
    normalized = normalize_text(text)
    return any(re.search(pattern, normalized) for pattern in _OPT_OUT_PATTERNS)


_LEAK = re.compile(r"(\+?\d[\d\s\-]{7,}\d)|(\S+@\S+\.\S+)|(https?://)|(www\.)", re.IGNORECASE)


def guard_reply(reply: str) -> tuple[str, list[str]]:
    """Replace an agent reply that would read out a number, email or link."""
    cleaned = (reply or "").strip()
    notes: list[str] = []
    if not cleaned:
        return GUARD_REPLY, ["empty_reply"]
    if _LEAK.search(cleaned.translate(_DIGITS)):
        notes.append("reply_contained_number_email_or_link")
        return GUARD_REPLY, notes
    return cleaned, notes
