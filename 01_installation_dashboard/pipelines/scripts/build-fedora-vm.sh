#!/usr/bin/env bash
# Build the experimental Fedora/Go pair from source with the shared VM builder.
set -euo pipefail
: "${REPO_SRC:?}" "${OUTPUT_DIR:?}" "${VM_ROLE:?}"
case "$VM_ROLE" in frontend|backend) ;; *) echo "Invalid VM_ROLE: $VM_ROLE" >&2; exit 1 ;; esac
command -v buildah >/dev/null || { echo 'Re-run pipeline 1 to add Fedora build tools.' >&2; exit 1; }
work=$(mktemp -d)
container=''
image="localhost/fedora-go-${VM_ROLE}:build"
cleanup() {
    if [ -n "$container" ]; then
        buildah --storage-driver=vfs unmount "$container" >/dev/null 2>&1 || true
        buildah --storage-driver=vfs rm "$container" >/dev/null 2>&1 || true
    fi
    rm -rf "$work"
}
trap cleanup EXIT
mkdir -p "$work/context" "$OUTPUT_DIR"
# Exclude local outputs, npm dependencies and Git metadata from the build context.
tar -C "$REPO_SRC" --exclude=node_modules --exclude=__pycache__ \
    -cf - small_fedora 02_workload | tar -C "$work/context" -xf -
# Invalidate this role's previous output before building: a failed rebuild must
# not leave an older Fedora disk eligible for publication.
for format in qcow2 vmdk vhdx; do
    rm -f "$OUTPUT_DIR/pw_fedora_go_${VM_ROLE}.${format}"
done
buildah --storage-driver=vfs bud --isolation=chroot --platform=linux/amd64 \
    --build-arg "VM_ROLE=$VM_ROLE" --build-arg FRONTEND_RUNTIME=go \
    --build-arg VMDK_SUBFORMAT=streamOptimized --target artifacts \
    -t "$image" -f "$work/context/small_fedora/Containerfile" "$work/context"
container=$(buildah --storage-driver=vfs from "$image")
mountpoint=$(buildah --storage-driver=vfs mount "$container")
for format in qcow2 vmdk vhdx; do
    test -s "$mountpoint/small_fedora.${format}"
    cp "$mountpoint/small_fedora.${format}" "$work/pw_fedora_go_${VM_ROLE}.${format}"
    chmod 0644 "$work/pw_fedora_go_${VM_ROLE}.${format}"
done
# Publish only after every format has built and passed the recipe's comparisons.
mv "$work"/pw_fedora_go_* "$OUTPUT_DIR/"
ls -lh "$OUTPUT_DIR"/pw_fedora_go_"${VM_ROLE}".*
