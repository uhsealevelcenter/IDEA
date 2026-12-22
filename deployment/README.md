# IDEA Deployment & Setup Guide

This directory houses all infrastructure, provisioning, database initialization, and deployment configuration for IDEA across all environments (`dev`, `staging`, `next-dev`, `prod`).

The `next-dev` Open WebUI image is pinned to IDEA's `0.12.5-idea.0.11`
release by digest. Its first start upgrades the existing Open WebUI database.
Before changing the Open WebUI image tag configured in Compose, deployment
stops the running container and copies `/app/backend/data` **except `cache/`**.
This preserves SQLite (including WAL files if present), uploads, vectors, and
functions together. The copied SQLite database must pass an integrity check
before deployment continues. The previous image ID and volume name are recorded;
the image itself is not exported, so retain that image for rollback.

Backups are stored under `.local-validation/openwebui-deploy-backups`. Before
stopping Open WebUI, the helper requires free space for 120% of the measured
non-cache data plus a 1 GiB reserve. This is a preflight estimate, not a disk
quota; concurrent writes or other processes can still consume space. A failed
copy is removed and the previous container is restarted. After successful
verification, only the newest verified backup is retained. Existing
backups are preserved if the new backup fails; space is required for the new
copy alongside retained backups before pruning. Unknown directories are not
pruned. Repeated deployments using the same image tag skip the backup; changes
under an unchanged tag do not trigger it.

For a manual pre-upgrade backup, run
`bash deployment/backup_openwebui_before_upgrade.sh` from the repository root
while Open WebUI is running. The same image-tag check applies. A successful
backup leaves Open WebUI stopped; run deployment afterward to start it again.
Rollback may require restoring both the data and previous image.

The normal deploy reconciles repository-managed official
Assistants, including their terminal and raw-file capabilities; custom
Assistants retain their own settings. Test the published image in the target
environment before promoting this change to `main`.

---

## Directory Overview

```
deployment/
├── config.yaml                     # Central environment configuration (ports, sandbox limits, SSL)
├── load_env.py                     # Zero-dependency environment exporter (eval "$(python3 deployment/load_env.py <env>)")
├── deploy.sh                       # All-in-one deployment & startup runner (used by CI/CD and local development)
├── setup_env.sh                    # Interactive per-service .env generator & password creator
├── update_openwebui_key.sh         # Helper to generate/sync Open WebUI admin API key into .env files
├── check_openwebui.sh              # Health check utility for Open WebUI
├── renew-production-cert.sh        # Production Certbot TLS renewal cron script
│
├── db/                             # Database provisioning & schema migrations
│   ├── setup_all_databases.sh      # Master runner for initializing all 3 service databases
│   ├── setup_litellm_db.sh & init_litellm_db.sql
│   ├── setup_langgraph_db.sh & init_langgraph_db.sql
│   └── setup_langfuse_db.sh & init_langfuse_db.sql
│
└── post_deploy/                    # Post-deploy Open WebUI API reconciliation
    ├── register_idea_pipe.sh       # Registers/updates openwebui/functions/idea_pipe.py via API
    ├── configure_openwebui.py      # Reconciles LiteLLM connection, task model, and prompt settings
    └── deploy_assistants_openwebui.py # Seeds official assistants (Welcome, SEA, Mars) from manifest
```

---

## 1. Environment Variables Configuration

Environment variables are managed **per-service** in each service's respective directory.

### Automated Setup (Recommended)
You can run the interactive setup helper, which generates `.env` files for all services from their templates and automatically populates strong random passwords, AES keys, and session secrets:

```bash
./deployment/setup_env.sh
```

*(Pass `--force` if you want to overwrite and regenerate existing `.env` files).*

After running the script, simply fill in your `OPENAI_API_KEY` and `OPENAI_BASE_URL` in `langgraph/.env` and `litellm/.env`.

---

### Manual Setup
Alternatively, copy each `.env.example` file to `.env`:

```bash
cp db/.env.example db/.env
cp nginx/.env.example nginx/.env
cp langgraph/.env.example langgraph/.env
cp sandbox_service/.env.example sandbox_service/.env
cp litellm/.env.example litellm/.env
cp langfuse/.env.example langfuse/.env
cp openwebui/.env.example openwebui/.env
```

