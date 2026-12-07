PY := .venv/bin/python

install:
	uv venv -p 3.12 .venv && uv pip install --python $(PY) --link-mode=copy -r requirements.txt

eval:
	$(PY) eval_retrieval.py

api:
	$(PY) -m uvicorn src.qra.api:app --port 8010

app:
	API_URL=http://localhost:8010 $(PY) -m streamlit run app/review_app.py --server.port 8502

test:
	PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 $(PY) -m pytest -q

up:
	docker compose up -d --build

down:
	docker compose down

eval-verifier:
	$(PY) eval_verifier.py
