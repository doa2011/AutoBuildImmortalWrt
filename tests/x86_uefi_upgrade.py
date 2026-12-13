"""Boot and upgrade a disposable x86 EFI disk on GitHub Actions.

Both NICs are disconnected. The candidate is injected by a read-only FAT
disk, and the guest only ever sees synthetic settings. A test candidate must keep the existing router configuration on upgrade and
use the intended factory LAN address on a separate fresh-boot disk.
"""
import glob
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import selectors
import shutil
import subprocess
import time

VM = Path("vm")
REPORT = Path("report")
PACKAGES = (
    "luci-app-advancedplus", "luci-i18n-advancedplus-zh-cn",
    "luci-app-gecoosac", "gecoosac", "luci-app-turboacc",
    "softethervpn-server", "softethervpn-base", "luci-app-softether4-admin",
    "luci-app-immortal-release",
)
PRE = {"version": "24.10.4", "lan_ip": "192.0.2.1", "wan_proto": "pppoe",
       "wan_input": "REJECT", "root_marker": "yes", "hostname": "upgrade-ci-old"}
NEW_SHA = Path("vm/candidate.sha256").read_text().strip()
assert re.fullmatch(r"[0-9a-f]{64}", NEW_SHA)
BUILD_ID = "x86-64-v25.12.2-r1"


def ovmf():
    for text in sorted(glob.glob("/usr/share/OVMF/OVMF_CODE*.fd")):
        p = Path(text)
        if p.name not in ("OVMF_CODE_4M.fd", "OVMF_CODE.fd"):
            continue
        v = p.with_name(p.name.replace("CODE", "VARS"))
        if v.is_file():
            return p, v
    raise RuntimeError("No non-Secure Boot OVMF code/vars pair")


class Guest:
    def __init__(self, label, ovmf_code, include_carrier, disk="disk.img"):
        self.serial_file = (REPORT / (label + "-serial.log")).open("wb")
        self.qemu_file = (REPORT / (label + "-qemu.log")).open("wb")
        args = [
            "qemu-system-x86_64", "-nodefaults", "-no-reboot", "-display", "none",
            "-serial", "stdio", "-monitor", "none", "-machine", "q35",
            "-accel", "tcg,thread=multi", "-cpu", "max", "-smp", "2", "-m", "2048",
            "-drive", f"if=pflash,format=raw,unit=0,readonly=on,file={ovmf_code}",
            "-drive", f"if=pflash,format=raw,unit=1,file={VM / 'vars.fd'}",
            "-drive", f"if=none,id=system,format=raw,file={VM / disk}",
            "-device", "virtio-blk-pci,drive=system,bootindex=1",
            "-netdev", "hubport,id=wan,hubid=1",
            "-device", "e1000,netdev=wan,mac=52:54:00:00:52:10",
            "-netdev", "hubport,id=lan,hubid=2",
            "-device", "e1000,netdev=lan,mac=52:54:00:00:52:11",
        ]
        if include_carrier:
            args += ["-drive", f"if=none,id=carrier,format=raw,file={VM / 'carrier.img'},readonly=on",
                     "-device", "virtio-blk-pci,drive=carrier"]
        self.proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=self.qemu_file)
        self.sel = selectors.DefaultSelector()
        self.sel.register(self.proc.stdout, selectors.EVENT_READ)
        self.buf = bytearray()

    def send(self, line):
        self.proc.stdin.write(line.encode() + b"\r")
        self.proc.stdin.flush()

    def read(self, timeout):
        if not self.sel.select(timeout):
            return False
        chunk = os.read(self.proc.stdout.fileno(), 16384)
        if not chunk:
            return False
        self.serial_file.write(chunk)
        self.serial_file.flush()
        self.buf += chunk
        return True

    def until(self, pattern, timeout=180, activate=False):
        regex = re.compile(pattern, re.M)
        end = time.monotonic() + timeout
        activation = 0
        while time.monotonic() < end:
            self.read(0.5)
            match = regex.search(self.buf)
            if match:
                data = bytes(self.buf[:match.end()])
                del self.buf[:match.end()]
                return data.decode("utf-8", errors="replace")
            if self.proc.poll() is not None:
                raise RuntimeError(f"QEMU exited {self.proc.returncode} before {pattern!r}")
            if activate and time.monotonic() >= activation and re.search(
                    rb"press.*enter.*to activate", self.buf, flags=re.I):
                self.send("")
                activation = time.monotonic() + 2
        raise TimeoutError(f"Serial timeout waiting for {pattern!r}")

    def boot(self):
        self.until(rb"root@[^\r\n]{1,90}:[^\r\n]{0,90}#\s", timeout=260, activate=True)
        origin = self.command("test -d /sys/firmware/efi && echo BOOT_MODE=efi")
        if "BOOT_MODE=efi" not in origin.splitlines():
            raise RuntimeError("Missing EFI boot evidence")
        # The askfirst console can appear before rcS has run the UCI defaults.
        self.command(
            "i=0; while [ -e /etc/uci-defaults/99-custom.sh ] || "
            "[ ! -s /etc/config/uci-defaults-log.txt ]; do "
            "i=$((i+1)); if [ $i -ge 75 ]; then logread | tail -30; exit 1; fi; "
            "sleep 1; done; ip link show", timeout=100,
        )

    def command(self, cmd, timeout=75):
        if "\n" in cmd or "\r" in cmd:
            raise ValueError("command must be a single line")
        tag = "UPGRADE_CI_" + secrets.token_hex(6)
        self.send(f"( {cmd} ); rc=$?; printf '\\n%s=%s\\n' {tag} \"$rc\"")
        got = self.until(tag.encode() + rb"=[0-9]+\r?\n", timeout)
        rc = re.search(tag + r"=(\d+)", got).group(1)
        if rc != "0":
            raise RuntimeError(f"Guest command exited {rc}: {got[-1200:]}")
        return got.replace("\r", "")

    def upgrade(self):
        self.send("sysupgrade /tmp/candidate.img.gz")
        until = time.monotonic() + 200
        while time.monotonic() < until:
            self.read(1)
            code = self.proc.poll()
            if code is not None:
                if code != 0 or not re.search(rb"Commencing upgrade|Upgrade completed", self.buf):
                    raise RuntimeError("QEMU exited without evidence that sysupgrade ran")
                return
        raise TimeoutError("Upgrade never reached reboot")

    def close(self):
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        self.sel.close()
        self.serial_file.close()
        self.qemu_file.close()


