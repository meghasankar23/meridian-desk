from collections import Counter
import json
import math
from pathlib import Path
import re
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

CHUNK_SIZE_CHARS = 2000
CHUNK_OVERLAP_CHARS = 200

RAG_SYSTEM_PROMPT = [
    {
        "text": (
            "You are Desk, the grounded policy assistant for Meridian Supply Co. "
            "Answer the user's question using ONLY the provided policy context chunks below.\n\n"
            "STRICT RULES:\n"
            "1. Every factual claim in your answer MUST include an inline citation matching the exact chunk ID, "
            "for example [returns.md#sec-3] or [shipping.md#sec-2].\n"
            "2. Do NOT use outside knowledge, general assumptions, or unstated facts.\n"
            "3. If the provided context does not contain enough information to answer the question, "
            "reply with ONLY the exact phrase:\n"
            "not in the documents\n"
            "4. If two policy documents conflict on a rule, state the rule from the newer policy "
            "(latest Effective Date) as the governing rule and explicitly note which older policy it supersedes."
        )
    }
]

RERANK_SYSTEM_PROMPT = [
    {
        "text": (
            "You are a precision search relevance reranker. Given a user QUESTION and a list of candidate "
            "document chunks, score each chunk from 0 to 10 based on how directly and completely it answers "
            "the question (10 = exact answer, 0 = completely irrelevant).\n"
            "Return ONLY a JSON object mapping chunk_id to numeric score, e.g.:\n"
            '{"shipping.md#sec-2": 9.5, "returns.md#sec-1": 2.0}'
        )
    }
]

REWRITE_SYSTEM_PROMPT = [
    {
        "text": (
            "You rewrite vague conversational follow-up questions into clear, self-contained search queries "
            "for a company policy and SKU catalog search engine. Use the recent chat history to resolve "
            "pronouns, SKU codes, or omitted subjects. Output ONLY the standalone search query—no explanation."
        )
    }
]


def _get_collection() -> chromadb.Collection:
    client = chromadb.PersistentClient(path=str(CHROMA_DIR))
    return client.get_or_create_collection(
        name=COLLECTION_NAME,
        metadata={"hnsw:space": "cosine"},
    )


def _split_blocks_preserving_tables(body: str) -> list[str]:
    """Split section body into atomic blocks (paragraphs or complete Markdown tables)."""
    lines = body.strip().splitlines()
    blocks: list[str] = []
    current: list[str] = []
    in_table = False

    for line in lines:
        is_table_line = line.strip().startswith("|")
        if is_table_line:
            if not in_table and current:
                blocks.append("\n".join(current).strip())
                current = []
            in_table = True
            current.append(line)
        else:
            if in_table:
                blocks.append("\n".join(current).strip())
                current = []
                in_table = False
            if not line.strip():
                if current:
                    blocks.append("\n".join(current).strip())
                    current = []
            else:
                current.append(line)

    if current:
        blocks.append("\n".join(current).strip())

    return [b for b in blocks if b]


