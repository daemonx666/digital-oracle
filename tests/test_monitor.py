import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import HTTPError

from digital_oracle.dashboard import ownership
from digital_oracle.monitor import Analyst, Worker, collect, summary
from digital_oracle.monitor_store import Store, validate_symbol
from digital_oracle.cards import make_card
from digital_oracle.snapshots import SnapshotResult


def payload(price=10, stale=False, unit="USD"):
    result = SnapshotResult("gold", "Gold", "what?", "2026-01-01")
    if price is not None:
        c = make_card("price", "Mock", "Price", price, unit, "2026-01-01")
        result.cards.append(c)
    data = result.to_dict()
    if data["cards"]:
        data["cards"][0]["stale"] = stale
    return data


class MonitorTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.path = Path(root.name) / "db.sqlite3"
        self.s = Store(self.path)

    def job(self, key="gold"):
        return next(j for j in self.s.state()["jobs"] if j["key"] == key)

    def test_lock(self):
        with ownership(self.path), self.assertRaises(ValueError), ownership(self.path):
            self.fail("two owners")

    def test_scheduler(self):
        self.assertEqual(len(self.s.state()["jobs"]), 8)
        self.assertIsNone(self.s.claim(10**10))
        with patch("digital_oracle.monitor_store.time.time", return_value=100):
            self.s.change("schedule", dict(key="gold", enabled=True, minutes=5))
            self.assertEqual(self.s.claim(100), "gold")
            self.s.change("collect", dict(key="gold"))
            self.assertIsNone(self.s.claim(200))
            self.s.save("gold", payload(), "abc")
            self.assertIsNone(self.s.claim(399))
            self.assertEqual(self.s.claim(400), "gold")
            self.s = Store(self.path)
            self.assertEqual(self.s.claim(401), "gold")
            self.s.change("schedule", dict(key="gold", enabled=False, minutes=5))
            self.s.save("gold", payload(), "abc")
            self.assertIsNone(self.s.claim(99999))

    def test_alert_transitions_and_history(self):
        self.s.save("gold", payload(), "")
        self.s.change("rule", dict(key="gold", metric="price", op="gte", threshold=15))
        for data in [payload(15), payload(16), payload(11, True), payload(None), payload(13, unit="EUR")]:
            self.s.save("gold", data, "")
        state = self.s.state()
        self.assertEqual(len(state["events"]), 1)
        self.assertEqual(state["rules"][0]["active"], 1)
        run, status = self.s.save("gold", payload(12), "done")
        self.assertEqual(status, "ok")
        self.assertEqual([e["active"] for e in self.s.state()["events"]], [0, 1])
        self.assertEqual(self.s.detail(run)["summary"], "done")
        self.assertEqual(len(self.s.history("gold", run)), 6)
        self.assertEqual(len(self.s.samples("gold", "price", run)), 6)
        self.s.change("toggle", dict(key="gold", id=1, enabled=False))
        self.s.save("gold", payload(100), "")
        self.assertEqual(len(self.s.state()["events"]), 2)

    def test_invalid_settings(self):
        for bad in ("", "测试", "1234", "ABC/US", 0):
            with self.assertRaises(ValueError):
                validate_symbol(bad)
        self.assertEqual(validate_symbol("brk.b"), "BRK-B")
        self.s.save("gold", payload(), "")
        for bad in (float("nan"), float("inf"), True, "bad"):
            with self.assertRaises(ValueError):
                self.s.change("rule", dict(key="gold", metric="price", op="lte", threshold=bad))
        for bad in (0, 5.5, 10081, False):
            with self.assertRaises(ValueError):
                self.s.change("schedule", dict(key="gold", enabled=True, minutes=bad))

    def test_watch_and_history_recovery(self):
        self.s.change("watch", dict(symbol="nvda"))
        self.s.change("watch", dict(symbol="NVDA"))
        self.assertEqual(len(self.s.state()["jobs"]), 9)
        key = self.s.claim(1)
        self.assertEqual(key, "stock:NVDA")
        run, _ = self.s.save(key, payload(), "")
        self.s.change("hide", dict(key=key))
        self.assertEqual(len(self.s.state()["jobs"]), 8)
        self.s.change("watch", dict(symbol="nvda"))
        self.assertEqual(self.job(key)["last_run"], run)

    def test_stock(self):
        bars = [SimpleNamespace(date=f"2026-01-{i:02}", close=i) for i in range(1, 22)]
        with patch("digital_oracle.monitor.EastmoneyProvider") as provider:
            provider.return_value.get_history.return_value = SimpleNamespace(name="A", bars=bars)
            data = collect("stock:600519")
        self.assertEqual([c["id"] for c in data["cards"]], ["price","daily_pct","ma5","ma20"])
        self.assertEqual(data["cards"][-1]["latest"], 11.5)
        self.assertEqual(len(data["prices"]), 21)

    def test_failure_and_ai(self):
        ai = SimpleNamespace(auto=True, model="stub", generate=lambda data:"解读")
        worker = Worker(self.s, ai)
        self.s.change("collect", dict(key="gold"))
        with patch("digital_oracle.monitor.collect", side_effect=ValueError("offline")):
            self.assertTrue(worker.tick())
        self.assertEqual(self.job()["status"], "failed")
        self.assertFalse(worker.analyze())
        self.s.change("collect", dict(key="gold"))
        with patch("digital_oracle.monitor.collect", return_value=payload()):
            self.assertTrue(worker.tick())
        self.assertTrue(worker.analyze())
        self.assertEqual(self.s.detail(self.job()["last_run"])["analysis"], "解读")
        self.assertFalse(worker.analyze())
        self.assertIn("有效指标", summary(payload()))

    def test_model_protocol(self):
        config = dict(ORACLE_AI_URL="http://127.0.0.1:11434/v1/chat/completions",
                      ORACLE_AI_MODEL="demo", ORACLE_AI_KEY="sentinel")
        with patch.dict(os.environ, config, clear=True):
            ai = Analyst()
        with patch("digital_oracle.monitor.build_opener") as opener:
            send = opener.return_value.open
            send.return_value = io.BytesIO(json.dumps({"choices":[{"message":{"content":"done"}}]}).encode())
            self.assertEqual(ai.generate(payload()), "done")
            request = send.call_args.args[0]
            self.assertNotIn(b"sentinel", request.data)
            self.assertEqual(request.get_header("Authorization"), "Bearer sentinel")
            send.side_effect = HTTPError("private", 429, "sentinel", {}, None)
            with self.assertRaisesRegex(ValueError, "^模型接口 HTTP 429$"):
                ai.generate(payload())
        config["ORACLE_AI_URL"] = "http://example.com/v1/chat/completions"
        with patch.dict(os.environ, config, clear=True), self.assertRaises(ValueError):
            Analyst()

    def test_analysis_retry_and_restart(self):
        run, _ = self.s.save("gold", payload(), "summary")
        params = dict(key="gold", run=run)
        self.s.change("analyze", params)
        with self.assertRaises(ValueError):
            self.s.change("analyze", params)
        self.assertEqual(self.s.claim_ai(), run)
        self.s = Store(self.path)
        self.assertEqual(self.s.detail(run)["ai_state"], "error")
        self.s.change("analyze", params)
        worker = Worker(self.s, SimpleNamespace(model="test", generate=lambda d: 1/0))
        with self.assertLogs("digital_oracle.monitor", "WARNING"):
            self.assertTrue(worker.analyze())
        self.assertEqual(self.s.detail(run)["ai_error"], "ZeroDivisionError")
        self.s.change("analyze", params)
        worker.analyst.generate = lambda d: "ok"
        worker.analyze()
        self.assertEqual(self.s.detail(run)["ai_state"], "done")
        self.assertIsNone(self.s.detail(run)["ai_error"])

    def test_history_pagination(self):
        for index in range(51):
            self.s.save("gold", payload(index), "test")
        page1 = self.s.history("gold", 1000)
        page2 = self.s.history("gold", page1[-1]["id"])
        self.assertEqual([r["id"] for r in page1 + page2], list(range(51, 0, -1)))
        self.assertEqual(self.s.samples("gold", "price", 2)[-1]["value"], 1)

    def test_http_routes(self):
        from email.message import Message
        from digital_oracle.dashboard import Handler

        handler = object.__new__(Handler)
        handler.server = SimpleNamespace(worker=Worker(self.s, SimpleNamespace(enabled=False, auto=False)),
                                         server_port=8765)
        self.addCleanup(lambda: setattr(handler, "server", None))
        def request(path, body=None, origin="http://127.0.0.1:8765", host="127.0.0.1:8765"):
            handler.headers = headers = Message()
            headers["Host"] = host
            if origin:
                headers["Origin"] = origin
            handler.path = path
            handler.command = "GET" if body is None else "POST"
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
            headers["Content-Length"] = str(len(data))
            handler.rfile = io.BytesIO(data)
            handler.send = lambda value, status=200, mime=None: (status, value)
            return handler.handle_api()

        self.assertEqual(request("/api/state", host="example.com")[0], 403)
        self.assertEqual(request("/api/watch", {"symbol":"NVDA"}, origin=None)[0], 403)
        self.assertEqual(request("/api/watch", {"symbol":"NVDA"}, origin="https://example.com")[0], 403)
        self.assertEqual(request("/api/watch", {"symbol":"NVDA"}), (200, {"key":"stock:NVDA"}))
        self.assertEqual(len(request("/api/state")[1]["jobs"]), 9)
        self.assertEqual(request("/bad")[0], 404)
        for path in ("/", "/app.js", "/style.css"):
            self.assertGreater(len(request(path)[1]), 500)
        run, _ = self.s.save("gold", payload(), "summary")
        self.assertEqual(request(f"/api/run?id={run}")[1]["summary"], "summary")
        self.assertEqual(request("/api/history?key=gold")[1][0]["id"], run)
        self.assertEqual(request(f"/api/samples?key=gold&metric=price&until={run}")[1][0]["value"], 10)
