import pysqlite3
import sys
sys.modules["sqlite3"] = pysqlite3

import os
import time
import hashlib
from dotenv import load_dotenv
from openai import OpenAI
import chromadb
from concurrent.futures import ThreadPoolExecutor, as_completed  # 🔥 NEW

try:
    from ingest.cache import cache_get, cache_set
except:
    from cache import cache_get, cache_set

load_dotenv()

# Configuration
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_PATH = os.path.join(BASE_DIR, "data/docs")
DB_PATH = os.path.join(BASE_DIR, "/app/vectorstore")

client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))

chroma = chromadb.PersistentClient(path=DB_PATH)
collection = chroma.get_or_create_collection(name="k8s_docs")

BATCH_SIZE = 10
MAX_WORKERS = 3  # 🔥 Tune: 2–6 safe


# -------------------------------
# HASH HELPER
# -------------------------------
def get_chunk_hash(text: str) -> str:
    return hashlib.md5(text.strip().encode()).hexdigest()


# -------------------------------
# LOAD DOCS
# -------------------------------
def load_documents():
    documents = []

    if not os.path.exists(DATA_PATH):
        print(f"Error: Data path {DATA_PATH} does not exist.")
        return documents

    for file in os.listdir(DATA_PATH):
        if file.endswith(".txt"):
            with open(os.path.join(DATA_PATH, file), "r") as f:
                documents.append(f.read())

    return documents


# -------------------------------
# SMART CHUNKING
# -------------------------------
def split_documents(docs):
    chunks = []

    for doc in docs:
        sections = doc.split("\n\n")

        for sec in sections:
            sec = sec.strip()

            if len(sec) < 50:
                continue

            chunks.append(sec)

    return chunks


# -------------------------------
# BATCH EMBEDDING
# -------------------------------
#def embed_batch(texts, retry_count=3):
#    for attempt in range(retry_count):
#        try:
#            response = client.models.embed_content(
#                model="models/gemini-embedding-2-preview",
#                contents=texts
#            )
#            return [e.values for e in response.embeddings]
#
#        except errors.ClientError as e:
#            print(f"Batch API Error (Attempt {attempt+1}): {e}")
#            if "404" in str(e):
#                break
#
#        except Exception as e:
#            print(f"Unexpected batch error: {e}")
#
#        time.sleep(2 ** attempt)
#
#    return [None] * len(texts)
def embed_batch(texts, retry_count=3):
    # OpenAI limit: 2048 texts per request
    if len(texts) > 2048:
        results = []
        for i in range(0, len(texts), 2048):
            batch  = texts[i:i+2048]
            result = embed_batch(batch, retry_count)
            results.extend(result)
        return results

    for attempt in range(retry_count):
        try:
            response = client.embeddings.create(
                model=os.getenv("EMBEDDING_MODEL", "text-embedding-3-large"),
                input=texts
            )
            return [e.embedding for e in sorted(response.data, key=lambda x: x.index)]

        except Exception as e:
            print(f"Batch embedding error (attempt {attempt+1}): {e}")

        time.sleep(2 ** attempt)

    return [None] * len(texts)


# -------------------------------
# PROCESS BATCH
# -------------------------------
def process_batch(chunks, ids):
    print(f"🚀 Processing batch of {len(chunks)} chunks")

    embeddings = embed_batch(chunks)

    for chunk, chunk_id, embedding in zip(chunks, ids, embeddings):

        if not embedding:
            print(f"Skipping chunk {chunk_id}")
            continue

        cache_set(f"embed:{chunk_id}", embedding, ttl=86400)

        collection.add(
            documents=[chunk],
            embeddings=[embedding],
            ids=[chunk_id]
        )


# -------------------------------
# MAIN INGEST (PARALLEL)
# -------------------------------
def main():
    print("Loading documents...")
    docs = load_documents()

    if not docs:
        print("No documents found.")
        return

    print(f"Splitting {len(docs)} documents into chunks...")
    chunks = split_documents(docs)

    print(f"Starting ingestion of {len(chunks)} chunks...")

    batch_chunks = []
    batch_ids = []
    futures = []

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:

        for i, chunk in enumerate(chunks):

            chunk_id = get_chunk_hash(chunk)

            # 1. Skip if already in DB
            try:
                existing = collection.get(ids=[chunk_id])
                if existing and existing.get("ids"):
                    print(f"Skipping existing chunk {i}")
                    continue
            except Exception:
                pass

            # 2. Check cache
            cached_embedding = cache_get(f"embed:{chunk_id}")

            if cached_embedding:
                print(f"Cache hit for chunk {i}")

                collection.add(
                    documents=[chunk],
                    embeddings=[cached_embedding],
                    ids=[chunk_id]
                )
                continue

            # 3. Add to batch
            batch_chunks.append(chunk)
            batch_ids.append(chunk_id)

            # 4. Submit batch in parallel
            if len(batch_chunks) >= BATCH_SIZE:
                futures.append(
                    executor.submit(process_batch, batch_chunks.copy(), batch_ids.copy())
                )
                batch_chunks = []
                batch_ids = []

        # Remaining batch
        if batch_chunks:
            futures.append(
                executor.submit(process_batch, batch_chunks, batch_ids)
            )

        # Wait for all batches
        for f in as_completed(futures):
            try:
                f.result()
            except Exception as e:
                print(f"Batch failed: {e}")

    print("\nVector DB ready.")


if __name__ == "__main__":
    main()