def chunk_markdown_structured(
    text: str,
    source_name: str,
    max_chars: int = CHUNK_SIZE_CHARS,
) -> list[dict[str, Any]]:
    """
    Structure-aware chunker:
    - Extracts H1 document title and Effective Date
    - Splits cleanly on H2 (##) section headings
    - Keeps Markdown tables intact (never splits mid-table)
    - Prepends [Document | Section | Effective Date] context header to every chunk
    """
    lines = text.strip().splitlines()
    doc_title = source_name
    effective_date = "1970-01-01"

    sections: list[tuple[str, list[str]]] = []
    current_section = "Overview"
    current_lines: list[str] = []

    for line in lines:
        stripped = line.strip()
        if stripped.startswith("# ") and not stripped.startswith("## "):
            doc_title = stripped[2:].strip()
            continue
        date_match = re.match(r"^Effective Date:\s*(\d{4}-\d{2}-\d{2})$", stripped, re.IGNORECASE)
        if date_match:
            effective_date = date_match.group(1)
            continue
        if stripped.startswith("## "):
            if current_lines and any(l.strip() for l in current_lines):
                sections.append((current_section, current_lines))
            current_section = stripped[3:].strip()
            current_lines = []
        else:
            current_lines.append(line)

    if current_lines and any(l.strip() for l in current_lines):
        sections.append((current_section, current_lines))

    structured_chunks: list[dict[str, Any]] = []

    for sec_idx, (sec_title, sec_lines) in enumerate(sections, start=1):
        context_header = (
            f"[Document: {doc_title} | Section: {sec_title} | Effective Date: {effective_date}]"
        )
        blocks = _split_blocks_preserving_tables("\n".join(sec_lines))

        sub_chunks: list[str] = []
        buf: list[str] = []
        buf_len = len(context_header) + 2

        for block in blocks:
            added_len = len(block) + 2
            if buf and (buf_len + added_len > max_chars):
                sub_chunks.append(f"{context_header}\n## {sec_title}\n" + "\n\n".join(buf))
                buf = [block]
                buf_len = len(context_header) + len(sec_title) + added_len + 6
            else:
                buf.append(block)
                buf_len += added_len

        if buf:
            sub_chunks.append(f"{context_header}\n## {sec_title}\n" + "\n\n".join(buf))

        for sub_idx, chunk_str in enumerate(sub_chunks):
            suffix = f"sec-{sec_idx}" if len(sub_chunks) == 1 else f"sec-{sec_idx}.{sub_idx}"
            chunk_id = f"{source_name}#{suffix}"
            structured_chunks.append(
                {
                    "id": chunk_id,
                    "text": chunk_str,
                    "metadata": {
                        "source": source_name,
                        "doc_title": doc_title,
                        "section": sec_title,
                        "effective_date": effective_date,
                        "chunk_index": len(structured_chunks),
                        "approx_tokens": len(chunk_str) // 4,
                    },
                }
            )

    return structured_chunks


def ingest_policies(policies_dir: Path = Path("policies")) -> dict[str, int]:
    """Load markdown files from policies_dir, structure-chunk, embed locally, and upsert."""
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
        chunks = chunk_markdown_structured(content, source_name=md_file.name)
        for item in chunks:
            all_ids.append(item["id"])
            all_docs.append(item["text"])
            all_metas.append(item["metadata"])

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


def rewrite_followup_query(
    question: str,
    chat_history: list[dict[str, Any]],
    model_id: str | None = None,
) -> str:
    """Rewrite a multi-turn follow-up question into a standalone search query using recent history."""
    if not chat_history:
        return question

    recent = chat_history[-4:]  # Last 2 user/assistant exchanges
    history_lines: list[str] = []
    for msg in recent:
        role = msg.get("role", "user").upper()
        text = "".join(b.get("text", "") for b in msg.get("content", []))
        history_lines.append(f"{role}: {text[:400]}")

    prompt = (
        f"CHAT HISTORY:\n" + "\n".join(history_lines) + f"\n\nFOLLOW-UP QUESTION: {question}\n\nSTANDALONE QUERY:"
    )

    client, resolved_model_id = _get_client_and_model(model_id)
    try:
        resp = client.converse(
            modelId=resolved_model_id,
            system=REWRITE_SYSTEM_PROMPT,
            messages=[{"role": "user", "content": [{"text": prompt}]}],
            inferenceConfig={"maxTokens": 100},
        )
        rewritten = "".join(b.get("text", "") for b in resp["output"]["message"]["content"]).strip()
        return rewritten if rewritten else question
    except Exception:
        return question


def _tokenize_bm25(text: str) -> list[str]:
    """Tokenize preserving hyphenated SKUs (e.g. ms-vlv-0200) and individual parts."""
    lowered = text.lower()
    exact_tokens = re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", lowered)
    split_parts = re.findall(r"[a-z0-9]+", lowered)
    return exact_tokens + [p for p in split_parts if p not in exact_tokens]


