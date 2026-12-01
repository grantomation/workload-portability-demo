# VM build pipelines

Tekton builds both the existing Alpine pair and an **experimental Fedora/Go**
pair on each run. Both use PostgreSQL on the backend and serve the same frontend
UI. The shared Fedora 44 tooling container includes guestfs-tools, qemu-img and
Buildah; Fedora guest images are assembled separately from a minimal installroot.
Each VM produces QCOW2, streamOptimized VMDK and dynamic VHDX artifacts.

## Before building

Deploy the dashboard and assign the Build role. The build cluster needs storage,
an internal image registry, access to the public source and package/image sources,
and virtualization-capable workers for the smoke tests. Setup needs administrative
permissions and grants the pipeline service account privileged SCC access.

Use a published Git revision. The setup scripts and dashboard render source URL
and revision placeholders automatically. See [source configuration](public-source-of-truth.md).

## Run order

These are separate pipelines, not a single automatic seven-stage run. Start them
from the dashboard and wait for each dependency to succeed. Avoid concurrent runs
that change the shared workspace or artifact volume.

| Pipeline | Prerequisites and result |
|----------|--------------------------|
| `1-build-vm-builder-image` | Builds and publishes `golden-builder`; rerun when build tooling changes |
| `2-build-backend-vm` | Requires 1; builds Alpine and Fedora PostgreSQL/Avahi backend disks in parallel |
| `3-build-frontend-vm` | Requires 1; builds Alpine/Node and Fedora/Go frontend disks in parallel |
| `4-vm-tests` | Requires 2 and 3; packages container disks, tests the Alpine pair then the Fedora/Go pair, including real database writes and service-restart recovery |
| `5-deploy-artifact-server` | Requires disk artifacts from 2 and 3; copies files and builds/deploys the artifact server |
| `6-build-migration-components-image` | Requires the artifact volume and exactly one uploaded `*.tar.gz`; builds an additional-component image |
| `7-create-ocp-providers` | Requires dashboard cluster settings and configured target roles; creates MTV OpenShift target Providers |

Pipeline 4 removes test resources after successful tasks and leaves failed-test
resources available for investigation. If an artifact server already exists, it
refreshes all twelve files only after both pairs pass. Test VMs use the build
namespace; the separate Fedora lab VMs and databases are not touched. Run pipeline
5 after upgrading to deploy the website labels for the new experimental files. Pipeline 5 can also fetch `management-ca.crt` from the
configured management endpoint.

Pipeline 7 creates credentials on remote target clusters, including a service
account with cluster-admin privileges, and registers them with MTV. It does not
create the legacy source Provider. Configure that Provider through MTV yourself.

## Additional pipelines

- `dash-build-deploy-lb` builds the load balancer using dashboard cluster settings.
- `dash-onboard-acm-clusters` imports registered OpenShift spokes into the ACM hub.
- `dash-px-license-activate` activates the supplied Portworx license on storage clusters.
- `mtv-target-routes` prepares target-side workload services and routes.

The load-balancer and ACM EventListeners support dashboard-triggered operations.
There is no full-build Git push webhook configured by this release.

## Storage and artifacts

The shared build PVC is `wp-build-workspace` in `workload-portability-build`.
It holds the cloned source, intermediates and `artifacts/` outputs:

- `pw_backend.qcow2`, `pw_backend.vmdk` and `pw_backend.vhdx`
- `pw_frontend.qcow2`, `pw_frontend.vmdk` and `pw_frontend.vhdx`
- `pw_fedora_go_backend.qcow2`, `pw_fedora_go_backend.vmdk` and `pw_fedora_go_backend.vhdx`
- `pw_fedora_go_frontend.qcow2`, `pw_fedora_go_frontend.vmdk` and `pw_fedora_go_frontend.vhdx`

The artifact server uses a separate `wp-artifacts` PVC. Copying uses SHA256 checks
to avoid recopying unchanged files. Its deployment is scaled down around volume
work to avoid conflicting mounts across nodes. ReadWriteOnce restricts writable
mounting to one node, not necessarily one pod.

## Guest construction and networking

`pipelines/scripts/build-vm.sh` downloads the Alpine base, grows a working disk,
installs packages and role-specific files, configures OpenRC services, cleans and
shrinks the filesystem, and exports the three disk formats. It installs the guest
agent, Avahi, platform networking and platform detection alongside the app/database.

`pipelines/scripts/build-fedora-vm.sh` uses the same tooling image to build
`small_fedora/Containerfile`. A separate compilation stage builds `02_workload/go`
from source; the Fedora Go guest contains no Node/npm. The recipe configures
systemd-networkd/resolved, Avahi, SSH, the guest agent and the shared platform
detector, then creates the small UEFI disk. See [Small Fedora](../small_fedora/README.md)
for the recipe and current experimental limitations.

The Alpine network helper explicitly checks for KVM. KVM guests use cluster DNS; other
environments use the legacy mDNS path. Legacy guests retain DHCP by default.
`configure-network-backend.sh` and `configure-network-frontend.sh` provide optional
manual static configuration using `ADDRESS`, `PREFIX`, `NETMASK`, `GATEWAY`, and
`DNS`. They immediately replace eth0 networking, so use them with console access.
The older numbered helpers and `legacy_network.sh` remain in source but are not
embedded by the current builder.

The workload records detected platform labels through `/run/portable-infra` and
`/api/infra`; see [the app reference](workload-app.md).

## Additional component archive

Upload exactly one compatible `*.tar.gz` through the artifact server before
running pipeline 6. The task rejects zero, multiple or empty candidate archives,
preserves the full tree including hidden files, and packages it under
`/migration-components/`. Running the resulting image copies that tree into `/opt`.
No supplier directory name is assumed.

Configure use of that image separately in the installed migration tool. Packaging
success does not prove compatibility, and the pipeline does not patch a source Provider.

## Troubleshooting and scope

Inspect the failed PipelineRun and task logs in the dashboard or OpenShift console.
Missing builder images require pipeline 1; missing disks require 2 and 3. A pending
test VM requires checking virtualization readiness and scheduling on the Build cluster.

The smoke tests exercise the built guests on OpenShift. They do not replace an
end-to-end source transfer and Portworx recovery test on your chosen infrastructure.

## VHDX output

Both variants convert the finalized QCOW2 disk to a dynamic VHDX using
`qemu-img`. Pipeline 4 checks its format and compares its disk contents with the
QCOW2 source; pipeline 5 publishes all twelve disks through the artifact server.
The standalone golden-image builder also produces `pw_alpine.vhdx`.

VHDX is a disk image, not a complete Hyper-V VM export. The guests use UEFI;
boot configuration, Secure Boot settings, guest storage/network drivers and
networking must be validated on the destination hypervisor. The OpenShift smoke
tests boot QCOW2 disks and do not establish Hyper-V boot compatibility.

New artifact PVCs request 10 GiB to accommodate the extra disk formats and
uploaded archives. Existing PVCs are preserved; check their available capacity
and expand them through a supported storage class before publishing if needed.
The build workspace remains 10 GiB; larger customized guests may need more space.
After upgrading, rerun pipeline 1 for the Buildah tooling, then 2 and 3 before
validation or publishing: older outputs do not contain the required Fedora files.
Keep numbered pipeline runs sequential; their internal Alpine/Fedora build tasks
run in parallel. All VMDKs explicitly use `streamOptimized`.
