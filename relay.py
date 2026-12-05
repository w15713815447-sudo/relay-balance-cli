#!/usr/bin/env python3
"""relay.py -- check balance and usage of OpenAI-compatible LLM relay stations.

Many relay stations (TokenFuture, Xingchi API, and other sub2api-based
stations) expose their quota through the OpenAI-compatible endpoint
``GET /v1/usage``. This tool calls that endpoint with your API key and
prints the shared wallet balance plus today's usage. ``models`` calls
``GET /v1/models`` to list the models your key can use.

Standard library only -- no third-party dependencies. Python 3.8+.

Usage:
    # Single station, key on the command line
    python relay.py usage --base-url https://tokenfuture.si --key sk-xxxx
    python relay.py models --base-url https://tokenfuture.si --key sk-xxxx

    # Key from an environment variable (preferred -- keeps keys out of
    # your shell history)
    export RELAY_API_KEY=sk-xxxx
    python relay.py usage --base-url https://tokenfuture.si

    # Batch mode: check every station in a config file
    python relay.py usage --config stations.yaml
    python relay.py usage --config stations.yaml --json

    # Machine-readable output
    python relay.py usage --base-url https://tokenfuture.si --json

Config file format (stations.yaml) -- keys are NEVER written in the file,
only the name of the environment variable that holds each key:

    stations:
      - name: tokenfuture-gpt
        base_url: https://tokenfuture.si
        key_env: TOKENFUTURE_GPT_KEY
      - name: xingchi-sol
        base_url: https://api.xingchiapi.com
        key_env: XINGCHI_SOL_KEY

Then run: ``export TOKENFUTURE_GPT_KEY=sk-... XINGCHI_SOL_KEY=sk-...``
"""

import argparse
import datetime
import json
import os
import sys
import urllib.error
import urllib.request

VERSION = "0.1.0"
DEFAULT_TIMEOUT = 30


