"""Relay a Codex turn to LiteLLM over the existing guest execution channel."""

import asyncio
import base64
import contextlib
import json
import secrets
from contextlib import asynccontextmanager

import httpx


MAX_REQUEST_BYTES = 24 * 1024 * 1024
MAX_FRAME_BYTES = MAX_REQUEST_BYTES * 2
PROVIDER_OVERRIDES = {
    "api_base", "base_url", "api_key", "api_version", "custom_llm_provider",
    "extra_headers", "extra_body", "litellm_params", "litellm_metadata",
    "tenant_id", "client_id", "client_secret", "azure_username",
    "azure_password", "azure_scope",
}

# Existing guests already have Python and the Codex runner. This short-lived
# loopback listener is started through the SDK and needs no guest image change.
GUEST_RELAY = r"""
import base64
import hmac
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer


class Relay(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def forward(self):
        self.close_connection = True
        auth = self.headers.get("Authorization", "").encode()
        if not hmac.compare_digest(auth, b"Bearer " + os.environb[b"IDEA_CODEX_RELAY_TOKEN"]):
            self.send_error(401)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self.send_error(400)
            return
        if self.headers.get("Transfer-Encoding") or length < 0 or length > MAX_REQUEST_BYTES:
            self.send_error(413)
            return
        self.connection.settimeout(30)
        body = self.rfile.read(length)
        if len(body) != length:
            return
        print(json.dumps({"method": self.command, "path": self.path,
                          "body": base64.b64encode(body).decode()}), flush=True)
        for line in sys.stdin.buffer:
            frame = json.loads(line)
            if "status" in frame:
                try:
                    self.send_response(frame["status"])
                    self.send_header("Content-Type", frame["content_type"])
                    self.end_headers()
                except OSError:
                    pass
            elif "data" in frame:
                try:
                    self.wfile.write(base64.b64decode(frame["data"]))
                except OSError:
                    pass
            else:
                return

    do_GET = do_POST = forward


with HTTPServer(("127.0.0.1", 0), Relay) as server:
    print(json.dumps({"port": server.server_port}), flush=True)
    server.serve_forever()
"""


async def read_frames(handle):
    buffer = bytearray()
    async for event in handle:
        if "stdout" not in str(event.event_type).lower():
            continue
        buffer.extend(event.data or b"")
        while (end := buffer.find(b"\n")) != -1:
            if end > MAX_FRAME_BYTES:
                raise ValueError("Codex relay frame is too large")
            line = bytes(buffer[:end])
            del buffer[:end + 1]
            yield json.loads(line)
        if len(buffer) > MAX_FRAME_BYTES:
            raise ValueError("Codex relay frame is too large")


def relay_request(frame, model):
    method, path = frame.get("method"), frame.get("path")
    if method == "GET" and path == "/v1/models":
        return method, "models", None
    if method != "POST" or path not in {"/v1/responses", "/v1/responses/compact"}:
        raise ValueError("Unsupported Codex route")
    body = base64.b64decode(frame.get("body", ""), validate=True)
    if len(body) > MAX_REQUEST_BYTES:
        raise ValueError("Codex request is too large")
    data = json.loads(body)
    if not isinstance(data, dict) or data.get("model") != model:
        raise ValueError("Unsupported Codex model")
    if PROVIDER_OVERRIDES.intersection(data):
        raise ValueError("Unsupported Codex provider override")
    return method, path.removeprefix("/v1/"), body


async def send_frame(sink, frame):
    await sink.write(json.dumps(frame).encode() + b"\n")


async def serve_relay(frames, sink, client, model):
    async for frame in frames:
        try:
            method, path, body = relay_request(frame, model)
        except (ValueError, TypeError, AttributeError):
            await send_frame(sink, {"status": 400, "content_type": "application/json"})
        else:
            started = False
            try:
                async with client.stream(method, path, content=body) as response:
                    content_type = response.headers.get("content-type", "").split(";")[0]
                    if content_type not in {"application/json", "text/event-stream"}:
                        content_type = "application/json"
                    await send_frame(sink, {"status": response.status_code, "content_type": content_type})
                    started = True
                    async for chunk in response.aiter_bytes():
                        for start in range(0, len(chunk), 16384):
                            data = base64.b64encode(chunk[start:start + 16384]).decode()
                            await send_frame(sink, {"data": data})
            except httpx.HTTPError:
                if not started:
                    await send_frame(sink, {"status": 502, "content_type": "application/json"})
        await send_frame(sink, {"done": True})


@asynccontextmanager
async def codex_gateway(sandbox, *, base_url, api_key, model, timeout):
    from microsandbox import Stdin

    token = secrets.token_urlsafe(24)
    handle = await sandbox.exec_stream(
        "python3", ["-u", "-c", f"MAX_REQUEST_BYTES = {MAX_REQUEST_BYTES}\n" + GUEST_RELAY],
        env={"IDEA_CODEX_RELAY_TOKEN": token}, stdin=Stdin.pipe(), timeout=timeout,
    )
    worker = None
    frames = read_frames(handle)
    try:
        sink = handle.take_stdin()
        ready = await asyncio.wait_for(anext(frames), timeout=15)
        port = ready.get("port")
        if sink is None or type(port) is not int or not 0 < port <= 65535:
            raise RuntimeError("Codex relay did not start")
        async with httpx.AsyncClient(
            base_url=base_url.rstrip("/") + "/",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            timeout=httpx.Timeout(timeout, connect=10), trust_env=False,
        ) as client:
            worker = asyncio.create_task(serve_relay(frames, sink, client, model))
            try:
                yield f"http://127.0.0.1:{port}/v1", token
            finally:
                worker.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await worker
    finally:
        await frames.aclose()
        with contextlib.suppress(Exception):
            await asyncio.wait_for(handle.kill(), timeout=5)
