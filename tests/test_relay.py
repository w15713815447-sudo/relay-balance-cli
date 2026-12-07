#!/usr/bin/env python3
"""Tests for relay.py -- stdlib unittest only, no third-party deps.

Run:  python -m unittest discover -s tests -v
"""

import contextlib
import datetime
import io
import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import relay
from relay import RelayError

TODAY = datetime.date.today().isoformat()

USAGE_BODY = {
    "balance": 42.0,
    "unit": "USD",
    "isValid": True,
    "daily_usage": [
        {"date": TODAY, "requests": 12, "actual_cost": 0.12345678,
         "total_tokens": 54321},
    ],
    "model_stats": [
        {"model": "gpt-6-luna", "requests": 12, "actual_cost": 0.12345678},
    ],
}

MODELS_BODY = {"data": [{"id": "gpt-6-luna"}, {"id": "cn:deepseek-v4-flash"}]}


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send_json(self, code, body):
        payload = json.dumps(body).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        if self.path == "/v1/usage":
            self._send_json(200, USAGE_BODY)
        elif self.path == "/v1/models":
            self._send_json(200, MODELS_BODY)
        elif self.path == "/v1/usage-401":
            self._send_json(401, {"error": "unauthorized"})
        elif self.path == "/v1/usage-404":
            self._send_json(404, {"error": "not found"})
        elif self.path == "/v1/badjson":
            payload = b"{not json"
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
        elif self.path == "/redirect":
            self.send_response(302)
            self.send_header("Location", "/v1/usage")
            self.end_headers()
        else:
            self._send_json(404, {"error": "unknown path"})


def setUpModule():
    global _SERVER, BASE
    _SERVER = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    BASE = "http://127.0.0.1:%d" % _SERVER.server_address[1]
    threading.Thread(target=_SERVER.serve_forever, daemon=True).start()


def tearDownModule():
    _SERVER.shutdown()
    _SERVER.server_close()


def run_cli(argv, env=None):
    """Run relay.main() capturing stdout/stderr, return (code, out, err)."""
    with mock.patch.dict(os.environ, env or {}, clear=False):
        buf = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(err):
            code = relay.main(argv)
    return code, buf.getvalue(), err.getvalue()


class TestTodayEntry(unittest.TestCase):
    def test_daily_usage_list_picks_today(self):
        data = {"daily_usage": [
            {"date": "2000-01-01", "requests": 1},
            {"date": TODAY, "requests": 12},
        ]}
        self.assertEqual(relay.today_entry(data)["requests"], 12)

    def test_daily_usage_single_day_fallback(self):
        data = {"daily_usage": [{"date": "2000-01-01", "requests": 7}]}
        self.assertEqual(relay.today_entry(data)["requests"], 7)

    def test_usage_today_nested(self):
        data = {"usage": {"today": {"requests": 5, "cost": 0.1}}}
        self.assertEqual(relay.today_entry(data)["requests"], 5)

    def test_usage_flat(self):
        data = {"usage": {"requests": 3, "cost": 0.02}}
        self.assertEqual(relay.today_entry(data)["requests"], 3)

    def test_empty(self):
        self.assertEqual(relay.today_entry({}), {})


class TestSummarize(unittest.TestCase):
    def test_usage_summary(self):
        summary = relay.summarize_usage(USAGE_BODY)
        self.assertEqual(summary["balance"], 42.0)
        self.assertEqual(summary["remaining"], 42.0)
        self.assertEqual(summary["today"]["requests"], 12)
        self.assertEqual(summary["today"]["total_tokens"], 54321)
        self.assertEqual(summary["models"][0]["model"], "gpt-6-luna")

    def test_tokens_fall_back_to_input_plus_output(self):
        data = {"balance": 1.0,
                "daily_usage": [{"date": TODAY, "input_tokens": 100,
                                 "output_tokens": 50}]}
        self.assertEqual(
            relay.summarize_usage(data)["today"]["total_tokens"], 150)

    def test_remaining_falls_back_to_balance(self):
        data = {"balance": 9.5, "usage": {"requests": 0}}
        summary = relay.summarize_usage(data)
        self.assertEqual(summary["remaining"], 9.5)

    def test_models_list(self):
        self.assertEqual(relay.summarize_models(MODELS_BODY),
                         ["gpt-6-luna", "cn:deepseek-v4-flash"])

    def test_models_dict_shape(self):
        self.assertEqual(relay.summarize_models({"data": {"a": {}, "b": {}}}),
                         ["a", "b"])

    def test_models_empty(self):
        self.assertEqual(relay.summarize_models({}), [])


