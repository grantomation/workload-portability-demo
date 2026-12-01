# Small Fedora on ARO

A separate experiment that builds a minimal Fedora 44 filesystem from an explicit
package list, assembles a UEFI disk, and boots it with OpenShift Virtualization.
The base build measures the OS alone. Separate frontend/backend builds install
the same application and database schema as Alpine; see [workload tests](#frontend-and-backend).
It does not modify the Alpine pipelines or their artifact storage.

Recovered from `old_wandering_workload_private`, commit `b7c7b29` (30 October
2026). [Historical notes](HISTORY.md) contain the original measurements and local
Podman workflow. Current builds resolve Fedora packages again, so sizes may differ.

## Build and test

Run from this repository's root, already logged in to ARO as an administrator.
OpenShift Virtualization, a functioning internal registry, x86_64 VM-capable
workers, and outbound access to Fedora registries/package repositories are needed.
The existing ARO Build-role setup supplies the cluster components.

These commands upload local files directly. No commit, push or PR merge is needed.
Stop if a command fails.

```sh
# Isolated namespace, image stream, binary BuildConfig and test service account.
oc apply -f small_fedora/aro/build.yaml

# The test pod installs SSH tools as root; grant only its dedicated account anyuid.
oc adm policy add-scc-to-user anyuid -z small-fedora-test -n small-fedora-lab

# Build the rootfs, QCOW2/VMDK/VHDX disks and containerDisk image on ARO.
oc start-build small-fedora -n small-fedora-lab --from-dir=. --follow --wait

# Boot the base image with UEFI, Secure Boot off, one vCPU and 1 GiB RAM.
oc apply -f small_fedora/aro/vm.yaml
oc wait vm/small-fedora -n small-fedora-lab --for=condition=Ready --timeout=10m

# Test inside the guest over SSH.
oc apply -f small_fedora/aro/test.yaml
oc logs -f job/small-fedora-test -n small-fedora-lab --pod-running-timeout=5m
oc wait job/small-fedora-test -n small-fedora-lab --for=condition=Complete --timeout=30s
```

The build checks QCOW2 consistency and compares the VMDK/VHDX contents against
QCOW2. It publishes `small-fedora:latest` in the lab's internal image stream.
The image contains `/disk/small_fedora.qcow2` and
`/artifacts/small_fedora.{vmdk,vhdx}`. It is a containerDisk image, not a runnable
application container or a deployment to the existing artifact website.

The test must print:

```text
PASS: Fedora UEFI boot, services, writable disk, free space, DHCP, DNS and SSH
```

It fails on SSH timeout, unhealthy systemd, failed units, missing core services,
less than 32 MiB root free space, write failure, missing guest IPv4 or failed DNS.
The DNS test resolves the cluster's internal Kubernetes service, not an external
website. The guest imports DHCP DNS servers and search domains (`UseDomains=yes`)
so systemd-resolved routes `cluster.local` names to cluster DNS. A Ready VM alone
is not a passing guest test.

The VM uses an ephemeral containerDisk: guest writes are discarded when its VMI
is recreated. This test does not establish persistent workload/data migration,
VMware boot or Hyper-V boot compatibility. The baked-in demo login is
`root` / `openshift`, matching the recovered experiment.

## Inspect a failure

```sh
oc get builds,pods,vm,vmi,jobs -n small-fedora-lab
oc logs -f bc/small-fedora -n small-fedora-lab
oc logs job/small-fedora-test -n small-fedora-lab
oc describe vmi small-fedora -n small-fedora-lab
oc get events -n small-fedora-lab --sort-by=.lastTimestamp
```

If `virtctl` is installed, `virtctl console small-fedora -n small-fedora-lab`
opens the guest serial console (Ctrl+] exits).

## Rebuild and retest

A new image does not replace an already-running VM disk. Delete only the lab VM
and test job before repeating the build-and-test commands above. Keep the service
and namespace:

```sh
oc delete job small-fedora-test -n small-fedora-lab --ignore-not-found
oc delete vm small-fedora -n small-fedora-lab --ignore-not-found --wait=true
oc wait --for=delete vmi/small-fedora -n small-fedora-lab --timeout=2m
```

## Local workflow

The recovered `boot-test.sh` is for local QEMU testing and remains separate from
the ARO Job. To use the old rootfs-to-disk workflow, build the `rootfs` target:

```sh
podman build --target rootfs --platform linux/amd64 -t localhost/small-fedora-rootfs -f small_fedora/Containerfile .
```

