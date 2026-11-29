"""AIO H4 gateway (throwaway fault VM): fronts aio-demo and counts requests in Micrometer's format."""
import threading, time, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

COUNTS, LOCK = {}, threading.Lock()
STARTED = int(time.time())  # process_start_time_seconds: the identity AIO watches on non-target units

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path == "/metrics":
            with LOCK:
                rows = sorted(COUNTS.items())
            body = f"# TYPE process_start_time_seconds gauge\nprocess_start_time_seconds {STARTED}\n"
            body += "# TYPE http_server_requests_seconds_count counter\n" + "".join(
                f'http_server_requests_seconds_count{{method="GET",uri="/",status="{s}",outcome="{o}"}} {n}\n'
                for (s, o), n in rows)
            return self.reply(200, body.encode())
        try:
            with urllib.request.urlopen("http://127.0.0.1:8080/", timeout=2) as up:
                up.read()
                status = up.status
        except Exception:
            status = 502
        outcome = "SUCCESS" if status < 400 else "CLIENT_ERROR" if status < 500 else "SERVER_ERROR"
        with LOCK:
            COUNTS[(status, outcome)] = COUNTS.get((status, outcome), 0) + 1
        self.reply(status, b"ok\n" if status < 400 else b"upstream down\n")

    def reply(self, status, body):
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

ThreadingHTTPServer(("127.0.0.1", 8081), Handler).serve_forever()
