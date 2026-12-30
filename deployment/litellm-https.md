# LiteLLM access and incident recovery

IDEA services reach LiteLLM over Docker DNS at `http://litellm:8080`.
Operators reach the UI and management API through the host's loopback listener.
The production HTTPS hostname and the staging and next-dev `/litellm` routes
return HTTP 403. Keep ports 8030 and 8080 closed at the Jetstream2 security
group and host firewall. Check overrides and other reverse proxies for
additional listeners. The production HTTP-01 route remains available for the
existing certificate renewal job.

## Contain and preserve evidence

Repeat the procedure independently for local development, next-dev, staging
and production. Use each environment's actual checkout and Compose project.
Check the service and project before making changes.

```bash
docker compose ls
docker compose ps -a litellm db nginx
docker compose stop litellm
```

Stopping LiteLLM interrupts model traffic in that environment. Preserve the
original database, logs and container metadata. The following commands create
a private evidence directory outside the checkout and export only the LiteLLM
schema. Keep the dump and logs in restricted incident storage because they can
contain credentials, user data or prompts.

```bash
umask 077
incident_dir="$(mktemp -d "${TMPDIR:-/tmp}/idea-litellm-incident.XXXXXXXX")"
docker compose logs --no-color --timestamps litellm nginx db > "$incident_dir/services.log" 2>&1
docker compose exec -T db sh -ec '
  export PGPASSWORD="$POSTGRES_PASSWORD"
  exec pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -n litellm -Fc
' > "$incident_dir/litellm.dump"
docker compose exec -T db pg_restore --list < "$incident_dir/litellm.dump" +  > "$incident_dir/litellm.contents"
```

Preserve any external proxy and provider audit logs for the same time window.
Review the creation times and ownership of every administrator, virtual key
and guardrail. Keep the LiteLLM dump separate from ordinary backups.

## Rebuild and restrict ingress

Recover from a trusted checkout and image. If filesystem or host compromise
is suspected, rebuild on a clean host. Keep the old service stopped until the
patched build and ingress restrictions are ready. When rehearsing migrations
against an isolated schema copy, include the data from `_prisma_migrations`
so LiteLLM can distinguish existing migrations from new ones. Load the deployment
settings on the Jetstream2 host, substituting `next-dev`, `staging` or `prod`
as appropriate. For a local deployment, retain the Compose files and project
name used for that installation and use `dev` if loading managed settings.

```bash
eval "$(python3 deployment/load_env.py prod)"
docker compose build --pull litellm
docker compose run --rm --no-deps nginx nginx -t
docker compose up -d --no-deps --force-recreate nginx
docker compose up -d --no-deps --force-recreate litellm
docker compose port litellm 8080
curl --fail --silent --show-error http://127.0.0.1:8030/health/liveliness
```

Use a new LiteLLM master key before starting the patched proxy. Rotate its
PostgreSQL and Langfuse credentials and any other secrets available to the
affected container. Keep `LITELLM_DB_PASSWORD`, the password embedded in
`LITELLM_DATABASE_URL`, and the PostgreSQL `litellm` role password in sync.
Maintain network containment during the rebuild, database migrations and
account cleanup. Check that `docker compose port` reports
`127.0.0.1:8030`, that the public LiteLLM routes return 403 and that ordinary
IDEA ingress still works. See [LiteLLM database migrations](https://docs.litellm.ai/docs/proxy/database_migrations).

## Remove unauthorized accounts and keys

Open `http://127.0.0.1:8030/ui/` locally. For each Jetstream2 host, open a
tunnel with your existing SSH access and use `http://127.0.0.1:18030/ui/`.

```bash
ssh -N -o ExitOnForwardFailure=yes -L 127.0.0.1:18030:127.0.0.1:8030 exouser@HOST
```

1. Sign in using a trusted proxy administrator. In **Internal Users**, record
   the full IDs, roles, timestamps and key counts for suspicious users.
   Confirm the owner of each before deleting. Preserve legitimate service and
   bootstrap accounts, including the expected `default_user_id` where used.
2. In **Virtual Keys**, record key IDs or aliases, owners and timestamps.
   Revoke unauthorized or unrecognized keys, including any without a current
   user. Keep known clients working with newly issued scoped keys and revoke
   replaced keys once the clients switch over. Check LangGraph, Open WebUI
   background tasks, PaperQA and the n8n coordinator for dependent keys.
3. Delete the confirmed unauthorized users in **Internal Users**. For API
   administration, LiteLLM accepts `POST /user/delete` with a JSON object
   containing `user_ids`, an array of exact IDs. The endpoint deletes keys
   associated with each deleted user. Verify the result separately in
   **Virtual Keys**. The API also exposes `POST /key/delete` for separate key
   revocation. [Management API](https://docs.litellm.ai/api-reference)
4. Review guardrails, proxy settings, model routes and other administrators.
   Preserve unexpected entries as evidence before removing them. Recheck the
   inventory and review access logs after restart. Apply the same review to
   every database, even if its user list differs from production.

Keep replacement provider credentials in the recovered proxy's `litellm/.env`.
For direct OpenAI, use `https://api.openai.com/v1` as `OPENAI_BASE_URL` and
verify that each enabled upstream model ID is available to that OpenAI project.
Create separate provider credentials for each environment. After recreating
LiteLLM and reloading client configuration, first validate a request through
the private gateway. Keep the provider credential out of LangGraph and n8n.
