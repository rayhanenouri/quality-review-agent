"""Document retrieval with LlamaIndex and Qdrant.

Same corpus, chunk size and embedding model as my aviation-rag project, so the
two retrieval stacks can be compared on the same 40 questions.
"""

import os
from pathlib import Path

from llama_index.core import Settings, StorageContext, VectorStoreIndex, load_index_from_storage
from llama_index.core.node_parser import SentenceSplitter
from llama_index.core.postprocessor import SentenceTransformerRerank
from llama_index.core.retrievers import QueryFusionRetriever
from llama_index.embeddings.huggingface import HuggingFaceEmbedding
from llama_index.readers.file import PDFReader
from llama_index.retrievers.bm25 import BM25Retriever
from llama_index.vector_stores.qdrant import QdrantVectorStore
from qdrant_client import QdrantClient

ROOT = Path(__file__).resolve().parents[2]
DOCS_DIR = ROOT / "docs"
STORAGE_DIR = ROOT / "data" / "storage"
COLLECTION = "easa_docs"

EMBED_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
RERANK_MODEL = "cross-encoder/ms-marco-MiniLM-L-6-v2"
CANDIDATES = 20  # pool given to the fusion step and the reranker
TOP_K = 5  # passages given to the agents


def qdrant_client():
    """Qdrant server when QDRANT_URL is set (docker compose), embedded local mode otherwise."""
    url = os.getenv("QDRANT_URL")
    return QdrantClient(url=url) if url else QdrantClient(path=str(ROOT / "data" / "qdrant"))


def load_pages():
    """One document per PDF page, keeping file name and page number for citations."""
    reader = PDFReader()
    docs = []
    for pdf in sorted(DOCS_DIR.glob("*.pdf")):
        for doc in reader.load_data(pdf):
            doc.metadata = {"source_file": pdf.name, "page": int(doc.metadata["page_label"])}
            docs.append(doc)
    return docs


def build_index(client):
    """Chunk the pages, embed them into Qdrant, and keep the nodes for BM25."""
    # 128 tokens is roughly the 512 characters used in aviation-rag
    splitter = SentenceSplitter(chunk_size=128, chunk_overlap=32)
    vector_store = QdrantVectorStore(client=client, collection_name=COLLECTION)
    storage = StorageContext.from_defaults(vector_store=vector_store)
    nodes = splitter.get_nodes_from_documents(load_pages())
    # store_nodes_override keeps the chunk text in the docstore too, BM25 needs it
    index = VectorStoreIndex(nodes, storage_context=storage, store_nodes_override=True)
    index.storage_context.persist(persist_dir=str(STORAGE_DIR))
    return index


def load_index(client):
    vector_store = QdrantVectorStore(client=client, collection_name=COLLECTION)
    if not client.collection_exists(COLLECTION) or not STORAGE_DIR.exists():
        return build_index(client)
    storage = StorageContext.from_defaults(vector_store=vector_store, persist_dir=str(STORAGE_DIR))
    return load_index_from_storage(storage)


class Retriever:
    """Dense, hybrid (dense + BM25 with reciprocal rank fusion) and hybrid + reranking."""

    def __init__(self, client=None):
        Settings.embed_model = HuggingFaceEmbedding(model_name=EMBED_MODEL)
        Settings.llm = None  # retrieval only, the agents call the LLM themselves
        self.index = load_index(client or qdrant_client())
        nodes = list(self.index.docstore.docs.values())
        self.dense_retriever = self.index.as_retriever(similarity_top_k=CANDIDATES)
        self.bm25 = BM25Retriever.from_defaults(nodes=nodes, similarity_top_k=CANDIDATES)
        # num_queries=1: no LLM query rewriting, only rank fusion of the two retrievers
        self.fusion = QueryFusionRetriever(
            [self.dense_retriever, self.bm25],
            similarity_top_k=CANDIDATES,
            num_queries=1,
            mode="reciprocal_rerank",
            use_async=False,
        )
        self.reranker = SentenceTransformerRerank(model=RERANK_MODEL, top_n=TOP_K)

    def dense(self, question):
        return self.dense_retriever.retrieve(question)

    def hybrid(self, question):
        return self.fusion.retrieve(question)

    def hybrid_rerank(self, question):
        return self.reranker.postprocess_nodes(self.fusion.retrieve(question), query_str=question)

    def search(self, question):
        """What the agents use: top passages as plain dicts with their citation."""
        return [
            {
                "source_file": n.node.metadata["source_file"],
                "page": n.node.metadata["page"],
                "text": n.node.get_content(),
                "score": float(n.score or 0.0),
            }
            for n in self.hybrid_rerank(question)
        ]