Without `--target rootfs`, the Containerfile now builds the final containerDisk.
The ARO smoke-test Job is the acceptance check for this branch; the historical
local boot log is not evidence of a successful new ARO build.

## Cleanup

When finished, this removes only the experiment, including its images and VM:

```sh
oc delete namespace small-fedora-lab
```

## Frontend and backend

These builds use the canonical `02_workload/` app and platform detector, with
Fedora systemd units replacing Alpine OpenRC services. The frontend listens on
80; PostgreSQL listens on 5432. OpenShift uses `pw-backend-svc` Service DNS;
on non-KVM hypervisors the frontend resolves `pw-backend-svc.local` through Avahi.
The backend advertises that hostname. The Fedora detector service sets
`K8S_API=https://kubernetes.default.svc.cluster.local`: unlike Alpine's resolver,
Fedora's nss-resolve does not expand the dotted `kubernetes.default.svc` name
with DHCP search domains. The shared detector script itself is unchanged.
Database initialization and seed use the
same `todo` database/user and stops schema. The seed is idempotent on each boot.
Role disks get 256 MiB requested free-space headroom instead of the base's 64 MiB.

Run from the repo root. Binary builds now use the repo-root context so both the
Fedora recipes and the original application source are available to the build.

```sh
oc apply -f small_fedora/aro/build.yaml
oc adm policy add-scc-to-user anyuid -z small-fedora-test -n small-fedora-lab
oc apply -f small_fedora/aro/workload-builds.yaml
oc start-build small-fedora-backend -n small-fedora-lab --from-dir=. --follow --wait
oc start-build small-fedora-frontend -n small-fedora-lab --from-dir=. --follow --wait
oc apply -f small_fedora/aro/workload-vms.yaml
oc wait vm/small-fedora-backend vm/small-fedora-frontend -n small-fedora-lab --for=condition=Ready --timeout=10m
oc create configmap small-fedora-workload-tests -n small-fedora-lab --from-file=small_fedora/aro/test-workload.py --dry-run=client -o yaml | oc apply -f -
oc apply -f small_fedora/aro/workload-test.yaml
oc logs -f job/small-fedora-workload-test -n small-fedora-lab --pod-running-timeout=5m
oc wait job/small-fedora-workload-test -n small-fedora-lab --for=condition=Complete --timeout=30s
oc get route small-fedora-app -n small-fedora-lab -o jsonpath='https://{.spec.host}{"\n"}'
```

Stop on failure. Each role is a separate image stream; both contain QCOW2, VMDK
and VHDX disks, using the same internal filenames as the base image. The test
creates a uniquely named map stop, verifies it directly in PostgreSQL, checks it
survives database/frontend service restarts, then deletes only that test stop.
It also checks guest services, cluster DNS, local Avahi announcements, HTML and
platform labels. This does not test cross-VM multicast discovery on VMware or
MTV/Portworx migration. VMware static-network helper parity is still outstanding.

These lab VMs still use ephemeral containerDisks: service restarts retain data,
but deleting/recreating a VM discards it. Persistent workload/DR testing requires
persistent disks. For reruns, delete `job/small-fedora-workload-test` before
applying its manifest again. After rebuilding images, delete both lab workload
VMs and wait for their VMIs to disappear before applying `workload-vms.yaml`.
The base `small-fedora` VM and the Alpine demo are separate resources.

## Numbered pipeline integration (experimental)

The regular workflow builds **both** Alpine and Fedora on every run; no variant
selection is needed. Run pipeline 1 again after updating the pipeline definitions,
since the shared `golden-builder` now includes Buildah. Then run pipeline 2
(backend), 3 (frontend), 4 (tests), and 5 (artifact server). Run numbered pipelines
sequentially because they share a source workspace. Within each of pipelines 2
and 3, the Alpine and Fedora builds run in parallel.

Fedora uses the same builder container to run this directory's multi-stage
Containerfile. It compiles `02_workload/go` from source, installs no Node/npm in
the Go guest, retains PostgreSQL on the backend, and reuses the existing public
UI, platform detector and DNS/mDNS launcher. The standalone lab recipe still
defaults to Node; use `--build-arg FRONTEND_RUNTIME=go` for the pipeline variant.

| Variant | Frontend filename stem | Backend filename stem |
|---|---|---|
| Alpine (existing) | `pw_frontend` | `pw_backend` |
| Fedora/Go (experimental) | `pw_fedora_go_frontend` | `pw_fedora_go_backend` |

