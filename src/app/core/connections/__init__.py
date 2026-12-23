"""MongoDB connections, one file per database:

- app_db.py  the app's database (MONGODB_URL_Storing / MONGODB_DB_Storing). Everything the app saves
             is one collection, `smart_lab_report`, split into kinds (reports, patients, lab_results …)

Both share one MongoClient per server URL (thread-safe, pooled): pointing both at one server costs nothing.
"""

import threading
from typing import Any

from pymongo import MongoClient

Doc = dict[str, Any]
_lock = threading.Lock()
_clients: dict[str, MongoClient[Doc]] = {}


def mongo_client(url: str) -> MongoClient[Doc]:
    """One client per MongoDB URL per process."""
    with _lock:
        client = _clients.get(url)
        if client is None:
            client = MongoClient(url, tz_aware=True, serverSelectionTimeoutMS=5000)
            _clients[url] = client
    return client
