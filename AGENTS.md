# AGENTS.md — AI Developer Guidelines for IDEA

This document provides guidelines, architectural boundaries, commands, and workflow standards for AI agents and developers modifying the **Intelligent Data Exploring Assistant (IDEA)** codebase.

---

## 1. Project Overview & Tech Stack

IDEA is an action-oriented, tool-using AI platform tailored for scientific data analysis (oceanographic research, tide gauges, planetary science). It executes code in dedicated isolated microVMs, generates traceable artifacts (plots, datasets, HTML reports), searches literature with RAG (PaperQA2), and coordinates multi-assistant scientific workflows.

- **Orchestration:** Python 3.11+, FastAPI, LangGraph `StateGraph`, LiteLLM (using OpenAI Responses API with `gpt-6.1-sol`)
- **Execution Sandboxing:** `sandbox_service` host daemon managing per-user microVMs via the `microsandbox` SDK (`/dev/kvm`), with an in-guest IPython kernel daemon (`interpreter_kernel`) and subordinate OpenAI Codex CLI runner
- **Frontend & Routing:** Open WebUI (`idea-openwebui`), custom Pipe function (`idea_pipe.py`), Nginx reverse proxy with CSP inline preview sandboxing
- **Datastores:** PostgreSQL 17.10 + `pgvector` (dedicated schemas for LangGraph, LiteLLM, Langfuse), Redis 8.8.4 (ephemeral run events & checkpoint indexing)

---

## 2. Quick Commands

