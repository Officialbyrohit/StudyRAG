import os
import re
import fitz  # PyMuPDF
from typing import List, Dict, Any, Tuple
from pathlib import Path
import config
from core.vector_store import vector_store
from core.gemini_helper import build_genai_client, run_with_model_fallback

try:
    from google import genai
    from google.genai import types
    _NEW_GENAI = True
except ImportError:
    import google.generativeai as genai_legacy
    _NEW_GENAI = False


def get_embedding_client():
    """Returns an initialized Gemini client."""
    api_key = config.GEMINI_API_KEY or os.environ.get("GEMINI_API_KEY", "")
    if not api_key:
        raise ValueError("GEMINI_API_KEY is not set. Please set it in .env or environment.")
    
    if _NEW_GENAI:
        return build_genai_client(genai, types, api_key, timeout_ms=config.EMBEDDING_TIMEOUT_MS)
    else:
        genai_legacy.configure(api_key=api_key)
        return genai_legacy


def embed_texts(texts: List[str]) -> List[List[float]]:
    """Embed a list of text strings using Gemini embedding model (retry same model only)."""
    if not texts:
        return []

    client = get_embedding_client()
    embeddings = []
    
    # Process in batches of 16 to respect free-tier payload limits
    batch_size = 16
    for i in range(0, len(texts), batch_size):
        batch = texts[i:i + batch_size]

        def _embed_batch(model_name: str):
            if _NEW_GENAI:
                response = client.models.embed_content(
                    model=model_name,
                    contents=batch
                )
                return [emb.values for emb in response.embeddings]
            batch_vecs = []
            for text in batch:
                res = genai_legacy.embed_content(
                    model=model_name,
                    content=text,
                    task_type="retrieval_document"
                )
                batch_vecs.append(res['embedding'])
            return batch_vecs

        embeddings.extend(run_with_model_fallback([config.EMBEDDING_MODEL], _embed_batch))

    return embeddings


def embed_query(query: str) -> List[float]:
    """Embed a single search query using Gemini embedding model (retry same model only)."""
    client = get_embedding_client()

    def _embed_single(model_name: str):
        if _NEW_GENAI:
            response = client.models.embed_content(
                model=model_name,
                contents=[query]
            )
            return response.embeddings[0].values
        res = genai_legacy.embed_content(
            model=model_name,
            content=query,
            task_type="retrieval_query"
        )
        return res['embedding']

    return run_with_model_fallback([config.EMBEDDING_MODEL], _embed_single)


def split_text_into_chunks(text: str, chunk_size: int = config.CHUNK_SIZE, overlap: int = config.CHUNK_OVERLAP) -> List[str]:
    """Split text into overlapping chunks respecting sentence or paragraph boundaries."""
    text = text.strip()
    if not text:
        return []

    if len(text) <= chunk_size:
        return [text]

    chunks = []
    start = 0
    while start < len(text):
        end = start + chunk_size
        if end >= len(text):
            chunks.append(text[start:].strip())
            break

        # Look for sentence break within the last 15% of the chunk window
        search_window = text[max(start, end - overlap):end + 50]
        sentence_end = re.search(r'[.!?\n]', search_window)
        if sentence_end:
            actual_end = max(start, end - overlap) + sentence_end.end()
        else:
            actual_end = end

        chunk = text[start:actual_end].strip()
        if chunk:
            chunks.append(chunk)

        start = max(start + 1, actual_end - overlap)

    return chunks


def parse_and_chunk_pdf(
    file_path: Path,
    doc_name: str,
    chunk_size: int = config.CHUNK_SIZE,
    chunk_overlap: int = config.CHUNK_OVERLAP,
) -> Tuple[List[Dict[str, Any]], int]:
    """Extract pages from a PDF file with page metadata, then chunk each page."""
    doc = fitz.open(str(file_path))
    total_pages = len(doc)
    all_chunks = []
    chunk_counter = 0

    for page_num in range(1, total_pages + 1):
        page = doc.load_page(page_num - 1)
        page_text = page.get_text("text").strip()
        if not page_text:
            continue

        page_chunks = split_text_into_chunks(page_text, chunk_size=chunk_size, overlap=chunk_overlap)
        for c_text in page_chunks:
            chunk_counter += 1
            all_chunks.append({
                "doc_name": doc_name,
                "page": page_num,
                "total_pages": total_pages,
                "chunk_id": chunk_counter,
                "text": c_text
            })

    doc.close()
    return all_chunks, total_pages


