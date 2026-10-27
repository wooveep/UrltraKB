"""Controllable real HTTP jobs server; no target endpoint or cloud account involved."""

import json
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Event, Thread


class PaddleJobs:
    def __init__(
        self,
        *,
        unknown_post=False,
        broken_download_once=False,
        pause_after_downloads=None,
        poll_errors=(),
        markdown_text="The pressure is 10 kPa. Do not exceed 25 C.",
    ):
        self.requests, self.inputs = [], {}
        self.started, self.release = Event(), Event()
        self.download_count = 0
        self.poll_error_count = 0
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def respond(self, body, content_type="application/json", status=200):
                body = json.dumps(body).encode() if isinstance(body, dict) else body
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                raw = self.rfile.read(int(self.headers["Content-Length"]))
                owner.requests.append(("POST", self.path, dict(self.headers), raw))
                filename = re.search(rb'filename="([^"]+)"', raw).group(1).decode()
                job = f"job-{len(owner.inputs) + 1}"
                owner.inputs[job] = filename
                if unknown_post:
                    self.close_connection = True
                    return
                self.respond({"data": {"jobId": job}, "vendorField": None})

            def do_GET(self):
                owner.requests.append(("GET", self.path, dict(self.headers), None))
                if self.path.startswith("/jobs/"):
                    if owner.poll_error_count < len(poll_errors):
                        status, body = poll_errors[owner.poll_error_count]
                        owner.poll_error_count += 1
                        self.respond(body, "text/plain", status=status)
                        return
                    job = self.path.rsplit("/", 1)[1]
                    self.respond(
                        {
                            "data": {
                                "jobId": job,
                                "state": "done",
                                "resultUrl": {
                                    "jsonUrl": owner.url + "/results/" + job,
                                },
                            },
                            "unknownBusinessField": [None, "keep-order"],
                        }
                    )
                else:
                    owner.download_count += 1
                    if (
                        pause_after_downloads is not None
                        and owner.download_count > pause_after_downloads
                    ):
                        owner.started.set()
                        owner.release.wait(30)
                    if broken_download_once and owner.download_count == 1:
                        self.respond({"download_not_validated": True})
                        return
                    job = self.path.rsplit("/", 1)[1]
                    page = {
                        "prunedResult": {"page_index": 0, "input_path": owner.inputs[job]},
                        "markdown": {
                            "text": markdown_text,
                            "images": {},
                        },
                    }
                    raw = json.dumps({"result": {"layoutParsingResults": [page]}})
                    raw = raw[:-1] + ',"precise":123456789.1234567890123456789}\n'
                    self.respond(raw.encode(), "application/jsonl")

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        self.thread = Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.release.set()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
