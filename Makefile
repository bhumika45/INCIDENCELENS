.PHONY: install test demo serve logs analyze eval eval-llm docker

install:
	pip install -r requirements.txt

test:
	python -m pytest -q

demo:
	python -m incidentlens demo

serve:
	python -m incidentlens serve

logs:
	python -m incidentlens generate --out sample_logs

analyze: logs
	python -m incidentlens analyze sample_logs --json report.json

eval:
	python scripts/evaluate.py --seeds 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20 --out eval/offline_results.md

eval-llm:
	python scripts/evaluate.py --analyzer llm --seeds 1 2 3 --out eval/llm_results.md

docker:
	docker compose up --build
