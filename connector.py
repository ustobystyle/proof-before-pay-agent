"""Reads the inbox from GitHub through the Sprites connector gateway.

No token appears in this file because the Sprite never has one: the gateway recognises the
Sprite and adds the credential on the way out. The repository is fixed by configuration, and
no visitor input ever reaches a GitHub path.
"""
import base64
import json
import os
import re
import subprocess
import urllib.error
import urllib.request

GATEWAY_LIST = os.environ.get("GATEWAY_LIST", "http://sprite.internal/v1/gateway/list")
MAX_FILES, MAX_BYTES = 300, 20_000


class ConnectorError(Exception):
    pass


def _http(url, method="GET", body=None, timeout=12):
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(url, data=data, method=method, headers={
        "Accept": "application/vnd.github+json", "User-Agent": "proof-before-pay",
        **({"Content-Type": "application/json"} if data else {})})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read() or b"null")
    except urllib.error.HTTPError as error:
        hint = {401: "the call did not come from inside a Sprite",
                403: "the connector policy does not allow this Sprite or path, or GitHub's rate limit was hit",
                404: "wrong gateway address, or the connector cannot see this repository"}.get(error.code, "")
        raise ConnectorError(f"GitHub connector answered {error.code}" + (f": {hint}" if hint else "")) from None
    except (OSError, ValueError) as error:
        raise ConnectorError(f"GitHub connector unreachable ({type(error).__name__})") from None


def find_gateway():
    """The GitHub connector's base URL for this Sprite."""
    if os.environ.get("GITHUB_GATEWAY"):
        return os.environ["GITHUB_GATEWAY"].rstrip("/")
    try:
        for item in (_http(GATEWAY_LIST, timeout=5) or {}).get("connections") or []:
            url = item.get("gateway_base_url") or ""
            if "/github/" in url + "/":
                return url.rstrip("/")
    except (ConnectorError, AttributeError):
        pass
    try:
        out = subprocess.run(["sprite-env", "connectors", "find", "github"],
                             capture_output=True, text=True, timeout=10).stdout
        found = json.loads(out)
        if found.get("match") == "connected":
            return found["connector"]["gateway_base_url"].rstrip("/")
    except (OSError, ValueError, KeyError, AttributeError, subprocess.SubprocessError):
        pass
    raise ConnectorError("No GitHub connector is available to this Sprite")


class GitHubInbox:
    def __init__(self, repo, branch="main"):
        if not re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9._-]+", repo or ""):
            raise ConnectorError("GITHUB_REPO must look like owner/name")
        self.repo, self.branch, self._base = repo, branch, None

    def call(self, path, method="GET", body=None):
        self._base = self._base or find_gateway()
        return _http(f"{self._base}/repos/{self.repo}{path}", method, body)

    def read(self, blobs):
        """Read inbox/. `blobs` maps Git hashes to files already read, so each is fetched once."""
        commit = self.call(f"/commits/{self.branch}")
        tree = self.call(f"/git/trees/{commit['commit']['tree']['sha']}?recursive=1")
        inbox, kept, fetched = {"orders": [], "bills": [], "slips": []}, {}, 0
        files = [f for f in tree["tree"] if f["type"] == "blob"
                 and re.fullmatch(r"inbox/(orders|bills|slips)/[^/]+\.json", f["path"])]
        for entry in sorted(files, key=lambda f: f["path"])[:MAX_FILES]:
            sha = entry["sha"]
            if sha in blobs:
                kept[sha] = blobs[sha]
            else:
                fetched += 1
                try:
                    raw = base64.b64decode(self.call(f"/git/blobs/{sha}")["content"])
                    kept[sha] = json.loads(raw) if len(raw) <= MAX_BYTES else None
                except (ValueError, KeyError):
                    kept[sha] = None
            if isinstance(kept[sha], dict):
                inbox[entry["path"].split("/")[1]].append(kept[sha])
        return {"inbox": inbox, "commit": commit["sha"], "committed_at": commit["commit"]["committer"]["date"],
                "blobs": kept, "fetched": fetched}

    def chase(self, order_id, missing):
        """Keep one open issue per order while slips are missing, and close it when they arrive."""
        title = f"Order {order_id}: delivery slips missing"
        found = [i for i in self.call("/issues?state=open&per_page=100")
                 if i.get("title") == title and "pull_request" not in i]
        if missing:
            body = ("I can't clear payment for these pieces until each one has a delivery slip in "
                    f"`inbox/slips/`: {', '.join(map(str, missing))}.\n\nI'll close this issue myself "
                    "when they are all in.\n\nOpened by Proof Before Pay through a Sprites connector.")
            if not found:
                found = [self.call("/issues", "POST", {"title": title, "body": body})]
            elif found[0].get("body") != body:
                self.call(f"/issues/{found[0]['number']}", "PATCH", {"body": body})
            return {"number": found[0]["number"], "url": found[0]["html_url"], "open": True}
        for issue in found:
            self.call(f"/issues/{issue['number']}/comments", "POST",
                      {"body": "All slips are in. Payment is cleared, so I'm closing this."})
            self.call(f"/issues/{issue['number']}", "PATCH", {"state": "closed"})
        return {"number": found[0]["number"], "url": found[0]["html_url"], "open": False} if found else None
