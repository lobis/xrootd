#!/usr/bin/env python3

"""Deterministic HTTPS token issuer used by the XRootD macaroon tests."""

import argparse
import json
import ssl
import threading
import time
from http.server import BaseHTTPRequestHandler
from socketserver import TCPServer, ThreadingMixIn


class TokenIssuerServer(ThreadingMixIn, TCPServer):
    """Serve on a kernel-selected loopback port without a DNS lookup."""

    daemon_threads = True

    def __init__(self, trace_file):
        super().__init__(("127.0.0.1", 0), TokenIssuerHandler)
        self.trace_file = trace_file
        self.advertised_url = "https://localhost:{}".format(
            self.server_address[1])
        self.trace_lock = threading.Lock()
        self.device_polls = 0
        self.device_google_polls = 0

    def trace(self, entry):
        with self.trace_lock:
            with open(self.trace_file, "a", encoding="utf-8") as stream:
                json.dump(entry, stream, separators=(",", ":"))
                stream.write("\n")


class TokenIssuerHandler(BaseHTTPRequestHandler):
    """Serve fixed issuer scenarios and record their requests."""

    protocol_version = "HTTP/1.1"

    def send_json(self, status, payload):
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, ssl.SSLEOFError):
            pass

    def read_body(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        return self.rfile.read(length).decode("utf-8", errors="replace")

    def record(self, body=""):
        host = self.headers.get("Host", "")
        self.server.trace(
            {
                "method": self.command,
                "url": "https://{}{}".format(host, self.path),
                "content_type": self.headers.get("Content-Type", ""),
                "accept": self.headers.get("Accept", ""),
                "body": body,
            }
        )

    def token_endpoint(self, scenario):
        return "{}/token/{}".format(self.server.advertised_url, scenario)

    def do_GET(self):
        self.record()
        metadata_prefix = "/.well-known/oauth-authorization-server/"
        if self.path.startswith(metadata_prefix):
            scenario = self.path[len(metadata_prefix):]
            if scenario == "slow-deadline":
                time.sleep(3)
                self.send_json(404, {"error": "metadata unavailable"})
                return
            if scenario in ("oauth-success", "oauth-failure",
                            "device-success"):
                metadata = {"token_endpoint": self.token_endpoint(scenario)}
                if scenario == "device-success":
                    metadata["device_authorization_endpoint"] = (
                        "{}/device/{}".format(
                            self.server.advertised_url, scenario
                        )
                    )
                self.send_json(200, metadata)
                return
            self.send_json(404, {"error": "metadata unavailable"})
            return

        if self.path == "/openid-success/.well-known/openid-configuration":
            self.send_json(
                200, {"token_endpoint": self.token_endpoint("openid-success")}
            )
            return

        if self.path == "/slow-deadline/.well-known/openid-configuration":
            time.sleep(3)
            self.send_json(404, {"error": "openid metadata unavailable"})
            return

        self.send_json(404, {"error": "openid metadata unavailable"})

    def do_POST(self):
        body = self.read_body()
        self.record(body)

        if self.path == "/device/device-success":
            if "client_id=id" in body and "scope=" in body:
                self.send_json(200, {
                    "device_code": "device-code",
                    "user_code": "TEST-CODE",
                    "verification_uri": "https://example.test/verify",
                    "expires_in": 30,
                    "interval": 1,
                })
            else:
                self.send_json(400, {"error": "invalid_request"})
            return

        if self.path == "/device/device-google":
            self.send_json(200, {
                "device_code": "google-device-code",
                "user_code": "GOOGLE-CODE",
                "verification_url": "https://example.test/google-verify",
                "expires_in": 30,
                "interval": 1,
            })
            return

        if self.path == "/token/device-google":
            with self.server.trace_lock:
                self.server.device_google_polls += 1
                count = self.server.device_google_polls
            if "device_code=google-device-code" not in body:
                self.send_json(400, {"error": "invalid_grant"})
            elif count == 1:
                self.send_json(428, {"error": "authorization_pending"})
            else:
                self.send_json(200, {"id_token": "google-device-id-token"})
            return

        if self.path == "/token/device-success":
            with self.server.trace_lock:
                self.server.device_polls += 1
                count = self.server.device_polls
            if "device_code=device-code" not in body:
                self.send_json(400, {"error": "invalid_grant"})
            elif count == 1:
                self.send_json(400, {"error": "authorization_pending"})
            else:
                self.send_json(200, {
                    "access_token": "device-access-token",
                    "id_token": "device-id-token",
                })
            return

        if self.path == "/token/oauth-success":
            if "&scope=" in body and "&client_secret=" in body:
                self.send_json(200, {"access_token": "oauth-token"})
            else:
                self.send_json(400, {"error": "unexpected OAuth body"})
            return

        if self.path == "/token/openid-success":
            if "&scope=" in body and "&client_secret=" in body:
                self.send_json(200, {"access_token": "openid-token"})
            else:
                self.send_json(400, {"error": "unexpected OAuth body"})
            return

        if self.path == "/token/oauth-failure":
            self.send_json(403, {"error": "OAuth request rejected"})
            return

        if self.path.startswith("/storage/direct-object"):
            self.send_json(200, {"macaroon": "direct-token"})
            return

        if self.path.startswith("/storage/must-not-be-called"):
            self.send_json(200, {"macaroon": "unexpected-direct-token"})
            return

        if self.path.startswith("/storage/deadline-object"):
            self.send_json(200, {"macaroon": "unexpected-deadline-token"})
            return

        self.send_json(404, {"error": "unknown token endpoint"})


def parse_arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cert", required=True)
    parser.add_argument("--key", required=True)
    parser.add_argument("--trace-file", required=True)
    return parser.parse_args()


def main():
    args = parse_arguments()
    server = TokenIssuerServer(args.trace_file)
    tls_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls_context.load_cert_chain(args.cert, args.key)
    server.socket = tls_context.wrap_socket(server.socket, server_side=True)
    print(server.advertised_url, flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
