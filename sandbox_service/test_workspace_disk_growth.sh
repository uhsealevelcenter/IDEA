#!/usr/bin/env bash
# Run inside the sandbox service on a KVM host, using its configured guest image.
# From the Compose host, pass this script to docker compose exec -T sandbox bash -s.
set -euo pipefail

: "${SANDBOX_IMAGE:?Set SANDBOX_IMAGE to the IDEA guest image}"
target_gib=${1:-12}
if [[ ! $target_gib =~ ^[1-9][0-9]*$ ]] || (( target_gib <= 10 )); then
    echo 'Specify a target size in whole GiB greater than 10.' >&2
    exit 1
fi
name="idea-disk-growth-$(cat /proc/sys/kernel/random/uuid)"
gib=$((1024 ** 3))

msb() {
    command msb "$@" </dev/null
}

msb --version
modify_help=$(msb modify --help)
if [[ $modify_help != *--root-disk* ]]; then
    echo 'The installed msb CLI does not support --root-disk on modify.' >&2
    exit 1
fi

echo "Creating disposable workspace $name"
msb create "$SANDBOX_IMAGE" --name "$name" --cpus 1 --memory 1G --root-disk 10G

finish() {
    local status=$?
    if (( status )); then
        msb stop "$name" --timeout 30 || true
        echo "Test failed. Retained disposable workspace $name for inspection." >&2
    fi
}
trap finish EXIT

workspace_init=$(python -c 'from msb_sandbox import WORKSPACE_INIT_COMMAND; print(WORKSPACE_INIT_COMMAND)')
msb exec "$name" --no-tty --quiet --user root -- sh -c "$workspace_init"

guest() {
    msb exec "$name" --no-tty --quiet --user user -- "$@"
}

guest sh -ceu '
    umask 027
    mkdir /workspace/resize-check /outputs/resize-check
    dd if=/dev/urandom of=/workspace/resize-check/input.bin bs=1M count=16 status=none
    printf "saved result\n" > /outputs/resize-check/result.txt
    ln /workspace/resize-check/input.bin /workspace/resize-check/hard-link
    ln -s /outputs/resize-check/result.txt /workspace/resize-check/result-link
    sync
'

fingerprint() {
    guest sh -ceu '
        sha256sum /workspace/resize-check/input.bin /outputs/resize-check/result.txt
        stat -c "%n %a %u %g" /workspace/resize-check/input.bin /outputs/resize-check/result.txt
        test /workspace/resize-check/input.bin -ef /workspace/resize-check/hard-link
        readlink /workspace/resize-check/result-link
    '
}

capacity() {
    guest sh -ceu 'df -B1 --output=size /workspace | awk "NR == 2 {print \$1}"'
}

before=$(capacity)
if [[ ! $before =~ ^[0-9]+$ ]] || (( before < 9 * gib || before > 10 * gib )); then
    echo "Expected a 10 GiB disk before resize, found ${before:-no capacity} bytes." >&2
    exit 1
fi
saved=$(fingerprint)

msb stop "$name" --timeout 30
msb modify "$name" --root-disk "${target_gib}G" --dry-run
msb modify "$name" --root-disk "${target_gib}G"
msb start "$name"

after=$(capacity)
if [[ ! $after =~ ^[0-9]+$ ]] || (( after < (target_gib - 1) * gib || after > target_gib * gib || after <= before )); then
    echo "Expected a $target_gib GiB disk after resize, found ${after:-no capacity} bytes." >&2
    exit 1
fi
[[ $(fingerprint) == "$saved" ]]
guest sh -ceu 'printf "writable after resize\n" > /workspace/resize-check/after.txt'

msb stop "$name" --timeout 30
msb start "$name"
[[ $(capacity) == "$after" && $(fingerprint) == "$saved" ]]
guest sh -ceu 'test "$(cat /workspace/resize-check/after.txt)" = "writable after resize"'

msb stop "$name" --timeout 30
msb remove "$name"
printf 'Workspace grew from %s to %s bytes. Files, permissions, and links survived both restarts.\n' "$before" "$after"
