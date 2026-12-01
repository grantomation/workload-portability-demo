# Measurement image, using exactly the same disk builder/headroom as Node.
FROM localhost/small-fedora-go-evaluation-rootfs:latest AS rootfs
FROM registry.fedoraproject.org/fedora:44 AS builder
COPY --from=rootfs / /rootfs/
COPY small_fedora/build-disk.sh /usr/local/bin/build-disk.sh
RUN ROOTFS=/rootfs OUTPUT_DIR=/out ROOT_FREE_MB=256 bash /usr/local/bin/build-disk.sh \
    && qemu-img check /out/small_fedora.qcow2 \
    && qemu-img compare -f qcow2 -F vmdk /out/small_fedora.qcow2 /out/small_fedora.vmdk
FROM scratch
COPY --from=builder /out/ /out/
