"""Phone-number normalisation: the list, the gate and the database must agree on one form."""

import re

_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def normalize(raw) -> str | None:
    """Return +<digits> or None when the value is missing or not a phone number."""
    if raw is None:
        return None
    value = str(raw).translate(_DIGITS)
    value = re.sub(r"[\s\-().]", "", value)
    if value.startswith("00"):
        value = "+" + value[2:]
    if re.fullmatch(r"09\d{9}", value):  # Iranian mobile written locally
        value = "+98" + value[1:]
    elif re.fullmatch(r"989\d{9}", value):
        value = "+" + value
    return value if re.fullmatch(r"\+\d{8,15}", value) else None
