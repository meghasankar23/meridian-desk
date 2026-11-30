from pathlib import Path
import time
from typing import Any
from botocore.exceptions import (
    ClientError,
    ConnectTimeoutError,
    EndpointConnectionError,
    ReadTimeoutError,
)
import chromadb
from desk.client import RETRYABLE_ERROR_CODES, _get_client_and_model

CHROMA_DIR = Path(".chroma_db")
COLLECTION_NAME = "meridian_policies"

# ~4 chars per token -> 500 tokens = 2000 chars, 50 tokens overlap = 200 chars
CHUNK_SIZE_CHARS = 2000
CHUNK_OVERLAP_CHARS = 200

RAG_SYSTEM_PROMPT = [
    {
        "text": (
            "You are Desk, the grounded policy assistant for Meridian Supply Co. "
            "Answer the user's question using ONLY the provided policy context chunks below.\n\n"
            "STRICT RULES:\n"
            "1. Every factual claim in your answer MUST include an inline citation matching the exact chunk ID, "
            "for example [returns.md#1] or [shipping.md#0].\n"
            "2. Do NOT use outside knowledge, general assumptions, or unstated facts.\n"
            "3. If the provided context does not contain enough information to answer the question, "
            "reply with ONLY the exact phrase:\n"
            "not in the documents\n"
            "4. If two policy documents conflict on a rule, state both rules clearly with their respective citations."
        )
    }
]


def _get_collection() -> chromadb.Collection:
    client = chromadb.PersistentClient(path=str(CHROMA_DIR))
    return client.get_or_create_collection(
        name=COLLECTION_NAME,
        metadata={"hnsw:space": "cosine"},
    )


def chunk_text(
    text: str,
    chunk_size: int = CHUNK_SIZE_CHARS,
    overlap: int = CHUNK_OVERLAP_CHARS,
) -> list[str]:
    """Split text into overlapping character chunks (~500 tokens, ~50 token overlap)."""
    cleaned = text.strip()
    if not cleaned:
        return []
    if len(cleaned) <= chunk_size:
        return [cleaned]

    chunks: list[str] = []
    start = 0
    step = max(1, chunk_size - overlap)
    while start < len(cleaned):
        end = start + chunk_size
        chunks.append(cleaned[start:end].strip())
        if end >= len(cleaned):
            break
        start += step
    return chunks


def ingest_policies(policies_dir: Path = Path("policies")) -> dict[str, int]:
    """Load markdown files from policies_dir, chunk, embed locally, and upsert idempotently."""
    if not policies_dir.exists():
        raise FileNotFoundError(f"Policies directory not found: {policies_dir}")

    md_files = sorted(policies_dir.glob("*.md"))
    if not md_files:
        raise FileNotFoundError(f"No .md files found in {policies_dir}")

    collection = _get_collection()

    all_ids: list[str] = []
    all_docs: list[str] = []
    all_metas: list[dict[str, Any]] = []

    for md_file in md_files:
        content = md_file.read_text(encoding="utf-8")
        chunks = chunk_text(content)
        for idx, chunk in enumerate(chunks):
            chunk_id = f"{md_file.name}#{idx}"
            all_ids.append(chunk_id)
            all_docs.append(chunk)
            all_metas.append(
                {
                    "source": md_file.name,
                    "chunk_index": idx,
                    "approx_tokens": len(chunk) // 4,
                }
            )

    existing = collection.get()
    existing_ids = set(existing.get("ids", []))
    stale_ids = list(existing_ids - set(all_ids))
    if stale_ids:
        collection.delete(ids=stale_ids)

    collection.upsert(
        ids=all_ids,
        documents=all_docs,
        metadatas=all_metas,
    )

    return {
        "files_processed": len(md_files),
        "chunks_upserted": len(all_ids),
        "total_in_db": collection.count(),
    }


def retrieve_chunks(question: str, top_k: int = 4) -> list[dict[str, Any]]:
    """Retrieve top_k chunks from ChromaDB with cosine similarity scores."""
    collection = _get_collection()
    if collection.count() == 0:
        raise RuntimeError("Vector database is empty. Run 'desk ingest' first.")

    results = collection.query(
        query_texts=[question],
        n_results=min(top_k, collection.count()),
        include=["documents", "metadatas", "distances"],
    )

    ids = results["ids"][0]
    docs = results["documents"][0]
    metas = results["metadatas"][0]
    distances = results["distances"][0]

    hits = []
    for cid, doc, meta, dist in zip(ids, docs, metas, distances):
        similarity = 1.0 - float(dist)
        hits.append(
            {
                "id": cid,
                "text": doc,
                "metadata": meta,
                "distance": float(dist),
                "similarity": similarity,
            }
        )
    return hits


def ask_with_rag(
    question: str,
    model_id: str | None = None,
    temperature: float | None = None,
    top_k: int = 4,
) -> dict[str, Any]:
    """Retrieve top_k chunks and generate a strictly cited answer via Bedrock."""
    hits = retrieve_chunks(question=question, top_k=top_k)

    context_blocks = [f"[{h['id']}]\n{h['text']}" for h in hits]
    context_str = "\n\n---\n\n".join(context_blocks)

    prompt = (
        f"CONTEXT CHUNKS:\n{context_str}\n\n"
        f"---\n\n"
        f"QUESTION: {question}"
    )

    client, resolved_model_id = _get_client_and_model(model_id)
    messages = [{"role": "user", "content": [{"text": prompt}]}]
    inference_config: dict[str, Any] = {"maxTokens": 1024}
    if temperature is not None:
        inference_config["temperature"] = temperature

    start = time.perf_counter()
    response = None

    for attempt in range(3):
        try:
            response = client.converse(
                modelId=resolved_model_id,
                system=RAG_SYSTEM_PROMPT,
                messages=messages,
                inferenceConfig=inference_config,
            )
            break
        except (EndpointConnectionError, ConnectTimeoutError, ReadTimeoutError) as e:
            if attempt < 2:
                time.sleep(2**attempt)
                continue
            raise RuntimeError(f"Bedrock connection failed after 3 attempts: {e}") from e
        except ClientError as e:
            error_code = e.response.get("Error", {}).get("Code", "")
            if error_code in RETRYABLE_ERROR_CODES and attempt < 2:
                time.sleep(2**attempt)
                continue
            raise RuntimeError(
                f"Bedrock API error ({error_code}) after {attempt + 1} attempt(s): {e}"
            ) from e

    latency = time.perf_counter() - start
    content_blocks = response["output"]["message"]["content"]
    answer = "".join(block.get("text", "") for block in content_blocks)

    usage = response["usage"]
    input_tokens = usage["inputTokens"]
    output_tokens = usage["outputTokens"]
    cost = (input_tokens * 2.00 / 1_000_000) + (output_tokens * 10.00 / 1_000_000)

    return {
        "answer": answer,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "latency": latency,
        "cost": cost,
        "chunks": hits,
    }
