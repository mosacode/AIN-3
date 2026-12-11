"""Run the daily job once, now (also usable from a Hamravesh cron job).

    python scripts/run_daily_job.py            # no-op if today's job already ran
    python scripts/run_daily_job.py --force    # re-run today; answered numbers are still skipped
"""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import database, scheduler  # noqa: E402
from app.gemini import get_llm  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    database.init_db(seed=True)
    print(json.dumps(scheduler.run_daily_job(get_llm(), force=args.force), indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
