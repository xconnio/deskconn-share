"""The whole stack, end to end: the real daemon and `desk share`, the share site in Chrome.

Everything run.py starts (Postgres, the router, both services), with the router on deskconn's
production config (only its listeners and service keys changed), plus:
  - the machine's daemon (`desk serve`), with a home folder of test files
  - `desk share` to share a file, a folder for a named user and a secret, list and revoke
  - the share site (deskconn-web-app's share/), built and served, opening the links in headless Chrome
and checks what the browser downloads is what was shared, byte for byte.

`make e2e-stack`; needs what run.py does, and Go, Node and Chrome:
  DESKCONN_DIR          a deskconn checkout (default ../deskconn), branch share
  WEB_APP_DIR           a deskconn-web-app checkout with node_modules (default ../deskconn-web-app)
  CHROME                Chrome or Chromium (default /usr/bin/google-chrome)
"""

import asyncio
import base64
import hashlib
import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

import yaml

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import run  # noqa: E402
from run import K, PORT, REPO, as_user, call, check, psql  # noqa: E402

DESKCONN = os.environ.get("DESKCONN_DIR", os.path.join(REPO, "..", "deskconn"))
WEB_APP = os.environ.get("WEB_APP_DIR", os.path.join(REPO, "..", "deskconn-web-app"))
QUIC_PORT, WT_PORT, WEB_PORT = 18091, 18092, 18093
WEB = f"http://127.0.0.1:{WEB_PORT}"


def router_config(cert: str, key: str) -> str:
    """deskconn's production router config, listening here instead, with this run's service keys."""
    with open(os.path.join(DESKCONN, "deploy", "cloud-router", "router.yaml")) as f:
        config = yaml.safe_load(f)
    tls = {"certificate": cert, "key": key}
    config["transports"] = [
        {"type": "websocket", "listener": "tcp", "address": f"127.0.0.1:{PORT}", "serializers": ["json", "cbor"]},
        {"type": "quic", "listener": "udp", "address": f"127.0.0.1:{QUIC_PORT}", "tls": tls},
        {"type": "webtransport", "listener": "udp", "address": f"127.0.0.1:{WT_PORT}", "path": "/wamp", "tls": tls},
    ]
    keys = {"deskconn-account-service": K["account"]["public"], "deskconn-share-service": K["share"]["public"]}
    for authenticator in config["authenticators"]["cryptosign"]:
        if authenticator["authid"] in keys:
            authenticator["authorized_keys"] = [keys[authenticator["authid"]]]
    return yaml.safe_dump(config, sort_keys=False)


def certificate(tmp: str) -> tuple[str, str, str]:
    """A certificate Chrome trusts by its hash: ECDSA P-256, valid for less than 14 days."""
    cert, key = os.path.join(tmp, "cert.pem"), os.path.join(tmp, "key.pem")
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes"]
        + ["-keyout", key, "-out", cert, "-days", "10", "-subj", "/CN=127.0.0.1"]
        + ["-addext", "subjectAltName=IP:127.0.0.1,DNS:localhost"],
        check=True,
        capture_output=True,
    )
    der = subprocess.run(["openssl", "x509", "-in", cert, "-outform", "der"], check=True, capture_output=True).stdout
    return cert, key, base64.b64encode(hashlib.sha256(der).digest()).decode()


def build(tmp: str) -> tuple[str, str]:
    desk = os.path.join(tmp, "desk")
    subprocess.run(["go", "build", "-o", desk, "./cmd/deskconn"], cwd=DESKCONN, check=True)
    web = os.path.join(tmp, "web")
    subprocess.run(
        ["npx", "vite", "build", "--config", "share/vite.config.ts", "--outDir", web, "--emptyOutDir"],
        cwd=WEB_APP,
        check=True,
        capture_output=True,
    )
    return desk, web


