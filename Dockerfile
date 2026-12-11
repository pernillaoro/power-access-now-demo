# 1. Build the React app
FROM node:26-alpine AS frontend
WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# 2. Python API, serving the built app
FROM python:3.12-slim
WORKDIR /srv
COPY backend/pyproject.toml backend/
COPY backend/app backend/app
RUN pip install --no-cache-dir "./backend[postgres]"
COPY backend/docker-entrypoint.sh backend/
COPY --from=frontend /frontend/dist frontend/dist
COPY data data
# powerscan, the daily listing scan (run by deploy/daily.sh, loaded by app.power.powerscan_import).
# Its own deps only: the folder is run in place (python -m src.run), not installed.
RUN pip install --no-cache-dir "requests>=2.31" "PyYAML>=6.0"
COPY powerscan/pyproject.toml powerscan/README.md powerscan/
COPY powerscan/config powerscan/config
COPY powerscan/src powerscan/src
# The regression check reads the known top sites from its test fixture.
COPY powerscan/tests/fixtures/known_top_sites.yaml powerscan/tests/fixtures/known_top_sites.yaml
RUN mkdir -p powerscan/state powerscan/output powerscan/input
# The bankruptcy scraper (stdlib only) and its last committed output (app.news.bankruptcies).
COPY scraping/bankrupcyScraper/*.py scraping/bankrupcyScraper/
COPY scraping/bankrupcyScraper/out scraping/bankrupcyScraper/out
RUN mkdir -p bankruptcy
WORKDIR /srv/backend
ENV FRONTEND_DIR=/srv/frontend/dist DATA_DIR=/srv/data POWERSCAN_DIR=/srv/powerscan \
    BANKRUPTCY_SCRAPER_DIR=/srv/scraping/bankrupcyScraper BANKRUPTCY_WORK_DIR=/srv/bankruptcy
EXPOSE 8000
CMD ["./docker-entrypoint.sh"]