*(Note: For backward compatibility, values in a root `.env` file are also read if present).*

### Variable Descriptions by Service

#### 1. `db/.env` (PostgreSQL with pgvector)
- `POSTGRES_USER`: The administrative superuser username for PostgreSQL.
- `POSTGRES_PASSWORD`: The password for the PostgreSQL superuser.
- `POSTGRES_DB`: The default database name created on startup (`idea_db`).
- `POSTGRES_SERVER`: Hostname of the database container on the docker network (`db`).
- `POSTGRES_PORT`: Port exposed inside the docker network (`5432`).

#### 2. `nginx/.env` (Reverse Proxy)
- `NGINX_PORT_HTTP`: HTTP host address and port (Compose default: `127.0.0.1:80`). Managed deployments set `80` for public HTTP.
- `NGINX_PORT_HTTPS`: HTTPS host port (set to `443:443` in production; leave empty for HTTP-only).
- `NGINX_HTTPS_CONF`: Path to HTTPS config file (set to `./nginx/nginx-https-prod.conf` on prod; `/dev/null` on dev/staging).
- `NGINX_TEST_LOCATIONS_CONF`: Optional shared LiteLLM subpath route (enabled for `next-dev` and `staging`).
- `CERTBOT_CONF_DIR`: Mount path for Let's Encrypt certificates (`./certbot/conf`).
- `CERTBOT_WWW_DIR`: Mount path for Certbot HTTP-01 renewal challenges (`./certbot/www`).

In `next-dev` and `staging`, LiteLLM's UI/API is available through Nginx at
`http://<VM-IP>/litellm/` and its UI at `http://<VM-IP>/litellm/ui/`; the same
routes work through each environment's hostname. Nginx removes the `/litellm`
prefix before forwarding requests, and LiteLLM generates links using that
prefix. LiteLLM's host port is bound to VM-localhost, not the VM's network
interfaces. The route applies the existing `per_ip` zone at 20 requests/second,
allowing a burst of 5 before returning HTTP 429.

#### 4. `langgraph/.env` (LangGraph Agent Runtime)
- `IDEA_AGENT_MODEL`: Primary conversational model identifier (e.g. `gpt-6.1-sol`).
- `IDEA_AGENT_REASONING_EFFORT`: Reasoning depth/effort for the agent model (`low`, `medium`, `high`).
- `IDEA_TOOL_MODEL`: Auxiliary model used for sub-agent tool evaluation.
- `IDEA_ADVANCED_AGENT_MODEL`: Model used for advanced agent tasks using the Responses API (e.g. `gpt-6-sol-priority`).
- `IDEA_ADVANCED_REASONING_EFFORT`: Reasoning depth for the advanced agent model.
- `IDEA_MODEL_REQUEST_TIMEOUT_SECONDS`: Maximum request timeout for model completions.
- `IDEA_MODEL_MAX_RETRIES`: Number of retry attempts for failed model requests.
- `IDEA_CODEX_ENABLED`: Toggle for delegating code-generation tasks to Codex (`true`/`false`).
- `IDEA_CODEX_MODEL`: Model used for Codex generation (`gpt-6.1-sol`).
- `IDEA_CODEX_REASONING_EFFORT`: Codex reasoning depth (`medium`).
- `IDEA_CODEX_BASE_URL` / `IDEA_CODEX_API_KEY`: Dedicated upstream credentials for Codex (optional).
- `LANGGRAPH_DB_PASSWORD`: Dedicated PostgreSQL password for the `idea_langgraph` role.
- `LANGGRAPH_AES_KEY`: 16, 24, or 32-character AES secret key used to encrypt agent session checkpoints at rest.
- `IDEA_IDENTITY_SECRET`: Cryptographic secret for hashing and managing user identity scopes.
- `OPENAI_API_KEY`: Upstream Azure OpenAI or OpenAI API key.
- `OPENAI_BASE_URL`: Base URL for the upstream API endpoint (e.g. `https://<resource>.services.ai.azure.com/openai/v1`).
- `INTERNAL_SERVICE_TOKEN`: Shared secret Bearer token guarding internal HTTP communication between LangGraph, Sandbox, and OpenWebUI.
- `OPENWEBUI_BASE_URL`: Base URL used by LangGraph to push artifacts to Open WebUI (`http://openwebui:8080`).
- `OPENWEBUI_API_KEY`: Admin API key used to authenticate artifact uploads into Open WebUI.
- `PQA_LLM_MODEL`: LLM model used by PaperQA for answering and summaries (`gpt-6-luna`).
- `PQA_EMBEDDING_MODEL`: Text embedding model for PaperQA document indexing (`text-embedding-3-small`).
- `PQA_LITELLM_BASE_URL`: LiteLLM endpoint used by PaperQA (`http://litellm:8080/v1`).
- `PQA_SYNC_TIMEOUT_SECONDS`: Timeout for downloading and indexing attached research documents.
- `PQA_MAX_PDF_BYTES`: Maximum document size limit for PaperQA (default: 1 GB).
- `SEMANTIC_SCHOLAR_API_KEY`: API key for PaperQA academic search (optional).

