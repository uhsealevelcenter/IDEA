# LiteLLM incident response and hardening

IDEA uses LiteLLM as a gateway between application services and model providers. The gateway stores the credentials it needs to call upstream providers and issues separate virtual keys to IDEA components. This document records the December 2026 hardening work, the evidence that prompted it, and the checks used to bring the gateway back into service.

## What prompted the response

The team investigated unexpected model usage and found active, unrecognized LiteLLM administrator accounts in staging and production. Some had virtual keys. These records were consistent with unauthorized gateway administration. The account creator, route of compromise, and any upstream credential retrieval remain unconfirmed.

The affected deployments used LiteLLM `v1.101.0` with PostgreSQL and internet-facing gateway routes. LiteLLM disclosed a critical privilege escalation that could be reached without an IDEA login or a valid proxy credential. The companion advisory describes how a proxy administrator could gain access to the proxy process and its environment, including any provider credentials loaded there. We treated credentials available to the gateway as potentially exposed and contained the deployments before resuming model traffic. [Unauthenticated takeover advisory](https://github.com/BerriAI/litellm/security/advisories/GHSA-pr9m-xfj5-j534) · [Proxy administrator and credential exposure advisory](https://github.com/BerriAI/litellm/security/advisories/GHSA-w3rf-r5cc-8jcg)

## Containment and evidence

We preserved copies of the LiteLLM PostgreSQL schema, gateway logs, and relevant service configuration in restricted incident storage. We stopped the affected proxies and closed the public LiteLLM routes on the managed deployments. That interrupted model-backed requests while allowing the other IDEA services to continue running.

After verifying backups, we removed the confirmed unauthorized administrators and their attached virtual keys. We checked each LiteLLM database independently for administrators, virtual keys, and stored guardrails. The cleanup targeted the LiteLLM schema and preserved other IDEA database schemas. The account and log evidence remains useful for correlating the incident with provider-side usage.

## Gateway and credential changes

| Control | Implementation |
| --- | --- |
| Patched proxy | The Docker build pins the unified LiteLLM `v1.116.0` image by digest. The unified image includes PostgreSQL support. |
| Private API and administration | IDEA services use the internal Docker network. The host publishes the proxy on loopback for administrative access through SSH. Public Nginx routes for LiteLLM return HTTP 403. |
| Rotated secrets | We rotated the LiteLLM master key and the dedicated PostgreSQL role password in each installation. We verified the old database password was rejected over a connection that required password authentication. |
| Scoped virtual keys | We revoked the pre-rotation virtual keys and issued scoped replacements for verified LangGraph, Open WebUI, and n8n consumers. Open WebUI reconciliation now installs a virtual key for its task model. |
| Provider access | The old provider credentials were revoked or retired. The recovered gateway reads its upstream credential from the service-local `litellm/.env`. Applications authenticate to LiteLLM with their virtual keys. |

Changing an image leaves the gateway database intact. Account review, key revocation, and credential rotation are separate recovery steps. The [operator recovery procedure](../deployment/litellm-https.md) describes those steps and the private administrative access path. [LiteLLM release v1.116.0](https://github.com/BerriAI/litellm/releases/tag/v1.116.0)

## Codex and model routing

IDEA delegates coding tasks to Codex inside the user's isolated microVM. A short-lived relay carries model requests over the existing sandbox connection. The sandbox service forwards only the permitted Responses and model-list routes to private LiteLLM. A temporary bearer token authenticates the guest's loopback requests. The dedicated LiteLLM virtual key stays with the IDEA services outside the microVM.

The Codex provisioning command issues a virtual key for the configured Codex model with a default **US$5 daily budget**, request rate and concurrency limits, and a restricted route list. An independent virtual key keeps Codex usage measurable and allows operators to revoke access without replacing the other services' keys. The Advanced IDEA agent uses `gpt-6.2-sol`, and existing model allowlists were updated to match. The [Codex integration guide](Codex-Integration.md) describes provisioning and validation.

## Verification before promotion

1. Confirm that the running proxy uses the pinned image and answers its internal health endpoint. Verify that the deployed gateway paths return HTTP 403 through the public reverse proxy.
2. Verify that applications use current virtual keys and that the expected models are available to their keys. Validate upstream inference separately from proxy health.
3. Run an authenticated IDEA chat against a disposable workspace and explicitly request a read-only Codex delegation. Check that IDEA emits the Codex start and success events and returns a marker read from the workspace. Remove the test workspace afterward.
4. Repeat the checks for each environment before promoting the next branch. Keep operational evidence, deployment credentials, and raw logs in restricted storage.

The next-dev smoke test completed through IDEA's chat-run API. The Codex delegate read a marker from a disposable microVM workspace and returned it through IDEA. The test workspace was removed after verification.
