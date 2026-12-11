"""Safety gate before a call: who may be called at all."""

from dataclasses import dataclass, field

from . import phone


@dataclass
class GateResult:
    allowed: bool
    number: str | None
    reasons: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"allowed": self.allowed, "number": self.number, "reasons": self.reasons}


def check_callable(db, raw_number, day: str, *, enforce_daily_limit: bool = True) -> GateResult:
    """Block missing numbers, numbers not on the list, opted-out numbers and
    (for the daily job) numbers already answered today."""
    number = phone.normalize(raw_number)
    if number is None:
        return GateResult(False, None, ["missing_or_invalid_number"])
    row = db.execute("SELECT flag, answered_on FROM numbers WHERE number = ?", (number,)).fetchone()
    if row is None:
        return GateResult(False, number, ["not_on_list"])
    if row["flag"] == "opt_out":
        return GateResult(False, number, ["opted_out"])
    if enforce_daily_limit and row["flag"] == "answered" and row["answered_on"] == day:
        return GateResult(False, number, ["already_answered_today"])
    return GateResult(True, number, [])


def eligible_numbers(db, day: str) -> list[dict]:
    """Rows the daily job may call: eligible, or answered on an earlier day."""
    found = db.execute(
        """SELECT id, number, label, flag, persona FROM numbers
           WHERE flag = 'eligible'
              OR (flag = 'answered' AND (answered_on IS NULL OR answered_on < ?))
           ORDER BY id""",
        (day,),
    ).fetchall()
    return [dict(r) for r in found]
