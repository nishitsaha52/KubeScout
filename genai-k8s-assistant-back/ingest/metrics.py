import json
from datetime import datetime

# [metrics persistence] Log file stored on the PVC-backed vectorstore path
# (/app/vectorstore is mounted from PVC with Retain policy).
# This means metrics survive pod restarts, redeployments, and rollbacks.
# Previously was /app/metrics.log which was lost on every pod restart.
LOG_FILE = "/app/vectorstore/metrics.log"


def log_event(data: dict):
    entry = {
        "timestamp": datetime.utcnow().isoformat(),
        **data
    }

    with open(LOG_FILE, "a") as f:
        f.write(json.dumps(entry) + "\n")
