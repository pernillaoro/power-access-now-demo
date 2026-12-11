PY ?= python3
VENV = .venv
BIN = $(VENV)/bin

.PHONY: install seed run dev frontend test clean scrape power news listings

install:            ## Python + Node dependencies
	$(PY) -m venv $(VENV)
	$(BIN)/pip install -e "backend[dev]" requests
	cd frontend && npm install

seed:               ## (Re)create the SQLite database with sample data
	cd backend && ../$(BIN)/python -m app.seed --reset

run:                ## API on :8000 (also serves frontend/dist if built)
	cd backend && ../$(BIN)/uvicorn app.main:app --reload

dev:                ## React dev server on :5173 with hot reload (run `make run` too)
	cd frontend && npm run dev

frontend:           ## Production build into frontend/dist
	cd frontend && npm run build

scrape:             ## Fetch Lokalguiden listings for REGION (default Stockholm) into the page cache
	cd scraping && ../$(BIN)/python scrape_all.py --sites lokalguiden --region $(or $(REGION),Stockholm) --out prospects.json

power:              ## Classify cached listings by available power -> scraping/power_out/*.csv
	cd scraping && ../$(BIN)/python power_rank.py --out power_out

news:               ## News agent: closures, bankruptcies -> database + output/news_signals_*.csv. Needs ANTHROPIC_API_KEY
	cd backend && ../$(BIN)/python -m app.news.run $(if $(PLACE),--place $(PLACE),)

listings:           ## Listing scan (powerscan, slow: hours) then load it into the database. Needs POWERSCAN_CONTACT
	cd powerscan && ../$(BIN)/python -m src.run $(if $(SOURCES),--sources $(SOURCES),)
	cd backend && ../$(BIN)/python -m app.power.powerscan_import

test:
	cd backend && ../$(BIN)/pytest -q
	cd powerscan && ../$(BIN)/python -m pytest -q -p no:cacheprovider
	cd frontend && npm test && npm run lint

clean:
	rm -rf $(VENV) backend/energyads.db frontend/node_modules frontend/dist