GPT-6 requests require LiteLLM 1.101.0 or newer in both the LangGraph
Python environment and the LiteLLM proxy image. Keep their pinned versions
aligned so PaperQA can send Luna's `reasoning_effort=none` together with its
Chat Completions tool calls and temperature setting.

#### 4. `sandbox_service/.env` (MicroVM Execution Sandbox)
- `KVM_DEVICE_PATH`: Host virtualization device. **Notice: Microsandbox microVMs require hardware `/dev/kvm` support on Linux (e.g. Jetstream2). On macOS or Windows, leave this as `/dev/null`, and the service will automatically fall back to the safe local terminal backend.**
- `SANDBOX_BACKEND`: Sandbox mode (`auto`, `microsandbox`, or `local`).
- `SANDBOX_CPUS` / `SANDBOX_MEMORY_MB` / `SANDBOX_DISK_MB` configure new regular microVMs. The [deployment profiles](config.yaml) set workspace disks to 4 GiB in local `dev`, 12 GiB in `next-dev`, 10 GiB in `staging`, and 25 GiB in `prod`. Disk settings use MiB. See [workspace limits and disk expansion](../docs/Microsandbox-Limits-Handoff.md) for existing workspaces.
- `SANDBOX_INTEGRATION_DISK_MB` overrides the public integration disk allocation. A blank value uses the regular size up to 10 GiB. Match any override to `IDEA_INTEGRATION_VM_DISK_MIB` in `langgraph/.env`.
- `SANDBOX_IMAGE`: OCI container image booted for user sessions (`ghcr.io/uhsealevelcenter/idea-oi-kernel:research-2026.08.17-2`).
- `GHCR_USERNAME` / `GHCR_PAT`: GitHub Container Registry credentials if pulling private sandbox images.
- `INTERNAL_SERVICE_TOKEN`: Must match the `INTERNAL_SERVICE_TOKEN` set in `langgraph/.env`.
- `SANDBOX_IDLE_TIMEOUT_SECONDS`: Seconds of inactivity before an idle microVM is suspended.

#### 5. `litellm/.env` (LiteLLM Proxy)
- `LITELLM_DB_PASSWORD`: Dedicated PostgreSQL password for the `litellm` role and schema.
- `LITELLM_MASTER_KEY`: Administrative master key for configuring routes and virtual keys in LiteLLM.
- `LITELLM_VIRTUAL_KEY`: Shared virtual key with assigned budget limits for user traffic.
- `LANGFUSE_PUBLIC_KEY` / `LANGFUSE_SECRET_KEY`: API keys from Langfuse for tracing proxy requests.
- `OPENAI_API_KEY` / `OPENAI_BASE_URL`: Upstream inference credentials forwarded by the proxy.

#### 6. `langfuse/.env` (Observability & Tracing)
- `LANGFUSE_DB_PASSWORD`: Dedicated PostgreSQL password for the `langfuse` role and schema.
- `NEXTAUTH_SECRET`: Secret key used by NextAuth to sign session cookies.
- `SALT`: Salt string used for password hashing.
- `ENCRYPTION_KEY`: 64-character hex value (32 bytes) for encrypting stored credentials at rest.
- `NEXTAUTH_URL`: Canonical public URL of Langfuse (`http://localhost:3050` locally; `https://langfuse.ideaxiom.org` in production). Production deploys update only this value from `LANGFUSE_PUBLIC_URL` in `deployment/config.yaml`.
- `AUTH_DISABLE_SIGNUP`: Disables open account registration on the Langfuse UI (`true`).
- `LANGFUSE_INIT_*`: Optional bootstrap variables to pre-create the organization, project, and administrator user.

