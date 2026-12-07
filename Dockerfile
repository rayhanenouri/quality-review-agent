FROM python:3.12-slim

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# download both models at build time so the container starts offline
RUN python -c "from sentence_transformers import SentenceTransformer, CrossEncoder; \
SentenceTransformer('sentence-transformers/all-MiniLM-L6-v2'); \
CrossEncoder('cross-encoder/ms-marco-MiniLM-L-6-v2')"

COPY docs docs
COPY data/eval_dataset.json data/eval_dataset.json
COPY src src
COPY app app

RUN useradd -m -u 1000 app && chown -R app /app
USER app
EXPOSE 8010 8502
CMD ["uvicorn", "src.qra.api:app", "--host", "0.0.0.0", "--port", "8010"]
