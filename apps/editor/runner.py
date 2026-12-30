"""Serieller Unix-Socket-Dienst. Ein kurzlebiger Kindprozess je Arbeitskopie."""

import json
import logging
import os
import socket
import socketserver
import sys
from io import BufferedIOBase
from pathlib import Path

from config.errorlog import configure, log_failure

from .harness import Gateway, Harness, HarnessError, Json

logger = logging.getLogger(__name__)

MAX_BYTES = 128 * 1024 * 1024
TIMEOUT = 600


def send(stream: BufferedIOBase, data: Json) -> None:
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()
    if len(payload) > MAX_BYTES:
        raise HarnessError("Arbeitsstand zu groß.")
    stream.write(payload + b"\n")
    stream.flush()


def receive(stream: BufferedIOBase) -> Json:
    line = stream.readline(MAX_BYTES + 1)
    if not line.endswith(b"\n"):
        raise HarnessError("Verbindung zum Editor abgebrochen.")
    data = json.loads(line)
    if not isinstance(data, dict):
        raise HarnessError("Ungültige Editor-Antwort.")
    return data


def execute(address: str, job: Json, gateway: Gateway) -> Json:
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(TIMEOUT)
        client.connect(address)
        with client.makefile("rwb") as stream:
            send(stream, job)
            while True:
                message = receive(stream)
                if message.get("kind") == "result":
                    return message
                if message.get("kind") == "error":
                    raise HarnessError("Der isolierte Editor konnte keinen Vorschlag erstellen.")
                send(stream, gateway(message))


class Handler(socketserver.StreamRequestHandler):
    timeout = TIMEOUT

    def handle(self) -> None:
        def ask(request: Json) -> Json:
            send(self.wfile, request)
            return receive(self.rfile)

        try:
            result = Harness(receive(self.rfile), ask).run()
            send(self.wfile, result)
        except (HarnessError, KeyError, ValueError, TypeError, RecursionError) as exc:
            log_failure(logger, exc, "Editor-Auftrag fehlgeschlagen")
            send(self.wfile, {"kind": "error"})


class Server(socketserver.ForkingMixIn, socketserver.UnixStreamServer):
    max_children = 1

    def handle_error(self, _request: object, _client_address: object) -> None:
        """Fehler ohne Nutzdaten und ohne Traceback aus Modellantworten protokollieren."""
        exc = sys.exception()
        if exc is not None:
            log_failure(logger, exc, "Verbindung fehlgeschlagen")


def serve(address: Path) -> None:
    os.umask(0o077)
    address.unlink(missing_ok=True)
    with Server(str(address), Handler) as server:
        server.serve_forever()


if __name__ == "__main__":
    configure()
    serve(Path("/ipc/editor.sock"))
