"""A small local copy of the Data Store endpoints that the real SDK calls.

It answers only the query shapes used in store.py and it fails on anything else.
Numbers are returned as strings on purpose.
"""
import json
import re
import socketserver
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

UNIQUE = {"StockItem": ["sku"], "StockMovement": ["seq_key", "request_id"]}
SELECT = re.compile(
    r"SELECT (?P<columns>[\w, ]+) FROM (?P<table>\w+)"
    r"(?: WHERE (?P<where>.+?))?"
    r"(?: ORDER BY (?P<order>\w+) (?P<way>ASC|DESC))? LIMIT (?P<limit>\d+)"
)
CONDITION = re.compile(r"(\w+) (=|<|>) (?:'([^']*)'|(\d+))")


class FakeCatalyst(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        self.tables = {name: [] for name in UNIQUE}
        self.requests = []
        self.lock = threading.Lock()
        self.next_id = 5_000_000_000_001
        self.url = f"http://127.0.0.1:{self.server_port}"
        threading.Thread(target=self.serve_forever, daemon=True).start()

    def server_bind(self):
        # HTTPServer looks up the host name here, which can take many seconds.
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]

    def query(self, zcql):
        match = SELECT.fullmatch(zcql)
        assert match, f"unexpected ZCQL: {zcql}"
        rows = [dict(row) for row in self.tables[match["table"]]]
        for condition in (match["where"] or "").split(" AND "):
            column, operator, text, number = CONDITION.fullmatch(condition).groups()
            wanted = text if number is None else int(number)
            as_type = str if number is None else int
            compare = {
                "=": lambda a, b: a == b,
                "<": lambda a, b: a < b,
                ">": lambda a, b: a > b,
            }[operator]
            rows = [row for row in rows if compare(as_type(row[column]), wanted)]
        if match["order"]:
            rows.sort(key=lambda row: int(row[match["order"]]), reverse=match["way"] == "DESC")
        columns = match["columns"].split(", ")
        return [
            {match["table"]: {column: str(row[column]) for column in columns}}
            for row in rows[: int(match["limit"])]
        ]

    def insert(self, table, row):
        with self.lock:
            for old in self.tables[table]:
                if any(old[column] == row[column] for column in UNIQUE[table]):
                    return None
            row = {**row, "ROWID": self.next_id}
            self.next_id += 1
            self.tables[table].append(row)
            return {key: str(value) for key, value in row.items()}

    def update(self, table, row):
        old = next(r for r in self.tables[table] if str(r["ROWID"]) == str(row["ROWID"]))
        old.update({key: value for key, value in row.items() if key != "ROWID"})
        return {key: str(value) for key, value in old.items()}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def _handle(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.requests.append((self.command, self.path, dict(self.headers)))
        table = re.fullmatch(r"/baas/v1/project/123/table/(\w+)/row", self.path)
        if self.path == "/baas/v1/project/123/query":
            data = self.server.query(body["query"])
        elif table and self.command == "POST":
            data = [self.server.insert(table[1], row) for row in body]
        elif table and self.command == "PATCH":
            data = [self.server.update(table[1], row) for row in body]
        else:
            return self._send(404, {"error_code": "NOT_FOUND", "message": self.path})
        if data == [None]:
            return self._send(409, {"error_code": "DUPLICATE_VALUE", "message": "duplicate"})
        self._send(200, data)

    do_POST = do_PATCH = do_GET = _handle

    def _send(self, status, data):
        text = json.dumps({"data": data}).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(text)))
        self.end_headers()
        self.wfile.write(text)