def parse_and_chunk_text(
    file_path: Path,
    doc_name: str,
    chunk_size: int = config.CHUNK_SIZE,
    chunk_overlap: int = config.CHUNK_OVERLAP,
) -> Tuple[List[Dict[str, Any]], int]:
    """Parse a plain text or markdown file, splitting into chunks with synthetic page counts."""
    with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
        content = f.read()

    chunks = split_text_into_chunks(content, chunk_size=chunk_size, overlap=chunk_overlap)
    total_chunks = len(chunks)
    # Estimate ~4 chunks per "page" for citation purposes
    total_pages = max(1, (total_chunks + 3) // 4)
    all_chunks = []

    for i, c_text in enumerate(chunks):
        page_num = (i // 4) + 1
        all_chunks.append({
            "doc_name": doc_name,
            "page": page_num,
            "total_pages": total_pages,
            "chunk_id": i + 1,
            "text": c_text
        })

    return all_chunks, total_pages


def _build_chunks_for_document(
    file_path: Path,
    filename: str,
    chunk_size: int = config.CHUNK_SIZE,
    chunk_overlap: int = config.CHUNK_OVERLAP,
) -> Tuple[List[Dict[str, Any]], int]:
    """Parse and chunk an uploaded file on disk, or fall back to stored Qdrant text when rechunking."""
    if file_path.exists():
        extension = file_path.suffix.lower()
        if extension == ".pdf":
            return parse_and_chunk_pdf(file_path, filename, chunk_size=chunk_size, chunk_overlap=chunk_overlap)
        if extension in [".txt", ".md"]:
            return parse_and_chunk_text(file_path, filename, chunk_size=chunk_size, chunk_overlap=chunk_overlap)
        raise ValueError(f"Unsupported file format: {extension}. Please upload a PDF or TXT file.")

    # Fallback: reconstruct pages from existing indexed text if original file was not retained on disk
    stored_text = vector_store.get_document_full_text(filename)
    if not stored_text:
        raise FileNotFoundError(f"Document '{filename}' not found on disk or in index.")

    page_sections = re.split(r"---\s*\[Page\s+(\d+)\]\s*---\s*\n", stored_text)
    all_chunks = []
    chunk_counter = 0
    page_numbers = []
    if len(page_sections) > 1:
        for i in range(1, len(page_sections), 2):
            page_num = int(page_sections[i])
            page_body = page_sections[i + 1].strip()
            if not page_body:
                continue
            page_numbers.append(page_num)
            for c_text in split_text_into_chunks(page_body, chunk_size=chunk_size, overlap=chunk_overlap):
                chunk_counter += 1
                all_chunks.append({
                    "doc_name": filename,
                    "page": page_num,
                    "total_pages": 1,
                    "chunk_id": chunk_counter,
                    "text": c_text,
                })
        total_pages = max(page_numbers) if page_numbers else 1
        for c in all_chunks:
            c["total_pages"] = total_pages
    else:
        pieces = split_text_into_chunks(stored_text, chunk_size=chunk_size, overlap=chunk_overlap)
        total_pages = max(1, (len(pieces) + 3) // 4)
        for i, c_text in enumerate(pieces):
            all_chunks.append({
                "doc_name": filename,
                "page": (i // 4) + 1,
                "total_pages": total_pages,
                "chunk_id": i + 1,
                "text": c_text,
            })

    return all_chunks, total_pages


def ingest_document(
    file_path: Path,
    filename: str,
    chunk_size: int = config.CHUNK_SIZE,
    chunk_overlap: int = config.CHUNK_OVERLAP,
) -> Dict[str, Any]:
    """Full ingestion pipeline: Parse -> Chunk -> Embed with Gemini -> Store in Qdrant."""
    doc_name = filename
    chunks, total_pages = _build_chunks_for_document(
        file_path, doc_name, chunk_size=chunk_size, chunk_overlap=chunk_overlap
    )

    if not chunks:
        raise ValueError(f"Could not extract any readable text from {filename}.")

    # Generate embeddings via Gemini embedding model
    texts_to_embed = [c["text"] for c in chunks]
    embeddings = embed_texts(texts_to_embed)

    # Store in Qdrant
    indexed_count = vector_store.upsert_chunks(chunks, embeddings)

    return {
        "doc_name": doc_name,
        "total_pages": total_pages,
        "total_chunks": indexed_count,
        "chunk_size": chunk_size,
        "chunk_overlap": chunk_overlap,
        "status": "Ready"
    }


def rechunk_document(
    filename: str,
    chunk_size: int = config.CHUNK_SIZE,
    chunk_overlap: int = config.CHUNK_OVERLAP,
) -> Dict[str, Any]:
    """Re-parse, re-chunk, embed new chunks first, then atomically swap chunks in Qdrant."""
    if chunk_size < 200 or chunk_size > 4000:
        raise ValueError("chunk_size must be between 200 and 4000.")
    if chunk_overlap < 0 or chunk_overlap >= chunk_size:
        raise ValueError("chunk_overlap must be >= 0 and smaller than chunk_size.")

    file_path = config.UPLOAD_DIR / filename
    chunks, total_pages = _build_chunks_for_document(
        file_path, filename, chunk_size=chunk_size, chunk_overlap=chunk_overlap
    )
    if not chunks:
        raise ValueError(f"Could not extract any readable text from {filename}.")

    # Embed before deleting old chunks so failed API calls never lose indexed data
    embeddings = embed_texts([c["text"] for c in chunks])
    vector_store.delete_document(filename)
    indexed_count = vector_store.upsert_chunks(chunks, embeddings)

    return {
        "doc_name": filename,
        "total_pages": total_pages,
        "total_chunks": indexed_count,
        "chunk_size": chunk_size,
        "chunk_overlap": chunk_overlap,
        "status": "Ready",
    }
