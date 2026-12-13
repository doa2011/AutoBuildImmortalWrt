#!/usr/bin/env python3
"""Isolated tests. No network, real firmware, router filesystem, or real flash."""
from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
import unittest

BASE = Path(__file__).resolve().parent.parent
PKG = BASE / "package/addons/luci-app-immortal-release"
BACKEND = PKG / "root/usr/libexec/rpcd/immortal_release"
LIB = PKG / "root/usr/share/immortal-release"
CURRENT = "x86-64-v25.12.2-r1"
TARGET = "x86-64-v25.12.2-r2"
UBUS = "https://api.github.com/repos/doa2011/AutoBuildImmortalWrt/releases"
URL = "https://github.com/doa2011/AutoBuildImmortalWrt/releases/download"

def h(data):
    return hashlib.sha256(data).hexdigest()

def release(tag, image, marker):
    v = re.search(r"-v([.\d]+)-r", tag)[1]
    def asset(name, data):
        return dict(name=name, size=len(data), digest="sha256:"+h(data),
                    state="uploaded", browser_download_url=f"{URL}/{tag}/{name}")
    return dict(tag_name=tag, draft=False, prerelease=False, published_at="2026-12-13T00:00:00Z",
                assets=[asset(f"immortalwrt-{v}-x86-64-generic-squashfs-combined-efi.img.gz", image),
                        asset("upgrade-safe-x86-64.json", marker)])

def approved_marker(tag, sha):
    return json.dumps(dict(schema=1, tag=tag, archive_sha256=sha,
                           target="x86/64", rootfs="squashfs", boot="efi", keep_config=True,
                           test="uefi-24.10.4-preserve-config-v1")).encode()

class Selection(unittest.TestCase):
    def select(self, data):
        p = subprocess.run(["jq", "-c", "--arg", "current", CURRENT,
                            "-f", str(LIB/"select.jq")], input=json.dumps(data),
                           text=True, capture_output=True, check=True)
        return json.loads(p.stdout)

    def r(self, tag):
        return release(tag, b"x"*2**20, approved_marker(tag, "0"*64))

    def test_numeric_and_all_routes(self):
        good = self.r("x86-64-v25.12.10-r12")
        other = self.r("x86-64-v26.1.1-r1")
        other["assets"][0]["browser_download_url"] = "https://example.org/not-project"
        bad = self.r("x86-64-v27.1.1-r1")
        bad["prerelease"] = True
        draft = self.r("x86-64-v28.1.1-r1")
        draft["draft"] = True
        older = [self.r("x86-64-v25.12.10-r2"), self.r("x86-64-v25.12.9-r11"),
                 self.r(CURRENT), self.r("x86-64-v24.10.4-r999")]
        self.assertEqual(self.select([good, other, draft, bad, *older])["tag"], good["tag_name"])

    def test_legacy_wrong_target_and_digest_missing(self):
        legacy = self.r(TARGET)
        legacy["tag_name"] = "Autobuild-x86-64"
        target = self.r(TARGET)
        target["assets"][0]["name"] = "immortalwrt-25.12.2-armvirt.img.gz"
        digest = self.r(TARGET)
        del digest["assets"][0]["digest"]
        marker = self.r(TARGET)
        marker["assets"].pop()
        self.assertIsNone(self.select([legacy, target, digest, marker]))

