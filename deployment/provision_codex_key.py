#!/usr/bin/env python3
"""Issue a Codex-only virtual key using the host's loopback LiteLLM API."""

import argparse
import json
import math
import os
import tempfile
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener


def settings(path):
    result = {}
    for line in path.read_text().splitlines():
        if line.strip().startswith("#"):
            continue
        name, sep, value = line.partition("=")
        if sep:
            result[name.strip().removeprefix("export ")] = value.strip().strip("'\"")
    return result


def provision(root, port, budget):
    proxy = root / "litellm/.env"
    langgraph = root / "langgraph/.env"
    config = settings(langgraph)
    master = settings(proxy).get("LITELLM_MASTER_KEY")
    if not master:
        raise RuntimeError("Configure the LiteLLM master key before provisioning.")
    if config.get("IDEA_CODEX_API_KEY"):
        raise RuntimeError("A Codex key is already configured. Reconcile it before issuing another.")
    model = config.get("IDEA_CODEX_MODEL") or "gpt-6.1-sol"
    endpoint = "http://litellm:8080/v1"
    sandbox_env = root / "sandbox_service/.env"
    if sandbox_env.is_file():
        endpoint = settings(sandbox_env).get("CODEX_LITELLM_BASE_URL") or endpoint

    api = build_opener(ProxyHandler({}))

    def post(path, payload):
        request = Request(
            f"http://127.0.0.1:{port}{path}",
            json.dumps(payload).encode(),
            {"Authorization": f"Bearer {master}", "Content-Type": "application/json"},
            method="POST",
        )
        with api.open(request, timeout=30) as response:
            return json.load(response)

    fd, name = tempfile.mkstemp(prefix=".codex-key-", dir=langgraph.parent)
    temporary = Path(name)
    key = None
    try:
        with os.fdopen(fd, "w") as target:
            result = post("/key/generate", {
                "key_alias": "idea-codex",
                "models": [model],
                "allowed_routes": ["/v1/models", "/v1/responses", "/v1/responses/compact"],
                "max_budget": budget,
                "budget_duration": "1d",
                "rpm_limit": 12,
                "max_parallel_requests": 2,
            })
            key = result.get("key")
            if not isinstance(key, str) or not key.startswith("sk-") or any(c.isspace() for c in key):
                raise RuntimeError("LiteLLM did not return a valid virtual key.")
            updates = {"IDEA_CODEX_BASE_URL": endpoint, "IDEA_CODEX_API_KEY": key}
            for line in langgraph.read_text().splitlines():
                name = line.partition("=")[0].strip().removeprefix("export ")
                if name not in updates:
                    target.write(line + "\n")
            for name, value in updates.items():
                target.write(f"{name}={value}\n")
        os.replace(temporary, langgraph)
    except Exception:
        if key:
            try:
                post("/key/delete", {"keys": [key]})
            except (HTTPError, URLError, ValueError, TimeoutError):
                raise RuntimeError("Could not roll back the new key. Revoke the idea-codex key in LiteLLM.") from None
        raise
    finally:
        temporary.unlink(missing_ok=True)
    print(f"Provisioned an IDEA Codex key for {model} with a daily budget of ${budget:g}.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8030, help="Host loopback LiteLLM port")
    parser.add_argument("--daily-budget", type=float, default=5.0, help="Daily USD budget")
    args = parser.parse_args()
    if not math.isfinite(args.daily_budget) or args.daily_budget <= 0 or not 0 < args.port <= 65535:
        parser.error("Use a valid loopback port and a positive daily budget.")
    try:
        provision(Path(__file__).resolve().parents[1], args.port, args.daily_budget)
    except HTTPError as error:
        parser.exit(1, f"LiteLLM returned HTTP {error.code}.\n")
    except (URLError, TimeoutError):
        parser.exit(1, "The private LiteLLM API is unavailable.\n")
    except RuntimeError as error:
        parser.exit(1, f"{error}\n")
    except (OSError, ValueError):
        parser.exit(1, "Could not read the configuration or persist the Codex key.\n")


if __name__ == "__main__":
    main()
