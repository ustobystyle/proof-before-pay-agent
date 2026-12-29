import base64
import json
import os
import pathlib
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import app  # noqa: E402
import engine  # noqa: E402

INBOX = app.bundled_inbox()


class Gateway(BaseHTTPRequestHandler):
    """Stands in for the Sprites gateway and GitHub. Fails any call that carries a credential."""
    files, issues, calls, down = {}, [], [], False

    def reply(self):
        cls, path = Gateway, self.path
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length)) if length else None
        cls.calls.append((self.command, path))
        base = "/v1/gateway/github/conn_1/repos/me/demo"
        out, status = {"message": "Not Found"}, 404
        if cls.down or self.headers.get("Authorization"):
            status = 403
        elif path == "/v1/gateway/list":
            status, out = 200, {"connections": [{"gateway_base_url": f"http://127.0.0.1:{self.server.server_port}/v1/gateway/github/conn_1"}]}
        elif path == base + "/commits/main":
            status, out = 200, {"sha": f"{len(cls.files):040d}", "commit": {"tree": {"sha": "t"}, "committer": {"date": "2026-12-30T00:00:00Z"}}}
        elif path.startswith(base + "/git/trees/t"):
            status, out = 200, {"tree": [{"type": "blob", "path": p, "sha": "sha-" + p.replace("/", "_")} for p in cls.files]}
        elif path.startswith(base + "/git/blobs/"):
            data = {"sha-" + p.replace("/", "_"): v for p, v in cls.files.items()}[path.rsplit("/", 1)[1]]
            status, out = 200, {"content": base64.b64encode(data.encode()).decode()}
        elif path.startswith(base + "/issues?"):
            status, out = 200, [i for i in cls.issues if i["state"] == "open"]
        elif path == base + "/issues":
            out = {**body, "number": len(cls.issues) + 1, "state": "open", "html_url": "https://github.com/me/demo/issues/1"}
            cls.issues.append(out)
            status = 201
        elif path.startswith(base + "/issues/"):
            status, out = 200, {}
            if self.command == "PATCH":
                cls.issues[int(path.split("/")[-1]) - 1].update(body)
        data = json.dumps(out).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = do_POST = do_PATCH = reply

    def log_message(self, *args):
        pass


def bundled_files():
    return {str(p.relative_to(ROOT)): p.read_text() for p in (ROOT / "inbox").rglob("*.json")}


class Rules(unittest.TestCase):
    def amounts(self, result):
        return result["pay_cents"], result["hold_cents"], result["blocked_cents"]

    def test_eight_of_ten(self):
        result = engine.review(**INBOX)
        self.assertEqual(self.amounts(result), (16000, 4000, 0))
        self.assertEqual(result["bills"][0]["missing_pieces"], [9, 10])

    def test_what_ifs(self):
        self.assertEqual(self.amounts(engine.what_if("delivered", **INBOX)), (20000, 0, 0))
        self.assertEqual(self.amounts(engine.what_if("twice", **INBOX)), (16000, 4000, 0))
        self.assertEqual(self.amounts(engine.what_if("fruitcake", **INBOX)), (16000, 4000, 6000))
        self.assertEqual(self.amounts(engine.review(**INBOX)), (16000, 4000, 0))

    def test_repeated_and_foreign_slips_add_nothing(self):
        extra = [{"order": "1042", "piece": 1}, {"order": "1042", "piece": 11}, {"order": "9", "piece": 9},
                 {"order": "1042", "piece": True}, {"order": "1042", "piece": "9"}, None]
        self.assertEqual(engine.review(INBOX["orders"], INBOX["bills"], INBOX["slips"] + extra)["pay_cents"], 16000)

    def test_two_bills_cannot_claim_the_same_sweaters(self):
        second = {**INBOX["bills"][0], "bill": "7782"}
        self.assertEqual(engine.review(INBOX["orders"], INBOX["bills"] + [second], INBOX["slips"])["pay_cents"], 16000)

    def test_raised_price_and_bad_bill(self):
        raised = {**INBOX["bills"][0], "unit_cents": 2500}
        self.assertEqual(self.amounts(engine.review(INBOX["orders"], [raised], INBOX["slips"])), (0, 25000, 0))
        for bad in ({**raised, "quantity": -1}, {**raised, "quantity": 1.5}, {**raised, "bill": None}, {}):
            self.assertEqual(engine.review(INBOX["orders"], [bad], INBOX["slips"])["pay_cents"], 0)


