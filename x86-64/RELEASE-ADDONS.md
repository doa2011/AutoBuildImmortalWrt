# ImmortalWrt x86-64 UEFI 25.12.2 release add-ons

The separate test workflow inherits the validated 25.12.2 ImageBuilder and uses
the 1 GiB SquashFS layout, Docker, and the original 25.12.2 applications. It
adds the v4-compatible SoftEther server panel and a project Release updater.
No production Release is uploaded or modified by this workflow.

## Factory defaults and preserved upgrades

- Fresh multi-port install uses LAN `192.168.99.1`; single-port still uses DHCP.
- The fresh image does not broaden WAN ingress or change the base root password.
  It disables automatic startup of the unconfigured VPN server. It does not open
  VPN ports. Configure and restrict port access intentionally in the firewall.
- If either native sysupgrade backup file is present, a preinit hook marks the
  boot before restoration. The custom factory script then skips its network,
  firewall, authentication and service changes. Standard package migrations
  may still run. This does not preserve arbitrary files or guarantee that
  container data/third-party packages survive; back those up separately.

## Publishing a stable update

The in-image updater ignores the legacy rolling `Autobuild-x86-64` tag,
pre-releases and other firmware families. It considers stable tags in the form
`x86-64-v<major>.<minor>.<patch>-r<build>` published in this repository. A
matching UEFI SquashFS firmware asset and `upgrade-safe-x86-64.json` must be
uploaded together. The tested marker is generated only after successful
fresh-boot and preserved January-to-candidate boot regression and includes
the exact SHA-256 for the candidate. It is not a standalone cryptographic
signature; trust is scoped to this repository's HTTPS release metadata.
Do not change or reuse a version tag for different image bytes.

The release version must be greater than the immutable installed build ID.
The updater validates release metadata, the platform and on-device partition
layout, and the downloaded hash before allowing explicit confirmation.
It never uses forced or whole-disk upgrade. A test workflow artifact is not
a stable release, so the online updater does not offer it.
