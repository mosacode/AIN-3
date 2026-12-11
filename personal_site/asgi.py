import os

from django.core.asgi import get_asgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "personal_site.settings")
application = get_asgi_application()

# Start the daily-call scheduler inside the server process (run ONE uvicorn worker).
from app import config, database, scheduler  # noqa: E402
from app.gemini import get_llm  # noqa: E402

database.init_db(seed=config.SEED_DEMO_NUMBERS)
scheduler.start_background(get_llm)
