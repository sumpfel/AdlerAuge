#!/usr/bin/env python3
"""Website that shows live what the radars see: http://<address of the Orange Pi>:8080

Anyone in the same network can open it. follow_person.py gets the targets from here.

Examples:
    sudo .venv/bin/python src/radar_web.py --install     # start now and at every boot
    sudo .venv/bin/python src/radar_web.py --uninstall
    .venv/bin/python src/radar_web.py                    # just run it
"""

import argparse
import json
import os
import subprocess
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from radar import PORT, Tracker
from radar.client import HTTP_PORT

PAGE = Path(__file__).parent / "radar" / "page.html"
UPDATE_S = 0.1  # between two pictures on the website
SERVICE = Path("/etc/systemd/system/adlerauge-radar.service")
UNIT = """[Unit]
Description=AdlerAuge: radar website

[Service]
User={user}
SupplementaryGroups=dialout
ExecStart={python} {script} --port {port} --http-port {http_port}
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
"""


class Handler(BaseHTTPRequestHandler):
    tracker: Tracker
    timeout = 10  # a browser that vanished does not keep its thread

    def do_GET(self):
        if self.path == "/":
            self.reply("text/html; charset=utf-8", PAGE.read_bytes())
        elif self.path == "/state":
            self.reply("application/json", json.dumps(self.tracker.state()).encode())
        elif self.path == "/events":
            self.events()
        else:
            self.send_error(404)

    def reply(self, content_type: str, body: bytes) -> None:
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def events(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            while True:
                self.wfile.write(f"data: {json.dumps(self.tracker.state())}\n\n".encode())
                time.sleep(UPDATE_S)
        except OSError:  # the browser is gone
            pass

    def log_message(self, *_):
        pass


def install(args: argparse.Namespace) -> None:
    user = os.environ.get("SUDO_USER", "root")
    SERVICE.write_text(UNIT.format(user=user, python=sys.executable, script=Path(__file__).resolve(),
                                   port=args.port, http_port=args.http_port))
    subprocess.run(["systemctl", "daemon-reload"], check=True)
    subprocess.run(["systemctl", "enable", SERVICE.name], check=True)
    subprocess.run(["systemctl", "restart", SERVICE.name], check=True)


def uninstall() -> None:
    subprocess.run(["systemctl", "disable", "--now", SERVICE.name], check=False)
    SERVICE.unlink(missing_ok=True)
    subprocess.run(["systemctl", "daemon-reload"], check=True)


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--port", default=PORT, help=f"USB port of the ESP32-C3 (default {PORT})")
    p.add_argument("--http-port", type=int, default=HTTP_PORT, help=f"default {HTTP_PORT}")
    p.add_argument("--install", action="store_true", help="run at every boot (needs sudo)")
    p.add_argument("--uninstall", action="store_true", help="remove it again (needs sudo)")
    args = p.parse_args()
    try:
        if args.install:
            install(args)
            return 0
        if args.uninstall:
            uninstall()
            return 0
        server = ThreadingHTTPServer(("", args.http_port), Handler)
    except OSError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    server.daemon_threads = True
    Handler.tracker = Tracker(args.port)
    Handler.tracker.start()
    print(f"http://localhost:{args.http_port}, Ctrl+C to stop", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