class RelayError(Exception):
    """A user-facing error (bad arguments, HTTP failure, bad response)."""


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse redirects: an authenticated request must never leak the
    API key to another host."""

    def redirect_request(self, *args):
        raise RelayError("redirect refused, verify the base URL")


def fetch_json(base_url, key, path, timeout=DEFAULT_TIMEOUT):
    """GET <base_url><path> with a Bearer key, return the parsed JSON."""
    url = base_url.rstrip("/") + path
    request = urllib.request.Request(url)
    request.add_header("Authorization", "Bearer " + key)
    request.add_header("Accept", "application/json")
    try:
        with urllib.request.build_opener(NoRedirect()).open(
            request, timeout=timeout
        ) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:300]
        if exc.code == 401:
            raise RelayError(
                "HTTP 401: key rejected, check the API key for %s" % base_url
            ) from exc
        if exc.code == 404:
            raise RelayError(
                "HTTP 404: %s not offered by this station" % path
            ) from exc
        raise RelayError("HTTP %d from %s: %s" % (exc.code, url, detail)) from exc
    except urllib.error.URLError as exc:
        raise RelayError("cannot reach %s: %s" % (url, exc.reason)) from exc
    except RelayError:
        raise
    except Exception as exc:  # malformed JSON, redirect refusal, timeouts
        raise RelayError("failed to read %s: %s" % (url, exc)) from exc


def today_entry(data):
    """Pick today's usage record out of a /v1/usage response.

    Stations differ slightly in shape. Known forms:
      {"daily_usage": [{"date": "2026-12-06", "requests": N, ...}, ...]}
      {"usage": {"today": {"requests": N, "cost": ..., "total_tokens": ...}}}
      {"usage": {"requests": N, "cost": ..., "total_tokens": ...}}
    Returns a dict (possibly empty) for today.
    """
    today = datetime.date.today().isoformat()

    daily = data.get("daily_usage")
    if isinstance(daily, list):
        for entry in daily:
            if isinstance(entry, dict) and str(entry.get("date")) == today:
                return entry
        if daily and isinstance(daily[0], dict):
            return daily[0]  # only one day reported -- use it
        return {}

    usage = data.get("usage")
    if isinstance(usage, dict):
        nested = usage.get("today")
        if isinstance(nested, dict):
            return nested
        return usage
    return {}


def model_stats(data):
    """Model breakdown from a /v1/usage response (list of dicts)."""
    stats = data.get("model_stats")
    if isinstance(stats, list):
        return [s for s in stats if isinstance(s, dict)]
    return []


def summarize_usage(data):
    """Normalize a /v1/usage response into a stable dict."""
    entry = today_entry(data)
    total_tokens = entry.get("total_tokens")
    if total_tokens is None:
        total_tokens = (entry.get("input_tokens") or 0) + (
            entry.get("output_tokens") or 0
        )
    return {
        "balance": data.get("balance"),
        "remaining": data.get("remaining", data.get("balance")),
        "unit": data.get("unit", "USD"),
        "is_valid": data.get("isValid"),
        "today": {
            "date": entry.get("date"),
            "requests": entry.get("requests", 0),
            "cost": entry.get("actual_cost", entry.get("cost", 0)),
            "total_tokens": total_tokens,
        },
        "models": [
            {
                "model": s.get("model"),
                "requests": s.get("requests", 0),
                "cost": s.get("actual_cost", s.get("cost", 0)),
            }
            for s in model_stats(data)
        ],
    }


def summarize_models(data):
    """Normalize a /v1/models response into a list of model ids."""
    models = data.get("data")
    if isinstance(models, list):
        return [m.get("id") for m in models if isinstance(m, dict)]
    if isinstance(models, dict):
        return list(models.keys())
    return []


def print_usage(name, summary, as_json):
    if as_json:
        print(json.dumps({"station": name, **summary}, ensure_ascii=False))
        return
    print("== %s ==" % name)
    balance = summary["balance"]
    if balance is None:
        print("balance: (not reported)")
    else:
        print("balance: %s %s" % (balance, summary["unit"]))
    if summary["is_valid"] is not None:
        print("key valid: %s" % summary["is_valid"])
    t = summary["today"]
    date = t["date"] or datetime.date.today().isoformat()
    print("today (%s):" % date)
    print("  requests: %s" % t["requests"])
    print("  cost: %s %s" % (t["cost"], summary["unit"]))
    print("  tokens: %s" % t["total_tokens"])
    if summary["models"]:
        print("models today:")
        for m in summary["models"]:
            print("  %s: %s requests, %s %s" % (
                m["model"], m["requests"], m["cost"], summary["unit"]))


def print_models(name, model_ids, as_json):
    if as_json:
        print(json.dumps({"station": name, "models": model_ids},
                         ensure_ascii=False))
        return
    print("== %s ==" % name)
    if not model_ids:
        print("(no models reported)")
    for model_id in model_ids:
        print("- %s" % model_id)


# --- minimal YAML reader for stations.yaml -------------------------------
# Only the documented shape is supported:
#
#   stations:
#     - name: tokenfuture-gpt
#       base_url: https://tokenfuture.si
#       key_env: TOKENFUTURE_GPT_KEY
#
# Values are plain scalars (no quotes handling beyond stripping matching
# single/double quotes, no nested maps, no anchors). Anything else raises
# RelayError with a clear message instead of silently misreading.

def _yaml_scalar(text):
    text = text.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        return text[1:-1]
    return text


def parse_stations_yaml(path):
    try:
        with open(path, encoding="utf-8") as handle:
            lines = handle.read().splitlines()
    except OSError as exc:
        raise RelayError("cannot read config %s: %s" % (path, exc)) from exc

    stations = []
    current = None
    seen_top = False
    for lineno, raw in enumerate(lines, 1):
        line = raw.split("#", 1)[0].rstrip()
        if not line.strip():
            continue
        stripped = line.lstrip()
        indent = len(line) - len(stripped)
        if indent == 0:
            if stripped.startswith("stations:"):
                seen_top = True
                continue
            raise RelayError(
                "%s:%d: expected 'stations:' at top level" % (path, lineno))
        if stripped.startswith("- "):
            if not seen_top:
                raise RelayError(
                    "%s:%d: station list before 'stations:'" % (path, lineno))
            current = {}
            stations.append(current)
            stripped = stripped[2:].strip()
            if not stripped:
                continue
        if current is None:
            raise RelayError(
                "%s:%d: unexpected line outside a station entry"
                % (path, lineno))
        if ":" not in stripped:
            raise RelayError(
                "%s:%d: expected 'key: value'" % (path, lineno))
        key, value = stripped.split(":", 1)
        current[key.strip()] = _yaml_scalar(value)

    for station in stations:
        for field in ("name", "base_url", "key_env"):
            if not station.get(field):
                raise RelayError(
                    "%s: station %r is missing '%s'"
                    % (path, station.get("name"), field))
    if not stations:
        raise RelayError("%s: no stations defined" % path)
    return stations


def load_stations(args):
    """Return [(name, base_url, key)] from --config or single-station args."""
    if args.config:
        stations = []
        for entry in parse_stations_yaml(args.config):
            key = os.environ.get(entry["key_env"])
            if not key:
                raise RelayError(
                    "station %r: environment variable %s is not set"
                    % (entry["name"], entry["key_env"]))
            stations.append((entry["name"], entry["base_url"], key))
        return stations
    if not args.base_url:
        raise RelayError(
            "need --base-url (or --config stations.yaml); "
            "see --help")
    key = args.key or os.environ.get("RELAY_API_KEY")
    if not key:
        raise RelayError(
            "need an API key: pass --key, or set RELAY_API_KEY "
            "(or use --config with key_env per station)")
    name = args.base_url.rstrip("/").split("://", 1)[-1]
    return [(name, args.base_url, key)]


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="relay.py",
        description="Check balance and usage of OpenAI-compatible "
                    "LLM relay stations via /v1/usage.")
    parser.add_argument("--version", action="version",
                        version="relay.py " + VERSION)
    sub = parser.add_subparsers(dest="command", required=True)

    for name, help_text in (
        ("usage", "show wallet balance and today's usage"),
        ("models", "list models this key can use"),
    ):
        cmd = sub.add_parser(name, help=help_text)
        cmd.add_argument("--base-url", help="station base URL, "
                         "e.g. https://tokenfuture.si")
        cmd.add_argument("--key", help="API key (or set RELAY_API_KEY)")
        cmd.add_argument("--config", help="stations.yaml for batch checks")
        cmd.add_argument("--json", action="store_true",
                         help="machine-readable JSON output")
        cmd.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT,
                         help="request timeout in seconds (default 30)")

    args = parser.parse_args(argv)
    try:
        stations = load_stations(args)
    except RelayError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2

    failed = 0
    for name, base_url, key in stations:
        try:
            if args.command == "usage":
                data = fetch_json(base_url, key, "/v1/usage", args.timeout)
                print_usage(name, summarize_usage(data), args.json)
            else:
                data = fetch_json(base_url, key, "/v1/models", args.timeout)
                print_models(name, summarize_models(data), args.json)
        except RelayError as exc:
            print("error [%s]: %s" % (name, exc), file=sys.stderr)
            failed += 1
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
