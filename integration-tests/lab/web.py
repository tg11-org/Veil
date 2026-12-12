"""Tells each client its address. /large is a download for the speed test."""
import http.server
import socket


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        large = self.path == "/large"
        body = self.client_address[0].removeprefix("::ffff:").encode()
        self.send_response(200)
        self.send_header("Content-Length", str(1 << 30 if large else len(body)))
        self.end_headers()
        if large:
            block = bytes(1 << 20)
            for _ in range(1 << 10):
                self.wfile.write(block)
        else:
            self.wfile.write(body)

    def log_message(self, *_):
        pass


class Server(http.server.ThreadingHTTPServer):
    address_family = socket.AF_INET6


Server(("::", 80), Handler).serve_forever()
