"""Real native release artifacts served over loopback for installer integration tests."""
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import platform
import threading
import tomllib
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parent
VERSION = tomllib.loads((ROOT / "Cargo.toml").read_text())["package"]["version"]
TAG = "v" + VERSION
BINARY = Path(os.environ.get("FFCOMPRESS_TEST_BINARY", str(ROOT / ("ffcompress.exe" if os.name == "nt" else "ffcompress")))).resolve()


def host_target():
    machine = platform.machine().lower()
    arch = "aarch64" if machine in ("arm64", "aarch64") else "x86_64"
    system = platform.system()
    return {
        "Darwin": f"{arch}-apple-darwin",
        "Linux": f"{arch}-unknown-linux-musl",
        "Windows": f"{arch}-pc-windows-msvc",
    }[system]


def asset_name(target):
    return "ffcompress-" + target + (".exe" if "windows" in target else "")


class ReleaseServer:
    def __init__(self, binary=BINARY):
        self.asset = asset_name(host_target())
        self.files = {
            self.asset: Path(binary).read_bytes(),
            self.asset + ".LICENSES.txt": (ROOT / "LICENSE").read_bytes(),
        }
        self.files[self.asset + ".sha256"] = "".join(
            f"{hashlib.sha256(data).hexdigest()}  {name}\n"
            for name, data in self.files.items()
        ).encode()
        self.requests = []
        self.tag = TAG
        self.server = None
        self.thread = None
        self.base_url = None

    def __enter__(self):
        fixture = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def serve(self, head=False):
                path = unquote(urlsplit(self.path).path)
                fixture.requests.append((self.command, path))
                if path == "/releases/latest":
                    self.send_response(302)
                    self.send_header("Location", fixture.base_url + "/releases/tag/" + fixture.tag)
                    self.end_headers()
                    return
                if path == "/releases/tag/" + fixture.tag:
                    data = b"local release fixture"
                elif path.startswith("/releases/download/" + fixture.tag + "/"):
                    name = path.rsplit("/", 1)[-1]
                    data = fixture.files.get(name)
                    if data is None:
                        self.send_error(404)
                        return
                else:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                if not head:
                    self.wfile.write(data)

            def do_GET(self):
                self.serve()

            def do_HEAD(self):
                self.serve(head=True)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base_url = f"http://127.0.0.1:{self.server.server_port}"
        self.thread = threading.Thread(target=lambda: self.server.serve_forever(poll_interval=0.01), daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *_exc):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
