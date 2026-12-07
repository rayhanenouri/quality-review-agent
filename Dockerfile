FROM python:3.12-slim

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# download both models at build time so the container starts offline; the cache lives in /app
# so the non-root user below can read it
ENV HF_HOME=/app/.hf \
    LLAMA_INDEX_CACHE_DIR=/app/.llama_index
# load them through the same LlamaIndex classes the app uses, so every file they need is cached
RUN python -c "from llama_index.embeddings.huggingface import HuggingFaceEmbedding; \
from llama_index.core.postprocessor import SentenceTransformerRerank; \
HuggingFaceEmbedding(model_name='sentence-transformers/all-MiniLM-L6-v2'); \
SentenceTransformerRerank(model='cross-encoder/ms-marco-MiniLM-L-6-v2', top_n=5)"
ENV HF_HUB_OFFLINE=1

COPY docs docs
COPY data/eval_dataset.json data/eval_dataset.json
COPY src src
COPY frontend frontend

RUN useradd -m -u 1000 app && chown -R app /app
USER app
EXPOSE 8010
CMD ["uvicorn", "src.qra.api:app", "--host", "0.0.0.0", "--port", "8010"]
