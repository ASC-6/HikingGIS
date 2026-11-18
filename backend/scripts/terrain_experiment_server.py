"""Loopback-only read-only server for the experimental terrain directory."""
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


class Handler(SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header('Access-Control-Allow-Origin', 'http://127.0.0.1:5177')
        super().end_headers()


if __name__ == '__main__':
    directory = Path(__file__).resolve().parents[2] / 'data/dem/processed/wugongshan/terrain_experimental'
    server = ThreadingHTTPServer(('127.0.0.1', 8866), partial(Handler, directory=str(directory)))
    server.serve_forever()