class TestYaml(unittest.TestCase):
    def _write(self, text):
        tmp = tempfile.NamedTemporaryFile("w", suffix=".yaml",
                                          delete=False, encoding="utf-8")
        tmp.write(text)
        tmp.close()
        self.addCleanup(os.unlink, tmp.name)
        return tmp.name

    def test_valid_config(self):
        path = self._write(
            "# comment line\n"
            "stations:\n"
            "  - name: tf-gpt\n"
            "    base_url: https://relay.example.com\n"
            "    key_env: TF_KEY\n"
            "  - name: 'relay-sol'\n"
            "    base_url: https://relay2.example.com\n"
            "    key_env: XC_KEY\n")
        stations = relay.parse_stations_yaml(path)
        self.assertEqual(len(stations), 2)
        self.assertEqual(stations[0]["name"], "tf-gpt")
        self.assertEqual(stations[1]["name"], "relay-sol")

    def test_missing_field(self):
        path = self._write(
            "stations:\n"
            "  - name: tf-gpt\n"
            "    base_url: https://relay.example.com\n")
        with self.assertRaises(RelayError):
            relay.parse_stations_yaml(path)

    def test_bad_top_level(self):
        path = self._write("other:\n  - name: x\n")
        with self.assertRaises(RelayError):
            relay.parse_stations_yaml(path)

    def test_empty_stations(self):
        path = self._write("stations: []\n")
        with self.assertRaises(RelayError):
            relay.parse_stations_yaml(path)

    def test_missing_file(self):
        with self.assertRaises(RelayError):
            relay.parse_stations_yaml("/nonexistent/stations.yaml")


class TestFetchJson(unittest.TestCase):
    def test_usage_ok(self):
        data = relay.fetch_json(BASE, "sk-test", "/v1/usage")
        self.assertEqual(data["balance"], 42.0)

    def test_models_ok(self):
        data = relay.fetch_json(BASE, "sk-test", "/v1/models")
        self.assertEqual(len(data["data"]), 2)

    def test_401_message(self):
        with self.assertRaises(RelayError) as ctx:
            relay.fetch_json(BASE, "sk-bad", "/v1/usage-401")
        self.assertIn("401", str(ctx.exception))

    def test_404_message(self):
        with self.assertRaises(RelayError) as ctx:
            relay.fetch_json(BASE, "sk-test", "/v1/usage-404")
        self.assertIn("404", str(ctx.exception))

    def test_bad_json(self):
        with self.assertRaises(RelayError):
            relay.fetch_json(BASE, "sk-test", "/v1/badjson")

    def test_redirect_refused(self):
        with self.assertRaises(RelayError) as ctx:
            relay.fetch_json(BASE, "sk-test", "/redirect")
        self.assertIn("redirect refused", str(ctx.exception))

    def test_unreachable_host(self):
        with self.assertRaises(RelayError):
            relay.fetch_json("http://127.0.0.1:1", "sk-test", "/v1/usage",
                             timeout=2)


class TestCli(unittest.TestCase):
    def test_usage_text_output(self):
        code, out, err = run_cli(
            ["usage", "--base-url", BASE, "--key", "sk-test"])
        self.assertEqual(code, 0)
        self.assertIn("balance: 42.0 USD", out)
        self.assertIn("requests: 12", out)
        self.assertIn("gpt-6-luna", out)

    def test_usage_json_output(self):
        code, out, err = run_cli(
            ["usage", "--base-url", BASE, "--key", "sk-test", "--json"])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["balance"], 42.0)
        self.assertEqual(data["today"]["requests"], 12)

    def test_models_output(self):
        code, out, err = run_cli(
            ["models", "--base-url", BASE, "--key", "sk-test"])
        self.assertEqual(code, 0)
        self.assertIn("gpt-6-luna", out)
        self.assertIn("cn:deepseek-v4-flash", out)

    def test_key_from_env(self):
        code, out, err = run_cli(
            ["usage", "--base-url", BASE],
            env={"RELAY_API_KEY": "sk-test"})
        self.assertEqual(code, 0)
        self.assertIn("balance: 42.0 USD", out)

    def test_missing_key_exits_2(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            buf = io.StringIO()
            err = io.StringIO()
            with contextlib.redirect_stdout(buf), \
                    contextlib.redirect_stderr(err):
                code = relay.main(["usage", "--base-url", BASE])
        self.assertEqual(code, 2)
        self.assertIn("error:", err.getvalue())

    def test_missing_base_url_exits_2(self):
        code, out, err = run_cli(["usage", "--key", "sk-test"])
        self.assertEqual(code, 2)

    def test_config_batch_mode(self):
        tmp = tempfile.NamedTemporaryFile("w", suffix=".yaml",
                                          delete=False, encoding="utf-8")
        tmp.write("stations:\n"
                  "  - name: mock-a\n"
                  "    base_url: %s\n"
                  "    key_env: MOCK_A_KEY\n"
                  "  - name: mock-b\n"
                  "    base_url: %s\n"
                  "    key_env: MOCK_B_KEY\n" % (BASE, BASE))
        tmp.close()
        self.addCleanup(os.unlink, tmp.name)
        code, out, err = run_cli(
            ["usage", "--config", tmp.name],
            env={"MOCK_A_KEY": "sk-a", "MOCK_B_KEY": "sk-b"})
        self.assertEqual(code, 0)
        self.assertIn("== mock-a ==", out)
        self.assertIn("== mock-b ==", out)

    def test_config_missing_env_key_exits_2(self):
        tmp = tempfile.NamedTemporaryFile("w", suffix=".yaml",
                                          delete=False, encoding="utf-8")
        tmp.write("stations:\n"
                  "  - name: mock-a\n"
                  "    base_url: %s\n"
                  "    key_env: MOCK_MISSING_KEY\n" % BASE)
        tmp.close()
        self.addCleanup(os.unlink, tmp.name)
        with mock.patch.dict(os.environ, {}, clear=True):
            buf = io.StringIO()
            err = io.StringIO()
            with contextlib.redirect_stdout(buf), \
                    contextlib.redirect_stderr(err):
                code = relay.main(["usage", "--config", tmp.name])
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