Each stem has `.qcow2`, `.vmdk` and `.vhdx` outputs. All VMDKs use
`streamOptimized`; VHDX uses dynamic allocation. Pipeline 4 validates all twelve
files and disk-content equivalence, tests the Alpine pair, then replaces only
that smoke-test pair with Fedora/Go in the build namespace. The Fedora checks
cover UEFI, services, DNS, Avahi, HTML/API, platform detection, direct PostgreSQL
writes and data surviving service restarts. Successful runs clean up the test
VMs; failed runs retain them for diagnosis. The separate `small-fedora-lab` and
`small-fedora-go-lab` VMs are not involved.

Publishing copies all twelve files to the existing `wp-artifacts` storage.
The website groups the Fedora files under explicit experimental labels. An
already deployed artifact server receives new disk files after pipeline 4;
run pipeline 5 to rebuild the website with its new section labels. Existing
Alpine download names and manually uploaded migration files are preserved.

To build the same Fedora artifacts locally (no cluster changes):

```sh
podman build --platform linux/amd64 --target artifacts \
  --build-arg VM_ROLE=frontend --build-arg FRONTEND_RUNTIME=go \
  -t localhost/fedora-go-frontend -f small_fedora/Containerfile .
```

Repeat with `VM_ROLE=backend` for the PostgreSQL disk. The `artifacts` target
contains `/small_fedora.qcow2`, `/small_fedora.vmdk`, and `/small_fedora.vhdx`;
the pipeline gives them the variant/role names above when exporting them.

## Runtime cleanup and Go evaluation

`trim-runtime.sh` removes npm after dependency installation, leftover shell
completions/docs/build metadata, unused SASL database administration commands,
and unused PostgreSQL replication/major-upgrade commands. It preserves shared
libraries, licences, TLS trust, SSH, VMware/KVM drivers, PostgreSQL backup/restore
tools, and the application. A copy of the trimming script is retained in
`/usr/share/small-fedora/` alongside the package inventory, since file-level
removal is not represented by RPM package names.

Managed-home, system extension, portable-service, system-update, TPM-clear and
pstore services are disabled and masked where installed. The homed, portabled
and sysupdate executables are removed. NSS/PAM's userdbd/logind integration,
network-online, Avahi, the guest agent and core system services remain.

The Go server under `../02_workload/go/` is used by the **experimental Fedora
pipeline build**. It serves the existing browser UI and uses the existing
PostgreSQL schema over TCP. Its binary retains symbols for later OneAgent
evaluation. The shared Alpine/Node application remains unchanged. The
Go server relies on the existing Fedora launcher for mDNS/Service DNS selection;
it does not implement Node's `--dev` mode or implicit hostname fallback. It
also bounds HTTP/database operations and returns a different health response
during initial database connection. Fedora remains experimental; Alpine remains available.

Measurements on 1 December 2026, with the same 256 MiB role headroom:

| Image | Virtual disk MiB | Raw allocated MiB | QCOW2 MiB | VMDK MiB |
|---|---:|---:|---:|---:|
| Original Node frontend | 513 | 123 | 107 | 119 |
| Trimmed Node frontend | 496 | 115 | 102 | 111 |
| Trimmed Go frontend | 422 | 93 | 82 | 89 |
| Original PostgreSQL backend | 471 | 111 | 100 | 107 |
| Trimmed PostgreSQL backend | 466 | 108 | 98 | 104 |

These earlier VMDK measurements used `monolithicSparse`; pipeline VMDKs now
use `streamOptimized`, so their download sizes differ. File sizes are rounded. Raw allocation is a build measurement, not a promise
about VMware/MTV transfer volume. The Go binary is 10,136,308 bytes (9.67 MiB),
replacing the approximately 79 MiB libnode and 5 MiB app dependency tree after
npm removal. Shared libraries were retained conservatively in the evaluation
rootfs; its inherited RPM inventory still lists Node and is not a release SBOM.

Reproduce the local runtime comparison from the repo root (Podman required):

