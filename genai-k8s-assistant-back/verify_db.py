# run this once: python verify_db.py
import pysqlite3, sys
sys.modules["sqlite3"] = pysqlite3
import chromadb

chroma = chromadb.PersistentClient(path="/app/vectorstore")
collection = chroma.get_or_create_collection("k8s_docs")

count = collection.count()
print(f"Total chunks in ChromaDB: {count}")

if count > 0:
    sample = collection.peek(5)
    for i, doc in enumerate(sample["documents"]):
        print(f"\n--- Chunk {i+1} ---")
        print(doc[:200])
else:
    print("ChromaDB is EMPTY — ingestion did not work or was never run.")
