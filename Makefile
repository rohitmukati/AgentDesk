.PHONY: install run test eval-smoke eval compare readme-results docker

PY ?= python

install:            ## install runtime + test dependencies
	$(PY) -m pip install -r requirements-dev.txt

run:                ## start the API and web UI on http://127.0.0.1:8000/ui
	$(PY) -m uvicorn app.main:app --reload

test:               ## full offline test suite (no API keys, no network)
	$(PY) -m pytest -q

eval-smoke:         ## 5 examples, deterministic checks, nothing uploaded to LangSmith (still calls Gemini + Tavily, so needs those keys)
	$(PY) -m evals.run_eval --offline --limit 5 --variant smoke

eval:               ## full experiment in LangSmith with the LLM judge, gated by evals/thresholds.json
	$(PY) -m evals.run_eval --judge --variant baseline --thresholds evals/thresholds.json

compare:            ## usage: make compare A=evals/results/<before>.json B=evals/results/<after>.json
	$(PY) -m evals.compare $(A) $(B)

readme-results:     ## paste evals/results/latest.md into the README results section
	$(PY) scripts/update_readme_results.py

docker:
	docker build -t agentdesk .