def state(g):
    cmd = (
        r'. /etc/openwrt_release; printf "\nversion=%s\nlan_ip=%s\nwan_proto=%s\nwan_input=%s\nhostname=%s\n" '
        r'"$DISTRIB_RELEASE" "$(uci -q get network.lan.ipaddr)" "$(uci -q get network.wan.proto)" '
        r'"$(uci -q get firewall.@zone[1].input)" "$(uci -q get system.@system[0].hostname)"; '
        r'if grep -q "^root:!upgrade-ci-marker:" /etc/shadow; then echo root_marker=yes; '
        r'elif grep -q "^root::" /etc/shadow; then echo root_marker=cleared; else echo root_marker=other; fi'
    )
    out = g.command(cmd)
    pairs = dict(re.findall(r"^(version|lan_ip|wan_proto|wan_input|hostname|root_marker)=([^\n]*)$", out, re.M))
    if set(pairs) != set(PRE):
        raise RuntimeError("Unparseable guest settings")
    return pairs


def seed_committed_wan(g):
    """Write a synthetic policy to the OLD disposable VM, never the target."""
    path = "/tmp/ci-wanseed"
    package = "ciwan_" + secrets.token_hex(4)
    uci = f"uci -q -c {path} -P {path}"
    g.command(f"umask 077; mkdir -p {path}; test ! -e /tmp/.uci/{package} && "
              f"cp -p /etc/config/firewall {path}/{package}")
    try:
        out = g.command(
            rf'''{uci} show {package} | sed -n "s/^\({package}\..*\)\.name='wan'$/\1/p"''')
        zones = re.findall(rf"^({package}\.(?:[a-zA-Z0-9_]+|@zone\[\d+\]))$", out, re.M)
        if len(zones) != 1:
            raise RuntimeError("January has no unique named WAN zone to seed")
        section = zones[0]
        g.command(f"{uci} set {shlex.quote(section + '.input=REJECT')} && {uci} commit {package}")
        probe = g.command(f"{uci} get {shlex.quote(section + '.input')}")
        if "REJECT" not in probe.splitlines():
            raise RuntimeError("The isolated January policy seed failed")
        # This is equivalent to planting a config file on the test VM's
        # old disk. Do not carry the test-only UCI delta into actual sysupgrade.
        g.command("uci -q revert firewall || true")
        g.command(f"cp -p {path}/{package} /etc/config/.ci-firewall "
                  "&& mv -f /etc/config/.ci-firewall /etc/config/firewall")
    finally:
        g.command(f"rm -f {path}/{package}; rmdir {path}")


