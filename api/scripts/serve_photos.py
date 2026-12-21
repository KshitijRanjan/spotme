"""Tiny static file server for e2e photos (stand-in for the R2 public bucket).

Serves --dir with `Access-Control-Allow-Origin: *` (needed by the browser ZIP fetches) and a
/healthz endpoint. Usage: python scripts/serve_photos.py --dir ../.e2e-photos --port 9000
"""

import argparse
import functools
import sys
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer


class Handler(SimpleHTTPRequestHandler):
    def end_headers(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        super().end_headers()

    def do_GET(self) -> None:
        if self.path == "/healthz":
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"ok")
            return
        super().do_GET()

    def log_message(self, *_args) -> None:  # quiet
        pass


class Server(ThreadingHTTPServer):
    def handle_error(self, request, client_address) -> None:
        # browsers abort image fetches (lazy loading, navigation): not worth a traceback
        if not isinstance(sys.exc_info()[1], (BrokenPipeError, ConnectionResetError)):
            super().handle_error(request, client_address)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--dir", default=".e2e-photos")
    p.add_argument("--port", type=int, default=9000)
    args = p.parse_args()
    handler = functools.partial(Handler, directory=args.dir)
    Server(("127.0.0.1", args.port), handler).serve_forever()


if __name__ == "__main__":
    main()
