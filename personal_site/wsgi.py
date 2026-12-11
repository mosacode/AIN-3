import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "personal_site.settings")
application = get_wsgi_application()

from app import config, database, scheduler  # noqa: E402
from app.gemini import get_llm  # noqa: E402

database.init_db(seed=config.SEED_DEMO_NUMBERS)
scheduler.start_background(get_llm)
