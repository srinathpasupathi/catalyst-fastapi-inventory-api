"""Try the API without Catalyst. Data is kept in memory and lost on exit.

API_KEYS=<24 characters or more> python test/run_local.py
"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).parent.parent / "inventory_api"))

import uvicorn  # noqa: E402

from api import create_app  # noqa: E402
from memory_store import MemoryStore  # noqa: E402

store = MemoryStore()
uvicorn.run(create_app(lambda _request: store), host="127.0.0.1", port=9000)