class Live(unittest.TestCase):
    def setUp(self):
        self.gateway = ThreadingHTTPServer(("127.0.0.1", 0), Gateway)
        threading.Thread(target=self.gateway.serve_forever, daemon=True).start()
        app.connector.GATEWAY_LIST = f"http://127.0.0.1:{self.gateway.server_port}/v1/gateway/list"
        Gateway.files, Gateway.issues, Gateway.calls, Gateway.down = bundled_files(), [], [], False
        self.dir = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.gateway.shutdown()
        self.gateway.server_close()
        self.dir.cleanup()

    def agent(self, chase=True):
        return app.Agent(self.dir.name, "me/demo", chase=chase)

    def again(self, agent):
        agent.last_try = 0
        agent.check()
        return agent.answer()

    def deliver(self):
        for n in (9, 10):
            Gateway.files[f"inbox/slips/1042-{n:02d}.json"] = json.dumps({"order": "1042", "piece": n})

    def test_new_slips_raise_the_amount_and_memory_survives(self):
        first = self.again(self.agent())
        self.assertEqual((first["pay_cents"], first["source"]["kind"]), (16000, "live"))
        self.deliver()
        restarted = self.agent()
        Gateway.calls.clear()
        second = self.again(restarted)
        self.assertEqual((second["pay_cents"], second["starts"], len(second["history"])), (20000, 2, 2))
        self.assertEqual(sum("/git/blobs/" in p for _, p in Gateway.calls), 2, "only new slips are fetched")

    def test_one_issue_opened_then_closed(self):
        agent = self.agent()
        self.again(agent), self.again(agent)
        self.assertEqual([i["state"] for i in Gateway.issues], ["open"])
        self.deliver()
        self.assertFalse(self.again(agent)["issues"][0]["open"])
        self.assertEqual([i["state"] for i in Gateway.issues], ["closed"])

    def test_no_writes_unless_asked(self):
        self.again(self.agent(chase=False))
        self.assertEqual({m for m, _ in Gateway.calls}, {"GET"})

    def test_outage_is_admitted(self):
        Gateway.down = True
        os.environ["PATH"], path = "", os.environ["PATH"]
        try:
            answer = self.again(self.agent())
        finally:
            os.environ["PATH"] = path
        self.assertEqual((answer["source"]["kind"], answer["pay_cents"]), ("bundled", 16000))
        self.assertTrue(answer["source"]["error"])
        Gateway.down = False
        agent = self.agent()
        self.again(agent)
        Gateway.down = True
        self.assertEqual(self.again(agent)["source"]["kind"], "remembered")

    def test_web(self):
        app.Handler.agent = self.agent()
        web = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        threading.Thread(target=web.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{web.server_port}"
        try:
            for path in ("/", "/recorded.json", "/healthz", "/api/state", "/api/github-evidence", "/fonts/karla.woff2"):
                self.assertEqual(urllib.request.urlopen(url + path).status, 200, path)
            answer = json.load(urllib.request.urlopen(url + "/api/review?case=fruitcake"))
            self.assertEqual(answer["blocked_cents"], 6000)
            self.assertNotIn("blobs", answer)
            for path, status in (("/../app.py", 404), ("/%2e%2e/app.py", 404), ("/api/review?case=x", 400)):
                with self.assertRaises(urllib.error.HTTPError) as caught:
                    urllib.request.urlopen(url + path)
                self.assertEqual(caught.exception.code, status)
                caught.exception.close()
        finally:
            web.shutdown()
            web.server_close()


class Mirror(unittest.TestCase):
    def test_recorded_copy_matches_the_rules(self):
        saved = json.loads((ROOT / "docs" / "recorded.json").read_text())
        for case, answer in saved.items():
            fresh = engine.review(**INBOX) if case == "now" else engine.what_if(case, **INBOX)
            self.assertEqual({k: answer[k] for k in fresh}, json.loads(json.dumps(fresh)))


if __name__ == "__main__":
    unittest.main()
