# Microsandbox workspace limits and disk expansion

## Workspace limits by environment

[`deployment/config.yaml`](../deployment/config.yaml) sets the regular user workspace defaults. `deployment/deploy.sh` loads the selected profile before starting Compose. `SANDBOX_DISK_MB` is measured in MiB.

| Deployment profile | vCPUs | Memory | Regular workspace disk | `SANDBOX_DISK_MB` |
| --- | ---: | ---: | ---: | ---: |
| Local `dev` | 1 | 1 GiB | 4 GiB | `4096` |
| `next-dev` | 2 | 4 GiB | 12 GiB | `12288` |
| `staging` | 2 | 4 GiB | 10 GiB | `10240` |
| `prod` (`main`) | 2 | 4 GiB | 25 GiB | `25600` |

An Open WebUI user has one regular microVM workspace shared across chats. The limit covers the guest's writable root, including `/workspace`, `/outputs`, and guest-installed software. The read-only shared data mount at `/app/data` is backed by a separate Docker volume. Ext4 metadata and reserved blocks reduce the capacity visible in `df` below the configured virtual disk size.

Public integration sessions normally use up to 10 GiB. An unset or blank `SANDBOX_INTEGRATION_DISK_MB` uses the smaller of the regular workspace setting and `10240` MiB. An explicit value in `sandbox_service/.env` takes precedence. Keep LangGraph's `IDEA_INTEGRATION_VM_DISK_MIB` aligned with the effective integration disk size so `IDEA_INTEGRATION_MAX_RESERVED_DISK_MIB` accounts for retained disks correctly. [Integration sandbox setup](Integration-Live-Streaming.md#configure-the-idea-integration-account-and-sandboxes)

## Existing workspaces

IDEA passes the disk setting when creating a microVM. Existing workspace disks keep their current size when the service is redeployed or the VM reconnects. Expanding them is a separate maintenance operation. The production rollout expanded all 12 existing regular workspaces to 25 GiB, following the next-dev rollout to 12 GiB. Both rollouts verified pre-resize disk snapshots, guest capacity, and saved workspace data. Public integration workspaces were outside the expansion.

IDEA currently pins Microsandbox 0.7.2 and builds a patched native Python SDK. Use that installed SDK for production workspace operations so it can track runtime process identity across container restarts. The runtime supports in-place growth for stopped managed OCI disks. Some running disks can grow live, but a dry run can report live support before the guest rejects older ext4 resize metadata. One production workspace needed the offline path for this reason. [Sandbox service build](../sandbox_service/Dockerfile) · [Pinned resize implementation](https://github.com/superradcompany/microsandbox/blob/60d4dc8a436fb9365491567ec21d073e924e3c6d/sdk/rust/lib/sandbox/modify.rs)

### Operator procedure

1. Identify the regular workspaces by their Open WebUI user IDs. Record their current status and managed root-disk size. Leave public integration sessions, test fixtures, and disks already at the target out of the operation.
2. Check free space on the filesystem backing `idea_microsandbox_data`. The disks are sparse and can grow up to their virtual limits. Leave room for growth, rollback snapshots, and temporary files used by disk or snapshot operations. Use actual free space and disk usage on the target host when planning batches.
3. Start with a disposable test workspace. For real workspaces, process a small batch at a time. Wait for active jobs to finish and capture a baseline of file checksums and metadata for `/workspace` and `/outputs`. Stop each affected VM gracefully. A stop clears in-memory kernel state and preserves saved files. Keep the VM stopped through the resize and guard against a concurrent start.
4. Take a disk snapshot with recorded integrity and verify it before changing the disk. Keep the verified snapshot in restricted storage with its workspace identity and original size.
5. Dry-run the in-place resize to the desired size, then apply it to the stopped managed disk. Start the same workspace and verify its persisted configuration, guest filesystem capacity, saved file checksums and metadata, and the workspace user's ability to write. If a check fails, stop the batch and retain the snapshot for recovery.
6. Check the sandbox service health and confirm the final workspace inventory. Retain the backups under the deployment's backup policy.

The bulk `interpreter_kernel/refresh_sandboxes.sh` command deletes writable workspace state. Reserve it for disposable developer workspaces. Use the in-place procedure above for disk expansion. [Sandbox lifecycle and recovery](Sandbox-Lifecycle-Recovery.md)

### Disposable growth smoke test

Run from the repo root on a KVM-enabled Compose host. This creates a disposable 10 GiB microVM, grows it to the requested size, checks capacity and data across restarts, and removes it after a successful run. Omit `-- 25` to test growth to 12 GiB.

```bash
docker compose exec -T sandbox bash -s -- 25 < sandbox_service/test_workspace_disk_growth.sh
```

The resource-limit and integration sandbox unit tests verify the deployment defaults and integration fallback independently of KVM.

```bash
python3 -m unittest \
  sandbox_service/test_resource_limits.py \
  sandbox_service/test_integration_sandboxes.py
```

The [earlier 0.6.6 handoff](https://github.com/uhsealevelcenter/IDEA/blob/83c7d980efcff9576086b1a9a05cccfa106e0d90/docs/Microsandbox-Limits-Handoff.md) contains the original resource sizing and GPU assessment.