def _bm25_rank(
    query: str,
    corpus: list[dict[str, Any]],
    k1: float = 1.5,
    b: float = 0.75,
) -> list[tuple[str, float]]:
    """Score all corpus chunks with Okapi BM25 and return (chunk_id, score) descending."""
    tokenized_docs = [_tokenize_bm25(doc["text"]) for doc in corpus]
    num_docs = len(tokenized_docs)
    if num_docs == 0:
        return []

    avgdl = sum(len(d) for d in tokenized_docs) / num_docs
    df: Counter[str] = Counter()
    doc_freqs: list[Counter[str]] = []
    for tokens in tokenized_docs:
        tf = Counter(tokens)
        doc_freqs.append(tf)
        df.update(tf.keys())

    query_tokens = _tokenize_bm25(query)
    scored: list[tuple[str, float]] = []

    for doc, tokens, tf in zip(corpus, tokenized_docs, doc_freqs):
        score = 0.0
        dl = len(tokens)
        for q_tok in query_tokens:
            if q_tok not in tf:
                continue
            n_q = df[q_tok]
            idf = math.log(1.0 + (num_docs - n_q + 0.5) / (n_q + 0.5))
            freq = tf[q_tok]
            denom = freq + k1 * (1.0 - b + b * (dl / max(avgdl, 1.0)))
            score += idf * ((freq * (k1 + 1.0)) / denom)
        scored.append((doc["id"], score))

    scored.sort(key=lambda x: x[1], reverse=True)
    return scored


def _recency_bonus(effective_date: str) -> float:
    """Convert YYYY-MM-DD effective_date into a small recency preference bonus (0.0 to 0.30)."""
    if not effective_date or effective_date < "2024-01-01":
        return 0.0
    if effective_date >= "2025-10-01":
        return 0.30
    if effective_date >= "2025-01-01":
        return 0.15
    return 0.0


def rerank_chunks(
    question: str,
    candidates: list[dict[str, Any]],
    top_k: int = 5,
    prefer_latest_date: bool = True,
    model_id: str | None = None,
) -> list[dict[str, Any]]:
    """Rerank top candidate chunks using an LLM relevance judge + latest effective_date tie-break."""
    if len(candidates) <= 1:
        return candidates[:top_k]

    client, resolved_model_id = _get_client_and_model(model_id)
    formatted_candidates = "\n\n---\n\n".join(
        f"ID: {c['id']}\n{c['text']}" for c in candidates
    )
    user_msg = f"QUESTION: {question}\n\nCANDIDATES:\n{formatted_candidates}"

    for attempt in range(3):
        try:
            resp = client.converse(
                modelId=resolved_model_id,
                system=RERANK_SYSTEM_PROMPT,
                messages=[{"role": "user", "content": [{"text": user_msg}]}],
                inferenceConfig={"maxTokens": 512},
            )
            raw = "".join(b.get("text", "") for b in resp["output"]["message"]["content"]).strip()
            start = raw.find("{")
            end = raw.rfind("}")
            scores_map: dict[str, float] = json.loads(raw[start : end + 1])

            for c in candidates:
                base_score = float(scores_map.get(c["id"], 0.0))
                eff_date = c.get("metadata", {}).get("effective_date", "1970-01-01")
                date_boost = _recency_bonus(eff_date) if prefer_latest_date else 0.0
                final_score = base_score + date_boost
                c["rerank_score"] = final_score
                c["similarity"] = final_score

            reranked = sorted(
                candidates,
                key=lambda x: (
                    x.get("rerank_score", 0.0),
                    x.get("metadata", {}).get("effective_date", "1970-01-01") if prefer_latest_date else "",
                    x.get("rrf_score", 0.0),
                ),
                reverse=True,
            )
            return reranked[:top_k]
        except (EndpointConnectionError, ConnectTimeoutError, ReadTimeoutError):
            if attempt < 2:
                time.sleep(2**attempt)
                continue
        except ClientError as e:
            code = e.response.get("Error", {}).get("Code", "")
            if code in RETRYABLE_ERROR_CODES and attempt < 2:
                time.sleep(2**attempt)
                continue
            break
        except Exception:
            break

    return candidates[:top_k]


