#!/bin/sh
# One machine, two processes: the ASGI web server and the alert simulator
# that feeds it. Everything else (Celery tasks, the channel layer) runs
# in-process, so the demo needs no Redis and no separate worker.
set -e

python manage.py migrate --noinput
python manage.py seed_demo

if [ "${SIMULATE_ALERTS:-1}" = "1" ]; then
  # Give daphne a moment to bind before the first alert goes out.
  (sleep 10 && exec python manage.py simulate_alerts --url "http://127.0.0.1:${PORT}/ingest/") &
fi

exec daphne -b 0.0.0.0 -p "${PORT}" config.asgi:application