```sh
for role in frontend backend; do
  podman build --platform linux/amd64 --build-arg VM_ROLE="$role" \
    --target rootfs -t "localhost/small-fedora-${role}-trimmed-rootfs" \
    -f small_fedora/Containerfile . || exit 1
done
mkdir -p build-output/go-evaluation
podman run --rm -v "$PWD/02_workload/go:/src" \
  -v "$PWD/build-output/go-evaluation:/out" -w /src \
  docker.io/library/golang:1.26-alpine sh -ec \
  'go mod download; go vet ./...; CGO_ENABLED=0 GOOS=linux GOARCH=amd64 go build -trimpath -o /out/portable-workload-go .'
podman build --platform linux/amd64 -t localhost/small-fedora-go-evaluation-rootfs \
  -f small_fedora/evaluation/go-server/Containerfile build-output/go-evaluation
python3 tests/fedora-go-evaluation.py
podman build --platform linux/amd64 -t localhost/small-fedora-go-evaluation-disk \
  -f small_fedora/evaluation/go-server/disk.Containerfile .
```

The comparison test uses disposable local containers and a real PostgreSQL
database. It checks matching HTML, platform refresh, input validation, coordinate
clamping, colours, direct SQL persistence, recovery from a database outage,
application restart and deletion. It uses a restart policy matching the VM's
service: the Node server can exit on an idle PostgreSQL connection error.
`tests/fedora-trimmed-boot.py` separately checks real UEFI boot, SSH, DNS, healthy
services and the masks using disposable QEMU snapshots. Local emulated boot
timings are not comparable to ARO's hardware-assisted boot timings. These checks
do not establish VMware boot, MTV migration or OneAgent instrumentation.

### Running the Go evaluation on ARO

The `go-evaluation-*` manifests use the separate `small-fedora-go-lab`
namespace. The binary BuildConfigs package already-built/tested QCOW2 files
from `build-output/go-evaluation/aro-{frontend,backend}` into containerDisks;
they do not compile the application. Each input directory contains a
`Containerfile` with `FROM scratch` and
`COPY --chown=107:107 small_fedora.qcow2 /disk/small_fedora.qcow2`.
Use the Go frontend disk and the trimmed PostgreSQL backend disk respectively.

The route is `small-fedora-go-app`; the original Node route and database remain
in `small-fedora-lab`. These are separate databases. The same workload Job tests
real guest services and CRUD/restart recovery against the Go app. Both Go-lab
VMs use `runStrategy: Always` and are left running for interactive inspection.
Their containerDisks remain ephemeral: recreating the VM instance discards
guest writes.

```sh
oc apply -f small_fedora/aro/go-evaluation-builds.json
oc start-build small-fedora-frontend -n small-fedora-go-lab --from-dir=build-output/go-evaluation/aro-frontend --follow --wait
oc start-build small-fedora-backend -n small-fedora-go-lab --from-dir=build-output/go-evaluation/aro-backend --follow --wait
oc apply -f small_fedora/aro/go-evaluation-vms.yaml
oc wait vm/small-fedora-frontend vm/small-fedora-backend -n small-fedora-go-lab --for=condition=Ready --timeout=10m
oc adm policy add-scc-to-user anyuid -z small-fedora-test -n small-fedora-go-lab
oc create configmap small-fedora-workload-tests -n small-fedora-go-lab --from-file=small_fedora/aro/test-workload.py --dry-run=client -o yaml | oc apply -f -
oc apply -f small_fedora/aro/go-evaluation-test.yaml
oc logs -f job/small-fedora-workload-test -n small-fedora-go-lab --pod-running-timeout=5m
oc wait job/small-fedora-workload-test -n small-fedora-go-lab --for=condition=Complete --timeout=30s
oc get route small-fedora-go-app -n small-fedora-go-lab -o jsonpath='https://{.spec.host}{"\n"}'
```

### Smaller database assessment

For a few KB of application data, PostgreSQL's runtime, catalogue and WAL
overhead dominate. SQLite is a good smaller candidate if SQL-server compatibility
isn't part of the demonstration. To retain two VMs, run a small Go data service
with a local SQLite file on the backend VM; the frontend calls that service over
HTTP. This retains a network dependency, transactional persistence and recovery,
but replaces PostgreSQL's port/protocol and changes the monitoring integration.
SQLite's own documentation describes this
[application-specific server pattern](https://www.sqlite.org/whentouse.html).
Do not place the SQLite file on a network share between the VMs.

Fedora's current SQLite shared-library package is approximately 1.6 MiB; the
backend service, driver and database file must be counted too. For comparison,
repo metadata reports Firebird at about 36 MiB and MariaDB server at about
78 MiB before their dependencies. Neither is an obvious size win over the
current PostgreSQL build. No database replacement has been implemented.
