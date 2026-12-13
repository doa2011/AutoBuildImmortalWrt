# Project Release upgrades (x86 UEFI)
LuCI: **系统 → 在线升级（项目 Release）**. Check, download/verify, and flash are deliberately separate. Flash requires typing the exact target build tag and confirming an exported backup. No timer, automatic flashing, arbitrary URL, or force option is present.

The image build must write its exact project tag, for example `x86-64-v25.12.2-r1`, as a newline-terminated single line to `/etc/immortal-release/build-id` inside the squashfs. Runtime reads the immutable `/rom/etc/immortal-release/build-id` and matching distribution identity from `/rom/etc/openwrt_release`; restoring overlay files cannot direct the updater to another build or target. Missing, unexpected, or unsupported local identity fails closed.

Only public, non-prerelease releases in `doa2011/AutoBuildImmortalWrt` tagged `x86-64-v<major>.<minor>.<patch>-r<project-build>` may be offered. Upstream semver and project build are compared numerically, in that order. The rolling `Autobuild-x86-64` release, other targets, and Actions artifacts cannot be installed through this updater. A normal staged build can include this menu before any qualifying release exists.

Each eligible Release must contain exactly one matching `immortalwrt-<major>.<minor>.<patch>-x86-64-generic-squashfs-combined-efi.img.gz` and one `upgrade-safe-x86-64.json` asset. GitHub's HTTPS API must report byte counts and `sha256:` digests for both. A candidate is rejected if these change between the initial check and download or final confirmation.

The release automation must only attach a marker like the following after the **same image bytes** have passed the January UEFI preserve-config migration gate (normal sysupgrade without force, preserves LAN, WAN, firewall and root state):
```json
{
  "schema": 1,
  "tag": "x86-64-v25.12.2-r1",
  "archive_sha256": "<64 lowercase hex>",
  "target": "x86/64",
  "rootfs": "squashfs",
  "boot": "efi",
  "keep_config": true,
  "test": "uefi-24.10.4-preserve-config-v1"
}
```
The marker is trusted through the pinned project repository, TLS, and GitHub asset metadata; this is not an independent offline signing system. Keep publisher access protected. Do not publish a marker for the old image, a forced upgrade, or a test branch without a passing gate.

The updater requires space in tmpfs and actual available RAM for the compressed image plus 64 MiB. Native firmware validation must allow a config backup, and the x86 partition comparison must not report a difference. A completed compatibility check does not back up Docker data, verify a specific ISP login, or retain third-party packages that are not in the destination image.

Offline harness from the staging directory: `python3 tests/test_release_updater.py`. This simulates the GitHub and sysupgrade dependencies; it never writes a real disk. Keep hardware reboot/retention claims separate from this mock verification.