#### 7. `openwebui/.env` (Chat Interface)
- `WEBUI_SECRET_KEY`: Encryption secret for Open WebUI sessions and cookies.
- `ENABLE_SIGNUP`: Enables user self-registration (`true`).
- `DEFAULT_USER_ROLE`: Initial role assigned to new signups (`pending` puts them in the admin queue for approval).
- `TASK_MODEL_EXTERNAL`: Model used for title generation and auxiliary tasks (`gpt-6-luna`).
- `ENABLE_CONTEXT_COMPACTION`: Automatically compacts long chat histories to prevent context overflow.
- `CONTEXT_COMPACTION_TOKEN_THRESHOLD`: Token count that triggers chat compaction (e.g. `136000`).
- `OPENWEBUI_LITELLM_BASE_URL`: Internal URL to reach the LiteLLM proxy (`http://litellm:8080/v1`).
- `WEBUI_ADMIN_EMAIL` / `WEBUI_ADMIN_PASSWORD`: Admin user credentials used by automated post-deployment scripts.
- `OPENWEBUI_API_KEY`: Static admin API key for API-driven administration.

---

## 2. Database Initialization

Run the master setup script to provision schemas, users, and tables across `LiteLLM`, `LangGraph`, and `Langfuse`:

```bash
./deployment/db/setup_all_databases.sh
```

Or run individual setup scripts if preferred:
```bash
./deployment/db/setup_litellm_db.sh
./deployment/db/setup_langgraph_db.sh
./deployment/db/setup_langfuse_db.sh
```

---

## 3. Starting Services with deploy.sh (All-in-One Runner)

`deployment/deploy.sh` is the single, fully automated entrypoint for both local development and remote CI/CD deployments. It executes 5 stages:
1. **Stage 1**: Generates missing service `.env` files via `setup_env.sh` and loads `config.yaml` parameters.
2. **Stage 2**: Automatically verifies and initializes PostgreSQL schemas for LiteLLM, LangGraph, and Langfuse.
3. **Stage 3**: Authenticates with GHCR (if credentials are set) and starts all Docker Compose services with quiet, streamlined logging.
4. **Stage 4**: Runs service health checks, polls LiteLLM until ready (up to 3 min), and automatically generates & injects `LITELLM_VIRTUAL_KEY`.
5. **Stage 5**: Automatically generates and syncs `OPENWEBUI_API_KEY`, sets the `INTERNAL_SERVICE_TOKEN` Valve, configures task models, and reconciles assistants. After setting collapsed blocks as the default, the deployment clears saved Off values for existing accounts once per Open WebUI database. Subsequent deployments honor new personal opt-outs.

To start any environment:

```bash
# Local development:
./deployment/deploy.sh dev

# Staging:
./deployment/deploy.sh staging

# Next-dev:
./deployment/deploy.sh next-dev

# Production:
./deployment/deploy.sh prod
```

---

## 4. Manual Deployment Workflow (Optional)

If you prefer to start services step-by-step rather than running `deploy.sh`:

1. **Initialize Databases:**
   ```bash
   ./deployment/db/setup_all_databases.sh
   ```
2. **Start Docker Compose:**
   ```bash
   eval "$(python3 deployment/load_env.py dev)"
   docker compose up -d --build
   ```
3. **Sync Open WebUI Key & Reconcile:**
   ```bash
   ./deployment/update_openwebui_key.sh
   ./deployment/post_deploy/register_idea_pipe.sh
   ./deployment/post_deploy/configure_openwebui.py
   ./deployment/post_deploy/deploy_assistants_openwebui.py
   ```

---

## 5. Automated CI/CD Deployments

In GitHub Actions (`.github/workflows/deploy.yml`), deployments execute:
```bash
./deployment/deploy.sh <environment>
```
This handles loading the environment parameters, restarting services, verifying health, and running the post-deployment Open WebUI reconciliation scripts automatically.


## Production Langfuse HTTPS

Langfuse is available at **https://langfuse.ideaxiom.org**. See
[the deployment and rollback runbook](langfuse-https.md) for DNS, initial
certificate issuance, targeted updates, renewal, validation, and rollback.