def retrieve_chunks(
    question: str,
    top_k: int = 5,
    mode: str = "hybrid_rerank",
    candidate_k: int = 20,
    rrf_k: int = 60,
    min_effective_date: str | None = None,
    prefer_latest_date: bool = True,
    model_id: str | None = None,
) -> list[dict[str, Any]]:
    """
    Retrieve top_k chunks with:
    - Hybrid Search (Dense vectors + BM25 merged via RRF)
    - Cross-chunk LLM Reranking (20 -> 5)
    - Metadata filtering (min_effective_date) & recency preference (prefer_latest_date)
    """
    collection = _get_collection()
    total_count = collection.count()
    if total_count == 0:
        raise RuntimeError("Vector database is empty. Run 'desk ingest' first.")

    query_kwargs: dict[str, Any] = {
        "query_texts": [question],
        "n_results": total_count,
        "include": ["documents", "metadatas", "distances"],
    }
    if min_effective_date:
        query_kwargs["where"] = {"effective_date": {"$gte": min_effective_date}}

    dense_res = collection.query(**query_kwargs)
    if not dense_res["ids"] or not dense_res["ids"][0]:
        return []

    chunk_map: dict[str, dict[str, Any]] = {}
    dense_rank_map: dict[str, int] = {}

    for rank, (cid, doc, meta, dist) in enumerate(
        zip(
            dense_res["ids"][0],
            dense_res["documents"][0],
            dense_res["metadatas"][0],
            dense_res["distances"][0],
        ),
        start=1,
    ):
        sim = 1.0 - float(dist)
        dense_rank_map[cid] = rank
        chunk_map[cid] = {
            "id": cid,
            "text": doc,
            "metadata": meta,
            "distance": float(dist),
            "similarity": sim,
            "dense_rank": rank,
        }

    if mode == "dense":
        ranked = sorted(chunk_map.values(), key=lambda x: x["dense_rank"])
        return ranked[:top_k]

    # BM25 lexical ranking
    bm25_scored = _bm25_rank(question, list(chunk_map.values()))
    bm25_rank_map: dict[str, int] = {}
    bm25_score_map: dict[str, float] = {}
    for rank, (cid, bscore) in enumerate(bm25_scored, start=1):
        bm25_rank_map[cid] = rank
        bm25_score_map[cid] = bscore

    # Reciprocal Rank Fusion (RRF)
    for cid, item in chunk_map.items():
        d_rank = dense_rank_map[cid]
        b_rank = bm25_rank_map[cid]
        b_score = bm25_score_map[cid]
        bm25_term = (1.0 / (rrf_k + b_rank)) if b_score > 0 else 0.0
        rrf_score = (1.0 / (rrf_k + d_rank)) + bm25_term
        item["bm25_rank"] = b_rank
        item["bm25_score"] = b_score
        item["rrf_score"] = rrf_score
        item["similarity"] = rrf_score

    fused = sorted(chunk_map.values(), key=lambda x: x["rrf_score"], reverse=True)

    if mode == "hybrid":
        return fused[:top_k]

    candidates = fused[: min(candidate_k, len(fused))]
    return rerank_chunks(
        question=question,
        candidates=candidates,
        top_k=top_k,
        prefer_latest_date=prefer_latest_date,
        model_id=model_id,
    )


def ask_with_rag(
    question: str,
    model_id: str | None = None,
    temperature: float | None = None,
    top_k: int = 5,
    mode: str = "hybrid_rerank",
    min_effective_date: str | None = None,
    prefer_latest_date: bool = True,
) -> dict[str, Any]:
    """Retrieve top_k chunks and generate a strictly cited answer via Bedrock."""
    hits = retrieve_chunks(
        question=question,
        top_k=top_k,
        mode=mode,
        min_effective_date=min_effective_date,
        prefer_latest_date=prefer_latest_date,
        model_id=model_id,
    )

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
