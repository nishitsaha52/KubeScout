import redis
import json
import os
import logging

REDIS_HOST = os.getenv("REDIS_HOST", "localhost")
REDIS_PORT = int(os.getenv("REDIS_PORT", 6379))
REDIS_DB   = int(os.getenv("REDIS_DB", 0))

r = redis.Redis(
    host=REDIS_HOST,
    port=REDIS_PORT,
    db=REDIS_DB,
    decode_responses=True,
    socket_connect_timeout=3,
    socket_timeout=3
)


def cache_get(key):
    try:
        data = r.get(key)
        return json.loads(data) if data else None
    except Exception as e:
        logging.error(f"cache_get failed for {key}: {e}")
        return None


def cache_set(key, value, ttl=30):
    try:
        r.setex(key, ttl, json.dumps(value))
        return True
    except Exception as e:
        logging.error(f"cache_set failed for {key}: {e}")
        return False


def cache_delete(key):
    try:
        r.delete(key)
        return True
    except Exception as e:
        logging.error(f"cache_delete failed for {key}: {e}")
        return False