def serve_site(web: str, cert_hash: str):
    """The share site as nginx serves it: one page for every path, config.js for this run."""
    config = f"window.__APP_CONFIG__ = {
        json.dumps(
            {
                'WAMP_WT_URL': f'https://127.0.0.1:{WT_PORT}/wamp',
                'WAMP_WT_CERT_URL': f'{WEB}/wt-cert-hash',
                'WEB_APP_URL': WEB,
            }
        )
    };"

    class Site(SimpleHTTPRequestHandler):
        extensions_map = {
            **SimpleHTTPRequestHandler.extensions_map,
            ".wasm": "application/wasm",
            ".js": "text/javascript",
        }

        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=web, **kwargs)

        def do_GET(self):
            path = urlsplit(self.path).path
            body = {
                "/config.js": (config, "text/javascript"),
                "/wt-cert-hash": (json.dumps({"hash": cert_hash}), "application/json"),
            }.get(path)
            if body:
                data = body[0].encode()
                self.send_response(200)
                self.send_header("Content-Type", body[1])
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            if not os.path.isfile(os.path.join(web, path.lstrip("/"))):
                self.path = "/index.html"
            super().do_GET()

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", WEB_PORT), Site)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def files(home: str) -> dict[str, bytes]:
    """What the machine shares: a file over a few chunks, and a folder with a subfolder."""
    content = {
        "Documents/report.bin": os.urandom(3 * 1024 * 1024 + 123),
        "Documents/photos/a.bin": os.urandom(200_000),
        "Documents/photos/trip/b.txt": "a little ü text\n".encode(),
        "Documents/photos/trip/empty.txt": b"",
    }
    for rel, data in content.items():
        path = os.path.join(home, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
    return content


def local(link: str) -> str:
    """A link the CLI printed, on this run's share site."""
    parts = urlsplit(link)
    return WEB + parts.path + (f"#{parts.fragment}" if parts.fragment else "")


def browser(steps: list[dict]) -> dict[str, dict]:
    done = subprocess.run(
        ["node", "share/tests/e2e/browser.mjs", json.dumps({"steps": steps})],
        cwd=WEB_APP,
        capture_output=True,
        text=True,
        timeout=300,
    )
    if done.returncode != 0:
        raise RuntimeError(f"the browser failed:\n{done.stderr}")
    return {r["name"]: r for r in json.loads(done.stdout)}


def login_of(name: str) -> dict:
    expires = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
    return {
        "email": K[name]["authid"],
        "privateKey": K[name]["private"],
        "publicKey": K[name]["public"],
        "expiresAt": expires,
    }


def scenario(tmp: str, start, desk: str):
    home = os.path.join(tmp, "home")
    cfg = os.path.join(home, ".deskconn")
    os.makedirs(cfg, mode=0o700)
    content = files(home)
    # The machine, attached; and its owner, logged in to the CLI. As `desk attach` and
    # `desk auth login` would leave them.
    with open(os.path.join(cfg, "credentials.json"), "w") as f:
        json.dump(
            {
                "realm": "realm-1",
                "authid": K["machine"]["authid"],
                "public_key": K["machine"]["public"],
                "private_key": K["machine"]["private"],
            },
            f,
        )
    expires = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
    with open(os.path.join(cfg, "id_ed25519"), "w") as f:
        f.write(f"{K['owner']['private']} {K['owner']['authid']} {expires}")
    env = {"PATH": os.environ["PATH"], "HOME": home, "DESKCONN_CLOUD_QUIC_ADDRESS": f"127.0.0.1:{QUIC_PORT}"}

    start("daemon", [desk, "serve"], home, env)

    async def daemon_ready():
        end = time.monotonic() + 60
        while True:
            try:
                owner = await as_user("owner", "realm-1")
                await call(owner, "com.deskconn.admin.share.remove", "A" * 22)
                return
            except Exception:
                if time.monotonic() > end:
                    raise
                await asyncio.sleep(0.5)

    asyncio.run(daemon_ready())
    check("the daemon serves the machine", True)

    def desk_cmd(*args, stdin=None):
        result = subprocess.run(
            [desk, *args], cwd=home, env=env, input=stdin, capture_output=True, text=True, timeout=60
        )
        return result.returncode, result.stdout.strip(), result.stderr.strip()

    code, public, err = desk_cmd("share", "Documents/report.bin", "--downloads", "2")
    check("desk share: a public link", code == 0 and "/#" in public, err)
    code, named, err = desk_cmd("share", "Documents/photos", "--for", K["recipient"]["authid"])
    check("desk share: a folder for a named user", code == 0 and "/s/" in named, err)
    code, secret_link, err = desk_cmd("share", "secret", stdin="the wifi password\n")
    check("desk share secret", code == 0 and "/#" in secret_link, err)
    code, denied, err = desk_cmd("share", ".ssh")
    check("desk share refuses ~/.ssh", code != 0, denied)
    code, listed, err = desk_cmd("share", "ls")
    check(
        "desk share ls lists them",
        code == 0 and all(n in listed for n in ("report.bin", "photos", "secret")),
        listed + err,
    )

    public_id = public_id_of(public)
    named_id = urlsplit(named).path.rsplit("/", 1)[1]
    token = urlsplit(public).fragment
    other_secret = base64.urlsafe_b64encode(base64.urlsafe_b64decode(token + "=")[:16] + os.urandom(32))
    downloads = os.path.join(tmp, "downloads")
    os.makedirs(downloads)

    results = browser(
        [
            {
                "name": "public",
                "url": local(public),
                "click": "Download",
                "saveAs": os.path.join(downloads, "report.bin"),
            },
            {
                "name": "named",
                "url": local(named),
                "login": login_of("recipient"),
                # Browsed live: into the folder's trip/, then one of its files, which shows as text
                # first, with a Download button.
                "click": ["trip", "b.txt", "Download"],
                "saveAs": os.path.join(downloads, "b.txt"),
            },
            {"name": "named, signed out", "url": local(named), "waitText": "Sign in to open this share"},
            {
                "name": "named, someone else",
                "url": local(named),
                "login": login_of("stranger"),
                "waitText": "Can’t open this share",
            },
            {"name": "shared with me", "url": WEB + "/", "login": login_of("recipient"), "waitText": "photos"},
            {"name": "secret", "url": local(secret_link), "click": "Reveal secret", "waitText": "won’t be shown again"},
            {"name": "secret again", "url": local(secret_link), "waitText": "as many times as the sender allowed"},
            {"name": "cut short", "url": local(public)[:-1], "waitText": "This link is incomplete"},
            {
                "name": "wrong secret",
                "url": WEB + "/#" + other_secret.decode().rstrip("="),
                "waitText": "doesn’t lead to a share",
            },
        ]
    )
    for name, result in results.items():
        if result.get("error") or os.environ.get("E2E_DEBUG"):
            print(f"     {name}: {result.get('error')} controlled={result.get('controlled')}")
            print(f"     page: {result['text']!r}\n     console: {result['console']}")

    with open(os.path.join(downloads, "report.bin"), "rb") as f:
        got = f.read() if not results["public"].get("error") else b""
    check(
        "browser downloads the public file, byte for byte", got == content["Documents/report.bin"], f"{len(got)} bytes"
    )
    saved = os.path.join(downloads, "b.txt")
    with open(saved, "rb") if os.path.exists(saved) else open(os.devnull, "rb") as f:
        got = f.read()
    check(
        "named user browses the folder and downloads a file from it",
        got == content["Documents/photos/trip/b.txt"],
        results["named"].get("error", ""),
    )
    for name in ("named, signed out", "named, someone else", "shared with me", "cut short", "wrong secret"):
        check(f"page: {name}", not results[name].get("error"), results[name].get("text"))
    check("secret revealed", "the wifi password" in results["secret"]["text"], results["secret"].get("text"))
    check("a secret is revealed once", not results["secret again"].get("error"), results["secret again"]["text"])

    # Byte order, as sorted() gives: the database's collation would skip a leading "-".
    counts = psql(
        f"SELECT id, downloads FROM share.shares WHERE id IN ('{public_id}','{named_id}') ORDER BY id COLLATE \"C\""
    )
    expected = "\n".join(sorted([f"{public_id}|1", f"{named_id}|1"]))
    check("each download counted once", counts == expected, counts)

    # IDs are base64url, so one can start with "-".
    code, _, err = desk_cmd("share", "revoke", "--", public_id)
    check("desk share revoke", code == 0, err)
    revoked = browser([{"name": "revoked", "url": local(public), "waitText": "stopped sharing"}])["revoked"]
    check("page: a revoked link says so", not revoked.get("error"), revoked["text"])


def public_id_of(link: str) -> str:
    raw = base64.urlsafe_b64decode(urlsplit(link).fragment + "==")
    return base64.urlsafe_b64encode(raw[:16]).rstrip(b"=").decode()


def main():
    for tool in ("go", "node", "openssl"):
        if subprocess.run(["which", tool], capture_output=True).returncode:
            sys.exit(f"{tool} not found")
    for path, what in [(DESKCONN, "DESKCONN_DIR"), (os.path.join(WEB_APP, "node_modules"), "WEB_APP_DIR")]:
        if not os.path.exists(path):
            sys.exit(f"{path} not found: set {what}")

    # The daemon is the machine whose ID the OS gives (as `desk attach` registers it), and follows
    # topics named after it.
    with open("/etc/machine-id") as f:
        K["machine"]["authid"] = f.read().strip()

    build_dir = os.path.join(REPO, ".e2e-build")
    os.makedirs(build_dir, exist_ok=True)
    print("building desk and the share site…")
    desk, web = build(build_dir)
    cert, key, cert_hash = certificate(build_dir)
    site = serve_site(web, cert_hash)
    try:
        with run.stack(router_config(cert, key)) as (tmp, start, _):
            scenario(tmp, start, desk)
    finally:
        site.shutdown()
    run.finish()


if __name__ == "__main__":
    main()