def rpc(g, obj, method, args):
    import shlex
    msg = shlex.quote(json.dumps(args, separators=(",", ":")))
    out = g.command(f"ubus call {obj} {method} {msg}")
    start = out.find("\n{")
    if start < 0:
        raise RuntimeError(f"No response from {obj}.{method}")
    value, _ = json.JSONDecoder().raw_decode(out[start+1:])
    return value


def fresh_ui(g, result):
    g.command("i=0; until ip -4 addr show br-lan | grep -q '192.168.99.1' "
              "&& ubus list softether4-admin | grep -qx softether4-admin "
              "&& ubus list immortal_release | grep -qx immortal_release; do "
              "i=$((i+1)); [ $i -lt 45 ] || exit 1; sleep 1; done", timeout=55)
    g.command("sleep 3; ubus list softether4-admin | grep -qx softether4-admin")
    status = rpc(g, "softether4-admin", "status", {})
    assert status.get("installed") and not status.get("running") and not status.get("enabled"), status
    start = rpc(g, "softether4-admin", "service", {"action": "start"})
    assert start.get("ok") and start.get("message") == "service_queued", start
    g.command("i=0; until [ ! -d /var/run/softether4-admin.service.lock ] && "
              "pidof vpnserver >/dev/null && netstat -lnt | grep -q ':5555 '; do "
              "i=$((i+1)); [ $i -lt 55 ] || exit 1; sleep 1; done", timeout=65)
    live = rpc(g, "softether4-admin", "status", {})
    assert live.get("running") and live.get("last_service_result") == "applied", live
    # These are synthetic credentials on a disposable QEMU disk with no host or WAN link.
    admin = "UpgradeCiAdmin2026!"
    credential = "UpgradeCiVpn2026!"
    def manage(op, password="", hub="", user="", secret=""):
        params = {"op": op, "port": "5555", "admin": password, "hub": hub,
                  "user": user, "secret": secret}
        value = rpc(g, "softether4-admin", "manage", params)
        if not value.get("ok"):
            raise RuntimeError(f"SoftEther RPC failed: {op}: {value.get('message')}")
        return value
    assert manage("server_status").get("output")
    manage("admin_password", secret=admin)
    manage("create_hub", password=admin, hub="CI_ONLY", secret=credential)
    manage("create_user", password=admin, hub="CI_ONLY", user="ci-only-user")
    manage("user_password", password=admin, hub="CI_ONLY", user="ci-only-user", secret=credential)
    assert "ci-only-user" in manage("users", password=admin, hub="CI_ONLY").get("output", "")
    stop = rpc(g, "softether4-admin", "service", {"action": "stop"})
    assert stop.get("ok") and stop.get("message") == "service_queued", stop
    g.command("i=0; until [ ! -d /var/run/softether4-admin.service.lock ] && "
              "! pidof vpnserver >/dev/null && ! netstat -lnt | grep -q ':5555 '; do "
              "i=$((i+1)); [ $i -lt 55 ] || exit 1; sleep 1; done", timeout=65)
    stopped = rpc(g, "softether4-admin", "status", {})
    assert not stopped.get("running") and stopped.get("last_service_result") == "applied", stopped
    result["softether_ui_rpc"] = "start/stop, admin password, virtual hub, VPN user/password and listing"
    g.command("test -x /bin/stat")
    updater = rpc(g, "immortal_release", "status", {})
    g.command(r'''test ! -L /tmp/immortal-release && test "$(/bin/stat -c '%u:%a' /tmp/immortal-release)" = 0:700''')
    result["release_updater_stat"] = "packaged /bin/stat; directory is owned by root and mode 0700"
    assert updater.get("current") == BUILD_ID and updater.get("phase") == "idle", updater
    assert rpc(g, "immortal_release", "flash", {"confirmation": BUILD_ID, "backup_ack": False}).get("ok") is False
    result["softether_ui_rpc"] = "service, admin password, virtual hub, user password, user listing"
    result["release_ui_rpc"] = "current build status and unconfirmed flash rejected"