class OfflineRPC(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=BASE/"tests")
        d = self.d = Path(self.temp.name)
        self.data = d/"fixtures"
        self.data.mkdir()
        self.state = d/"state"
        b = d/"bin"
        b.mkdir()
        (d/"efi").mkdir()
        (d/"build-id").write_text(CURRENT+"\n")
        (d/"openwrt_release").write_text("DISTRIB_RELEASE='25.12.2'\nDISTRIB_TARGET='x86/64'\n")
        (d/"mountinfo").write_text("1 2 8:1 / /rom ro - squashfs /dev/root ro\n")
        (d/"meminfo").write_text("MemAvailable: 2048000 kB\n")
        self.image = b"synthetic-test-bytes-for-an-upgrade-that-cannot-write-a-real-disk"*40000
        self.release = release(TARGET, self.image, approved_marker(TARGET, h(self.image)))
        self.write_fixtures()
        self.exe = d/"immortal_release"
        source = BACKEND.read_text()
        changes = {
            "/tmp/immortal-release": str(self.state),
            "/usr/share/immortal-release": str(LIB),
            "/rom/etc/immortal-release/build-id": str(d/"build-id"),
            "/rom/etc/openwrt_release": str(d/"openwrt_release"),
            "/proc/self/mountinfo": str(d/"mountinfo"),
            "/proc/meminfo": str(d/"meminfo"),
            "/sys/firmware/efi": str(d/"efi"),
            "/usr/libexec/validate_firmware_image": str(b/"validate_firmware_image"),
            "/sbin/sysupgrade": str(b/"sysupgrade"),
            "'0:700'": repr(f"{os.getuid()}:700"),
        }
        for a, c in changes.items():
            source = source.replace(a, c)
        self.exe.write_text(source)
        self.exe.chmod(0o700)
        (b/"curl").write_text("""#!/usr/bin/env python3
import os,sys,shutil
from pathlib import Path
a=sys.argv[1:]
assert "--proto" in a and a[a.index("--proto")+1]=="=https"
assert "--proto-redir" in a and a[a.index("--proto-redir")+1]=="=https"
assert "--max-filesize" in a and "--max-time" in a and "-k" not in a
out=a[a.index("--output")+1]; url=a[-1]
d=Path(os.environ["FIXTURE_DIR"])
if url.endswith("?per_page=100&page=1"): name="releases.json"
elif url.endswith("/releases/tags/x86-64-v25.12.2-r2"): name="release.json"
elif url.endswith("/upgrade-safe-x86-64.json"): name="marker.json"
elif url.endswith("/immortalwrt-25.12.2-x86-64-generic-squashfs-combined-efi.img.gz"): name="image.gz"
else: raise AssertionError(url)
shutil.copyfile(d/name,out)
""")
        (b/"validate_firmware_image").write_text("""#!/bin/sh
[ -f "$1" ] || exit 99
echo '{"valid":true,"allow_backup":true}'
echo 'Reading partition table from bootdisk...' >&2
echo 'Reading partition table from image...' >&2
[ ! -f "$FIXTURE_DIR/partition-mismatch" ] ||
    echo 'Partition layout has changed. Full image will be written.' >&2
exit 0
""")
        (b/"sysupgrade").write_text("""#!/bin/sh
case "$1" in
  --test) [ "$#" -eq 2 ] && [ -f "$2" ] || exit 99
          printf '%s\n' 'Reading partition table from bootdisk...' 'Reading partition table from image...';;
  -l) printf '%s\n' /etc/shadow /etc/config/network /etc/config/firewall;;
  *) [ "$#" -eq 1 ] && [ -f "$1" ] && [ "${1##*/}" = 'firmware.img.gz' ] || exit 99
     echo 'SIMULATED, no disk writes' > "$FIXTURE_DIR/flash-call";;
esac
""")
        for exe in b.iterdir():
            exe.chmod(0o700)
        self.env = dict(os.environ, PATH=str(b)+":"+os.environ["PATH"], FIXTURE_DIR=str(self.data))

    def write_fixtures(self):
        (self.data/"releases.json").write_text(json.dumps([self.release]))
        (self.data/"release.json").write_text(json.dumps(self.release))
        (self.data/"marker.json").write_bytes(approved_marker(TARGET, h(self.image)))
        (self.data/"image.gz").write_bytes(self.image)

    def rpc(self, method, params=None):
        p = subprocess.run([self.exe, "call", method], input=json.dumps(params or {}),
                           env=self.env, text=True, capture_output=True, timeout=4, check=True)
        return json.loads(p.stdout)

    def wait(self):
        for t in range(100):
            s = self.rpc("status")
            if not (self.state/"lock").exists():
                return s
            time.sleep(.03)
        self.fail(f"Unexpected open lock: {s!r}")

    def prepare(self):
        self.assertTrue(self.rpc("check")["ok"])
        self.assertEqual(self.wait()["phase"], "candidate")
        self.assertTrue(self.rpc("download", {"tag": TARGET})["ok"])
        return self.wait()

    def test_state_guard_rejects_mode_and_symlink(self):
        self.state.mkdir()
        self.state.chmod(0o755)
        self.assertEqual(self.rpc('status')['code'], 'state_error')
        self.state.rmdir()
        self.state.symlink_to(self.d, target_is_directory=True)
        self.assertEqual(self.rpc('status')['code'], 'state_error')
        self.state.unlink()
        self.assertEqual(self.rpc('status')['phase'], 'idle')
        self.assertEqual(self.state.stat().st_mode & 0o777, 0o700)

    def test_state_fails_closed_when_packaged_stat_is_missing(self):
        source = self.exe.read_text()
        self.assertIn('/usr/bin/stat -c', source)
        self.exe.write_text(source.replace('/usr/bin/stat', str(self.d/'missing-stat')))
        self.assertEqual(self.rpc('status')['code'], 'state_error')
        self.exe.write_text(source)
        self.assertEqual(self.rpc('status')['phase'], 'idle')

    def test_simulated_manual_flow_and_no_unsafe_option(self):
        self.assertEqual(self.prepare()["phase"], "ready")
        self.assertFalse((self.data/"flash-call").exists())
        denied = self.rpc("flash", {"confirmation":TARGET+" -F","backup_ack":True})
        self.assertEqual(denied["ok"], False)
        self.assertEqual(self.rpc("flash", {"confirmation":TARGET})["ok"], False)
        self.assertFalse((self.data/"flash-call").exists())
        self.assertTrue(self.rpc("flash", {"confirmation":TARGET,"backup_ack":True})["ok"])
        self.assertEqual(self.wait()["phase"], "rebooting")
        self.assertEqual((self.data/"flash-call").read_text().strip(), "SIMULATED, no disk writes")

    def test_success_exit_with_partition_warning_is_hard_fail(self):
        (self.data/"partition-mismatch").touch()
        self.assertEqual(self.prepare()["code"], "unsafe_upgrade")
        self.assertFalse(self.rpc("flash", {"confirmation":TARGET,"backup_ack":True})["ok"])
        self.assertFalse((self.data/"flash-call").exists())

    def test_github_digest_verified_after_download(self):
        f = self.data/"image.gz"
        f.write_bytes(bytes([ord("X") ^ self.image[0]])+self.image[1:])
        self.assertEqual(self.prepare()["code"], "image_digest_mismatch")

    def test_revoked_after_check(self):
        self.assertTrue(self.rpc("check")["ok"])
        self.assertEqual(self.wait()["phase"], "candidate")
        r = copy.deepcopy(self.release)
        r["prerelease"] = True
        (self.data/"release.json").write_text(json.dumps(r))
        self.assertTrue(self.rpc("download", {"tag":TARGET})["ok"])
        self.assertEqual(self.wait()["code"], "release_not_verified")

    def test_marker_mismatch(self):
        (self.data/"marker.json").write_bytes(approved_marker(TARGET, "f"*64))
        self.assertTrue(self.rpc("check")["ok"])
        self.assertEqual(self.wait()["code"], "release_not_verified")

    def test_latest_not_offered_as_update(self):
        (self.data/"releases.json").write_text(json.dumps([]))
        self.assertTrue(self.rpc("check")["ok"])
        self.assertEqual(self.wait()["code"], "no_eligible_update")

    def test_layout_and_ram_preconditions(self):
        (self.d/"mountinfo").write_text("1 2 8:1 / /rom ro - ext4 /dev/root ro\n")
        self.assertTrue(self.rpc("check")["ok"])
        self.assertEqual(self.wait()["code"], "unsupported_platform")
        (self.d/"mountinfo").write_text("1 2 8:1 / /rom ro - squashfs /dev/root ro\n")
        (self.d/"meminfo").write_text("MemAvailable: 56000 kB\n")
        self.assertEqual(self.prepare()["code"], "insufficient_ram")

    def tearDown(self):
        self.temp.cleanup()

if __name__ == "__main__":
    unittest.main(verbosity=2)
