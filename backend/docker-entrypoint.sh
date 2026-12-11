#!/bin/sh
set -e
# Load sample data the first time only, then start the API.
python -m app.seed --if-empty
exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips='*'
