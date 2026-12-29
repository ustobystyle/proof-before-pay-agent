"""Proof Before Pay: a personal agent that only clears a bill for what actually arrived.

Runs on one Fly.io Sprite with the Python standard library. Settings (environment):
  GITHUB_REPO    owner/name of the repository holding inbox/ (required for live checks)
  GITHUB_BRANCH  default main
  CHASE_ISSUES   1 = open a GitHub issue while slips are missing, close it when they arrive
  DATA_DIR       where the agent remembers things, default ./data
  PORT           default 8080
"""
import json
import mimetypes
import os
import pathlib
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import connector
import engine

ROOT = pathlib.Path(__file__).resolve().parent
PAGES = ROOT / "docs"
FRESH_SECONDS, REFRESH_SECONDS, HISTORY = 60, 5, 50


def now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def bundled_inbox():
    return {kind: [json.loads(p.read_text()) for p in sorted((ROOT / "inbox" / kind).glob("*.json"))]
            for kind in ("orders", "bills", "slips")}


class Agent:
    def __init__(self, data_dir, repo, branch="main", chase=False):
        self.file = pathlib.Path(data_dir) / "memory.json"
        self.repo, self.branch, self.chase = repo, branch, chase
        self.lock, self.last_try, self.error = threading.Lock(), 0.0, None
        try:
            self.memory = json.loads(self.file.read_text())
        except (OSError, ValueError):
            self.memory = {"starts": 0, "history": [], "blobs": {}, "last": None, "issues": {}}
        self.memory["starts"] += 1
        self.save()

    def save(self):
        self.file.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.file.with_suffix(".tmp")
        temporary.write_text(json.dumps(self.memory))
        os.replace(temporary, self.file)

    def check(self, force=False):
        """Look at GitHub if the last look is old enough. Never raises."""
        with self.lock:
            if time.monotonic() - self.last_try < (REFRESH_SECONDS if force else FRESH_SECONDS) and self.last_try:
                return
            self.last_try = time.monotonic()
            try:
                hub = connector.GitHubInbox(self.repo, self.branch)
                seen = hub.read(self.memory["blobs"])
                self.memory["blobs"] = seen.pop("blobs")
                self.memory["last"] = {**seen, "checked_at": now()}
                self.error = None
                self.remember(engine.review(**seen["inbox"]))
                if self.chase:
                    self.chase_missing(hub, seen["inbox"])
            except (connector.ConnectorError, KeyError, TypeError) as error:
                self.error = str(error) if isinstance(error, connector.ConnectorError) else "Unexpected reply from GitHub"
            self.save()

    def remember(self, result):
        """Write a line of history only when an amount changes."""
        line = {k: result[k] for k in ("pay_cents", "hold_cents", "blocked_cents")}
        history = self.memory["history"]
        if not history or any(history[-1][k] != v for k, v in line.items()):
            history.append({"at": now(), "commit": self.memory["last"]["commit"], **line})
            del history[:-HISTORY]

    def chase_missing(self, hub, inbox):
        for bill in engine.review(**inbox)["bills"]:
            if bill["status"] in ("pay", "hold"):
                missing = bill["missing_pieces"] if bill["status"] == "hold" else []
                if missing or (self.memory["issues"].get(bill["order"]) or {}).get("open"):
                    self.memory["issues"][bill["order"]] = hub.chase(bill["order"], missing)

    def answer(self, case=None):
        with self.lock:
            last = self.memory["last"]
            inbox = last["inbox"] if last else bundled_inbox()
            result = engine.what_if(case, **inbox) if case else engine.review(**inbox)
            source = {"kind": "bundled" if not last else "remembered" if self.error else "live",
                      "repo": self.repo or None, "error": self.error,
                      **({k: last[k] for k in ("commit", "committed_at", "checked_at")} if last else {})}
            return {"case": case, "orders": inbox["orders"], **result, "source": source,
                    "issues": [] if case else [{"order": k, **v} for k, v in self.memory["issues"].items() if v],
                    "history": self.memory["history"][-8:], "starts": self.memory["starts"]}


class Handler(BaseHTTPRequestHandler):
    agent = None
    server_version, sys_version = "ProofBeforePay", ""

    def send(self, status, body, kind="application/json; charset=utf-8", cache="no-store"):
        if not isinstance(body, bytes):
            body = json.dumps(body).encode()
        self.send_response(status)
        for name, value in {"Content-Type": kind, "Content-Length": str(len(body)), "Cache-Control": cache,
                            "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer"}.items():
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_GET(self):
        url = urlparse(self.path)
        if url.path == "/healthz":
            return self.send(200, {"ok": True})
        if url.path in ("/api/review", "/api/github-evidence", "/api/state"):
            query = parse_qs(url.query)
            case = query.get("case", [None])[0]
            if case and case not in engine.CASES:
                return self.send(400, {"error": "Unknown case", "cases": engine.CASES})
            if url.path != "/api/state":
                self.agent.check(force="refresh" in query)
            answer = self.agent.answer(case)
            if url.path == "/api/github-evidence":
                answer = {"source": answer["source"], "proven_pieces": answer["proven_pieces"]}
            elif url.path == "/api/state":
                answer = {k: answer[k] for k in ("history", "starts", "issues")}
            return self.send(200, answer)
        target = (PAGES / (url.path.lstrip("/") or "index.html")).resolve()
        if PAGES in target.parents and target.is_file():
            kind = {".woff2": "font/woff2"}.get(target.suffix) or mimetypes.guess_type(target.name)[0] or "text/plain"
            cache = "public, max-age=86400" if target.suffix == ".woff2" else "no-cache"
            return self.send(200, target.read_bytes(), kind + ("; charset=utf-8" if "text" in kind else ""), cache)
        return self.send(404, {"error": "Not found"})

    do_HEAD = do_GET

    def log_message(self, *args):
        pass


def main():
    Handler.agent = Agent(os.environ.get("DATA_DIR", ROOT / "data"), os.environ.get("GITHUB_REPO", ""),
                          os.environ.get("GITHUB_BRANCH", "main"), os.environ.get("CHASE_ISSUES") == "1")
    port = int(os.environ.get("PORT", "8080"))
    print(f"Proof Before Pay on port {port}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()


if __name__ == "__main__":
    main()