def main(result):
    code, vars_template = ovmf()
    shutil.copyfile(vars_template, VM / "vars.fd")
    result["stage"] = "booting fresh candidate"
    print(result["stage"], flush=True)
    g = Guest("fresh", code, False, disk="fresh.img")
    try:
        g.boot()
        result["fresh"] = state(g)
        assert result["fresh"]["version"] == "25.12.2"
        assert result["fresh"]["lan_ip"] == "192.168.99.1"
        assert result["fresh"]["wan_input"] == "REJECT"
        g.command(r'test "$(cat /rom/etc/immortal-release/build-id)" = ' + BUILD_ID)
        g.command("test -x /etc/init.d/softethervpnserver && ! /etc/init.d/softethervpnserver enabled")
        result["fresh_vpn_autostart"] = "off"
        fresh_ui(g, result)
    finally:
        g.close()
    shutil.copyfile(vars_template, VM / "vars.fd")
    result["stage"] = "booting January original"
    print(result["stage"], flush=True)
    g = Guest("january", code, True)
    try:
        g.boot()
        result["stage"] = "January booted via UEFI"
        g.command(
            r'if [ ! -e /sys/class/net/eth0/device ]; then modprobe e1000; sleep 2; fi; '
            r'ip link show; ls -l /sys/class/net; '
            r'test -e /sys/class/net/eth0/device && test -e /sys/class/net/eth1/device && '
            r'uci set network.lan.ipaddr=192.0.2.1 && uci set network.wan.proto=pppoe && '
            r'uci set system.@system[0].hostname=upgrade-ci-old && '
            r'uci commit network && uci commit system && sed -i "s/^root:[^:]*:/root:!upgrade-ci-marker:/" /etc/shadow'
        )
        g.command(r"mkdir -p /mnt/upgrade-test && mount -t vfat -o ro /dev/vdb /mnt/upgrade-test && "
                  r"cp /mnt/upgrade-test/candidate.img.gz /tmp/candidate.img.gz && umount /mnt/upgrade-test", 90)
        g.command(f"printf '%s  %s\\n' {NEW_SHA} /tmp/candidate.img.gz | sha256sum -c -")
        check = g.command("sysupgrade -T /tmp/candidate.img.gz", 120)
        if "Partition layout has changed" in check or "Image check failed" in check:
            raise RuntimeError("Image check was not clean; not flashing even the disposable disk")
        result["image_check"] = "passed without force"
        g.command(r"sysupgrade -l | grep -q 'etc/shadow' && sysupgrade -l | grep -q 'etc/config/system'")
        g.command("sleep 35", timeout=50)
        seed_committed_wan(g)
        result["before"] = state(g)
        if result["before"] != PRE:
            raise RuntimeError("Synthetic settings not installed")
        result["stage"] = "flashing disposable copy with normal keep-settings policy"
        g.upgrade()
    finally:
        g.close()
    result["stage"] = "booting upgraded disk"
    print(result["stage"], flush=True)
    g = Guest("after-upgrade", code, False)
    try:
        g.boot()
        result["after"] = state(g)
        if result["after"]["version"] != "25.12.2":
            raise RuntimeError("Upgrade did not boot 25.12.2")
        for pkg in PACKAGES:
            g.command(f"apk info -e {pkg}")
        result["packages_present"] = list(PACKAGES)
        g.command("grep -Fq 'Preserved upgrade: skipped factory defaults' /etc/config/uci-defaults-log.txt")
        g.command("test -s /usr/share/luci/menu.d/luci-app-softether4-admin.json && "
                  "test -s /usr/share/luci/menu.d/luci-app-immortal-release.json")
        result["backup_restored"] = (result["after"]["hostname"] == PRE["hostname"])
        result["changed"] = {k: [PRE[k], result["after"][k]] for k in PRE
                             if k != "version" and PRE[k] != result["after"][k]}
        result["stage"] = "upgraded boot and package checks complete"
        return 1 if result["changed"] else 0
    finally:
        g.close()


if __name__ == "__main__":
    REPORT.mkdir(exist_ok=True)
    result = {"stage": "starting"}
    try:
        rc = main(result)
    except Exception as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"
        rc = 2
    finally:
        evidence = json.dumps(result, indent=2, ensure_ascii=False)
        print(evidence)
        (REPORT / "result.json").write_text(evidence + "\n")
        if os.environ.get("GITHUB_STEP_SUMMARY"):
            with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as summary:
                summary.write("### UEFI in-place upgrade evidence\n\n```json\n" + evidence + "\n```\n")
    raise SystemExit(rc)