### Environment Setup & Local Dev
For a fresh checkout, follow the [README setup steps](README.md#quickstart-summary) to create the service `.env` files, initialize the database roles, and configure Open WebUI.

```bash
# Export local development environment variables into your active shell:
eval "$(python3 deployment/load_env.py dev)"

# Build and launch all core microservices:
docker compose up -d --build

# Inspect service logs:
docker compose logs -f langgraph sandbox
```

### Running Tests
Always run relevant tests locally before committing or opening a PR:
```bash
# Run core LangGraph unit suite:
pytest -q \
  tests/test_iteration_budget.py \
  tests/test_langgraph_memory.py \
  tests/test_chat_run_events.py \
  tests/test_model_cancellation.py \
  tests/test_terminal_output_archiving.py \
  tests/test_vision.py \
  tests/test_prompt_cache.py \
  tests/test_codex_integration.py

# Run sandbox service unit tests:
pytest -q \
  sandbox_service/test_integration_sandboxes.py \
  sandbox_service/test_lifecycle_recovery.py \
  sandbox_service/test_service_concurrency.py

# Run a single specific test file with verbose output:
pytest -v tests/test_agent_progress.py
```

### Post-Deployment & Reconciliation Scripts
```bash
# Reconcile Open WebUI Pipe function, settings, and official assistants:
./deployment/post_deploy/register_idea_pipe.sh
./deployment/post_deploy/configure_openwebui.py
./deployment/post_deploy/deploy_assistants_openwebui.py
```

### n8n Deployments

The IDEA deploy ships workflow templates. Provision the n8n stack, HTTPS routes, credentials, and published workflows separately for each environment. Follow the [integration account and sandbox setup](docs/Integration-Live-Streaming.md#configure-the-idea-integration-account-and-sandboxes) and [workflow setup](docs/Integration-Live-Streaming.md#set-up-staging). Use a dedicated Open WebUI integration account, a scoped LiteLLM router key, a persistent n8n encryption key, and an environment-specific daily token budget. Set each Chat Trigger's allowed origin to the portal's HTTPS origin.

- **`next-dev`** serves `/n8n/`, `/IDEA-portal`, and `/SEA-portal` on `https://next-dev.ideaxiom.org`. Use the [next-dev Compose and HTTPS setup](docs/Integration-Live-Streaming.md#next-dev-dashboard-and-portals).
- **`staging`** serves the same paths on `https://staging.ideaxiom.org`. The separate Compose project and editor login are under the server-local `.local-validation/staging-n8n/`. Use `owner-login` for the editor email and password. The `.env` stores the password hash.
- **`main` (production)** deploys IDEA at `https://app.ideaxiom.org`. Provision production n8n separately after staging validation. Use a production HTTPS route, a dedicated volume and credentials, and a production token budget before publishing the workflows.

The IDEA deployment smoke check covers the app root. Check `/n8n/healthz/readiness` on the environment's n8n host and the authenticated `/integration-sessions/readiness` endpoint on LangGraph. Before promotion, [verify a live streamed chat and downloadable export](docs/Integration-Live-Streaming.md#verify-live-delivery) on a KVM-enabled host, including a follow-up in the same session and an independent chat in a separate workspace.

---

## 3. Project Structure & Service Map

| Directory | Role | What Lives Here |
| :--- | :--- | :--- |
| `langgraph/` | Agent Orchestration | `idea_graph/graph.py` (StateGraph), `agents/terminal_agent.py` (tool registry), `iteration_budget.py`, `chat_runs.py` |
| `sandbox_service/`| Host Isolation Service | `main.py` (FastAPI :8020), `msb_sandbox.py` (microsandbox driver), `terminal_registry.py`, HMAC file explorer |
| `interpreter_kernel/`| Guest MicroVM Image | `daemon.py` (IPython kernel daemon on :8721), `codex_runner.py` (Codex CLI runtime), smoke tests |
| `openwebui/` | Chat UI & Pipe Function | `functions/idea_pipe.py` (Open WebUI-to-LangGraph bridge, SSE consumer, artifact rewriter) |
| `assistants/` | Official Assistant Manifests | `manifest.json` (Welcome Assistant, SEA - Station Explorer, Mars Assistant) |
| `litellm/` & `langfuse/`| Model Proxy & Tracing | LiteLLM gateway config & virtual keys; Langfuse telemetry and metrics |
| `nginx/` | Reverse Proxy & Security | TLS termination, WebSocket forwarding, `/idea-file-preview/*` CSP sandbox rewrite |
| `deployment/` | Provisioning & Automation | `config.yaml`, `load_env.py`, `deploy.sh`, database scripts in `deployment/db/` |
| `tests/` | Test Suites | Unit and integration test suites mirroring LangGraph, Open WebUI, and Pipe behaviors |

---

## 4. MicroVM & Hardware Virtualization Caveats (macOS vs. Linux vs. Windows)

### Workspace disk limits

Regular workspace defaults are 4 GiB in local `dev`, 12 GiB in `next-dev`, 10 GiB in `staging`, and 25 GiB in `prod` (`main`). Hosted public integration sessions default to 10 GiB, with an explicit `SANDBOX_INTEGRATION_DISK_MB` taking precedence. The deployment setting controls newly created disks. For an existing workspace, use the [disk expansion procedure](docs/Microsandbox-Limits-Handoff.md#operator-procedure) to verify a rollback snapshot, grow the managed disk in place, and check saved files and guest capacity. Use the destructive refresh script only for disposable developer workspaces.

### KVM support by platform

The code execution architecture relies on hardware virtualization via KVM (`/dev/kvm`):

- **Linux / Production Hosts (e.g. Jetstream2 VMs, bare metal):**
  - Full hardware virtualization via `/dev/kvm` is supported (`KVM_DEVICE_PATH=/dev/kvm`).
  - MicroVMs boot using `microsandbox` with dedicated KVM memory/CPU isolation per user.
- **macOS (Apple Silicon & Intel):**
  - **macOS does not have `/dev/kvm`.** Docker Desktop on macOS cannot run KVM microVMs natively.
  - In `docker-compose.yml`, `KVM_DEVICE_PATH` defaults to `/dev/null` to prevent Compose startup failure.
  - In `auto` mode, `sandbox_service` checks KVM with `ioctl`. The local shell runs inside the `sandbox` container and is available only when `INTERNAL_SERVICE_TOKEN` is unset. Authenticated execution and public integration sessions require an isolated backend.
  - **Testing Caveat for Mac Users:** Testing real microVM guest images, KVM hardware resource boundaries, or microVM lifecycle recovery cannot be done natively on macOS. Full end-to-end microVM validation requires a remote Linux VM (e.g. Jetstream2 `next-dev` / `staging`) or a KVM-enabled Linux environment.
- **Windows:**
  - The Linux sandbox container needs a working `/dev/kvm` for microVMs. On WSL2, verify that nested virtualization exposes it. The same local shell restrictions apply when KVM is unavailable.

---

## 5. Critical Invariants & Security Boundaries (DOs and DON'Ts)

1. **Strict Execution Isolation:**
   - **DO NOT** execute user code directly in the `langgraph` container or backend host.
   - All user scripts, terminal commands, file I/O, and Codex actions must be dispatched through `sandbox_service`.
2. **Observation Truncation (Context Safety):**
   - Tool outputs returned to LLM prompts must strictly respect `IDEA_MAX_MODEL_TOOL_OBSERVATION_BYTES` (6,000 bytes by default).
   - Full outputs are preserved on the sandbox filesystem; the agent reads ranges using `read_output_range_tool`.
3. **Turn Iteration Budget:**
   - Turn execution is capped at 20 model calls (`langgraph/iteration_budget.py`).
   - Do not bypass budget limits or remove the reserved summary gate at call 20.
4. **Database Role & Schema Partitioning:**
   - PostgreSQL (`idea-db`) strictly isolates schemas: `idea_langgraph` (checkpoints), `litellm` (keys & spend), and `langfuse` (observability).
   - Do not cross-query or merge schemas. Use respective migrations in `deployment/db/`.
5. **Secret Handling & `.env` Files:**
   - Every service has an isolated `.env` (e.g. `langgraph/.env`, `litellm/.env`).
   - **NEVER** commit `.env` files, API keys (`OPENAI_API_KEY`), or internal tokens (`INTERNAL_SERVICE_TOKEN`, `LANGGRAPH_AES_KEY`).

---

## 6. Feature Requests & Clarification Protocol (Before Coding)

When a user or issue requests new features or substantial architectural modifications:

1. **Do not jump immediately to code changes.**
2. **Ask clarifying questions upfront:**
   - **Scope & User Experience:** Which interface will trigger this? (Open WebUI chat, Pipe valve, assistant manifest, or REST API?)
   - **Subsystem Impact:** Does this touch `langgraph` tools, `sandbox_service` lifecycle, or Docker Compose networking?
   - **Data & Compatibility:** Does this require database schema migrations or changes to environment variables?
   - **Acceptance Criteria:** What constitutes a successful test or demonstration of the feature?

---

## 7. PR & Contribution Standards

All PRs must remain relatively small, manageable, and easy to review.

### Branch Progression
- Branch off and target `next-dev` for features and bug fixes.
- During a release cycle, promote `next-dev` to `staging`, then `staging` to `main` (production).

### Scope & Preparation
- **Scope to one job:** Separate refactoring, dependency bumps, and feature work into different PRs so reviewers don't have to untangle unrelated changes. Keep diffs small.
- **Self-review the diff first:** Review **Files changed** before requesting reviews to catch debug logs, unused imports, accidental edits to lockfiles or generated assets, and formatting noise.
- **Sync with the base branch:** Rebase or merge the latest changes from the PR's target branch early.
- **Start as a Draft if half-baked:** Use Draft mode for work in progress or spike explorations so teammates know not to treat it as ready for sign-off.

### Writing the Description & Metadata
- **State the intent, not just the diff:** Summarize what changed, *why* it matters, and any edge cases or trade-offs; link the issue so it closes on merge if appropriate.
- **Include proof for UI or behavior shifts:** Add screenshots, screen recordings, API response examples, or reproduction steps so reviewers can verify without guessing.
- **Call out risks and rollbacks:** Flag migrations, feature flags, config changes, or backwards-incompatible behavior explicitly.
- **Fill in the right metadata:** Assign accurate reviewers (or respect `CODEOWNERS`), apply labels, and add milestones/projects if applicable.

### Commits, Checks & CI
- **Keep commits clean and readable:** Group messy "fixup" commits into logical units.
- **Don't rely on CI as a scratchpad:** Run relevant unit tests (`pytest -q tests/test_*.py`) locally before pushing to avoid tying up shared runners.
- **Check for secrets and sensitive data:** Double-check that tokens, `.env` values, credentials, or internal data aren't in the diff or logs.

### Pre-PR Security Analysis
When a PR is about to be finalized or opened, conduct a security analysis on the diff:
- **Plain-English & Non-Technical:** Keep descriptions easy to understand, focusing on real-world impact and practical risk rather than obscure jargon.
- **Prioritized Severity:** Flag identified concerns ordered from **Critical** to **High**.
- **Human Decision:** Present the findings clearly to the human developer so they can evaluate the risks and make an informed decision on whether and how to proceed.
- **Do Not Block:** Never stop or prevent the developer from opening or merging the PR, provided they are aware of and acknowledge the impacts.

### During Review & Merge
- **Leave your own breadcrumbs:** Add inline comments on tricky or non-obvious lines explaining *why* a workaround exists before a reviewer has to ask.
- **Respond constructively:** Clarify constraints, resolve threads once addressed, and re-request review after pushing follow-up changes.
- **Match the repo's merge strategy:** Match team norms and verify the PR targets the intended branch before merging.
