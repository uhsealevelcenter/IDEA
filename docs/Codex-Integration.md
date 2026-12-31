# Codex integration

Codex is implemented as a delegated coding runtime, not as a second
LangGraph graph and not as a replacement for IDEA's primary model.

LangGraph decides when to call the model-facing `delegate_to_codex` tool and
checkpoints the returned Codex thread ID by working directory. The sandbox
service launches the pinned `openai-codex` SDK and its bundled CLI inside the
same per-user microsandbox VM that owns `/workspace`. Codex therefore sees the
same files as the terminal and Python tools without receiving host filesystem
access. The existing run interrupt route signals the active Codex turn as well
as Python execution.

## Model and endpoint policy

`IDEA_CODEX_MODEL` is independently configurable and defaults to
`gpt-6.1-sol` with `IDEA_CODEX_REASONING_EFFORT=medium`; changing
`IDEA_AGENT_MODEL` does not silently reroute Codex.
Codex uses a separate LiteLLM virtual key restricted to that model and the
Responses and model-list routes. The provider API key belongs in
`litellm/.env`. The Codex tool stays disabled until a dedicated virtual key
is configured.

During a turn, the sandbox service runs a loopback listener inside the
microVM and relays requests through the existing microsandbox SDK connection.
The sandbox service connects to LiteLLM over Docker DNS. The only credential
written to the guest is a temporary bearer token for that turn's loopback
listener. The LiteLLM key remains in LangGraph and the sandbox service.

## Security defaults

- The feature defaults to enabled, but its tool is only registered when a
  dedicated LiteLLM virtual key is configured. Set
  `IDEA_CODEX_ENABLED=false` for an explicit rollback.
- Delegation fails closed when the sandbox backend is the local host fallback.
- Only `read-only` and `workspace-write` are accepted; full access is not.
- The working directory must resolve to `/workspace` or a descendant.
- Approval mode is `deny_all`; Codex cannot expand its own permissions.
- Codex's shell environment filters out the app-server's temporary relay token.
- Codex state is stored under `/workspace/.idea/codex` in the user's VM.

## Deployment

1. Build and publish `interpreter_kernel/`, which installs
   `openai-codex==0.144.4` and its pinned CLI runtime.
2. Roll the new guest image out according to `interpreter_kernel/README.md`.
3. Use a patched LiteLLM deployment with the internal API reachable from the
   sandbox service and its management API available on the host loopback
   port. The default internal URL is `http://litellm:8080/v1`. To use a
   different internal URL, set `CODEX_LITELLM_BASE_URL` in
   `sandbox_service/.env`.
4. With LiteLLM running privately, run
   `python3 deployment/provision_codex_key.py` on that deployment host. It
   writes the scoped key and matching internal endpoint to `langgraph/.env`
   without displaying the key. The default allowance is $5 per day. Use
   `--daily-budget` to set a different allowance. Set
   `IDEA_CODEX_ENABLED=true` if the deployment has explicitly disabled Codex.
5. Rebuild the sandbox service and recreate it and LangGraph so they load
   the relay and its configuration. The relay works with the pinned Codex
   guest image and does not require recreating workspaces.
6. Smoke-test a read-only repository summary, a workspace-write edit with a
   focused test, thread resumption, Stop/cancellation, and key redaction in
   service logs and persisted graph actions.

The current sandbox shell transport returns SDK events after the child process
finishes, so the UI shows a live "Codex is working" status and a completion
event rather than token-by-token Codex progress. Cancellation remains live
because it uses an independent sandbox filesystem signal.
