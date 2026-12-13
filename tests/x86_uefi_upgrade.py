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
import selectors
import shlex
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
    def __init__(self, label, ovmf_code, include_carrier, disk="disk.img", luci_port=None):
        # Upgrade tests have both NICs disconnected. Browser tests may wire only
        # LAN to the CI host's loopback LuCI port; restrict=on blocks WAN/host access.
        lan_netdev = "hubport,id=lan,hubid=2"
        if luci_port is not None:
            if not isinstance(luci_port, int) or not 1024 <= luci_port <= 65535:
                raise ValueError("Invalid loopback LuCI test port")
            lan_netdev = ("user,id=lan,restrict=on,ipv6=off,net=192.168.99.0/24,"
                          "host=192.168.99.254,"
                          f"hostfwd=tcp:127.0.0.1:{luci_port}-192.168.99.1:80")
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
            "-netdev", lan_netdev,
            # The fresh factory config assigns the first PCI NIC (eth0) to br-lan.
            # Keep PCI order/MACs stable and only connect the LAN NIC to loopback.
            "-device", ("e1000,netdev=lan,mac=52:54:00:00:52:10" if luci_port else
                        "e1000,netdev=wan,mac=52:54:00:00:52:10"),
            "-device", ("e1000,netdev=wan,mac=52:54:00:00:52:11" if luci_port else
                        "e1000,netdev=lan,mac=52:54:00:00:52:11"),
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


# Only deliberately planted test values; never dump the router's config archive.
VPN_CONF = "/usr/libexec/softethervpn/vpn_server.config"
VPN_INIT = "/etc/init.d/softethervpnserver"
VPN_HUB = "CIJANUARYHUB"
VPN_PORT = "45339"
VPN_CMD = "/usr/bin/vpncmd"
EXTRA_UCI = {
    "dhcp_start": ("dhcp.lan.start", "21"),
    "dhcp_limit": ("dhcp.lan.limit", "55"),
    "dhcp_leasetime": ("dhcp.lan.leasetime", "2h"),
    "static_lease_section": ("dhcp.ci_january_client", "host"),
    "static_lease_name": ("dhcp.ci_january_client.name", "ci-january-client"),
    "static_lease_mac": ("dhcp.ci_january_client.mac", "02:00:00:00:26:01"),
    "static_lease_ip": ("dhcp.ci_january_client.ip", "192.0.2.8"),
    "pppoe_username": ("network.wan.username", "ci-january-pppoe"),
}
EXTRA_EXPECTED = {key: value for key, (_, value) in EXTRA_UCI.items()} | {
    "cron_autostart_disabled": "yes",
    "softether_autostart_enabled": "yes",
    "softether_config_present": "yes",
    "softether_hub_live": "yes",
    "softether_listener_live": "yes",
}
CONFIG_EXCLUSIONS = [
    "Manually installed packages or opkg database; APK firmware has its own packages.",
    "Docker data, databases, arbitrary files outside backup lists, and disk expansions.",
    "Unlisted UCI options and startup overrides; only the listed synthetic fixtures are asserted.",
    "Real WAN PPPoE authentication, VPN clients, and network traffic; the guest is isolated.",
]


def vpn_ready(g, *, required):
    out = g.command(
        "i=0; until pidof vpnserver >/dev/null && netstat -lnt | grep -Eq ':5555[[:space:]]'; do "
        "i=$((i+1)); if [ $i -ge 30 ]; then echo CI_VPN_NOT_READY; break; fi; "
        "sleep 1; done; if [ $i -lt 30 ]; then echo CI_VPN_READY; fi",
        timeout=45,
    )
    ready = "CI_VPN_READY" in out.splitlines()
    if required and not ready:
        raise RuntimeError("The January SoftEther service did not become ready on its normal management port")
    return ready


def seed_extra_config(g):
    # Keep the test bounded to built-in OpenWrt service flags and known UCI fields.
    changes = " && ".join("uci set " + shlex.quote(path + "=" + value)
                          for path, value in EXTRA_UCI.values())
    g.command(changes + " && uci commit dhcp && uci commit network")
    g.command("test -x /etc/init.d/cron && /etc/init.d/cron disable")


def fixture_command(g, argv, out_file, timeout, *, vpn=False):
    stem = "/tmp/cv" + secrets.token_hex(3)
    pid, done = stem + ".pid", stem + ".rc"
    prefix = "printf '\\n\\004' | " if vpn else ""
    g.command(f"umask 077; ({prefix}{shlex.join(argv)} >{shlex.quote(out_file)} 2>&1 & "
              f"p=$!; echo $p >{pid}; wait $p; echo $? >{done}) </dev/null >/dev/null 2>&1 &", timeout=15)
    deadline = time.monotonic() + timeout
    code = None
    try:
        while time.monotonic() < deadline:
            output = g.command(f'if [ -s {done} ]; then read r < {done}; echo CI_FIXTURE_RC=$r; fi', timeout=15)
            match = re.search(r"^CI_FIXTURE_RC=(\d+)$", output, re.M)
            if match:
                code = int(match[1])
                break
            time.sleep(0.5)
        if code == 0:
            return
        if code is None:
            g.command(f'if [ ! -s {done} ] && [ -s {pid} ]; then read p < {pid}; kill "$p" 2>/dev/null || :; fi')
        if vpn:
            qfile = shlex.quote(out_file)
            diag = g.command(f"grep -Eio 'error code:[[:space:]]*[0-9]+' {qfile} | head -n 3; "
                             f"if grep -Eqi 'connection.*fail|cannot connect' {qfile}; then echo CI_CONNECTION_FAILED; "
                             f"elif grep -Eqi 'invalid.*command|unknown.*command' {qfile}; then echo CI_COMMAND_REJECTED; fi")
            codes = re.findall(r"(?im)^error code:\s*(\d+)\s*$", diag)
            labels = sorted(set(diag.splitlines()) & {"CI_CONNECTION_FAILED", "CI_COMMAND_REJECTED"})
            raise RuntimeError(f"SoftEther fixture CLI rc={code}; protocol codes={codes}; diagnostic={labels}")
        raise RuntimeError(f"SoftEther fixture service command rc={code}")
    finally:
        g.command(f"rm -f {pid} {done}", timeout=15)


def vpn_fixture(g, args, out_file, timeout=20):
    fixture_command(g, [VPN_CMD, "127.0.0.1:5555", "/SERVER", *args], out_file, timeout, vpn=True)


def seed_vpn_config(g):
    # This disposable VM reaches the serial prompt before the January netifd setup.
    # Bring up only the guest's ephemeral loopback for the local fixture, not a UCI setting.
    g.command("ip link set dev lo up")
    g.command("ip -4 addr show dev lo | grep -Fq '127.0.0.1/8' || "
              "ip addr add 127.0.0.1/8 dev lo")
    g.command("ip -4 route get 127.0.0.1 | grep -qw lo")
    g.command(f"test -x {VPN_INIT} && {VPN_INIT} enable && test -x {VPN_CMD}")
    # rc.common enable creates startup links, not a running process.
    g.command(f"if ! pidof vpnserver >/dev/null; then ({VPN_INIT} start) </dev/null >/tmp/ci-vpn-start 2>&1 & fi")
    vpn_ready(g, required=True)
    vpn_fixture(g, ["/CMD", "ServerStatusGet"], "/tmp/ci-vpn-status")
    # Only synthetic test configuration in this isolated guest.
    payload = rf"HubCreate {VPN_HUB} /PASSWORD:ci-only-fixture-never-deployed\nListenerCreate {VPN_PORT}\n"
    g.command("umask 077; printf '%b' " + shlex.quote(payload) + " > /tmp/ci-vpn-commands")
    try:
        vpn_fixture(g, ["/IN:/tmp/ci-vpn-commands"], "/tmp/ci-vpn-output", timeout=30)
    finally:
        g.command("rm -f /tmp/ci-vpn-commands")
    fixture_command(g, [VPN_INIT, "stop"], "/tmp/ci-vpn-stop", 65)
    fixture_command(g, [VPN_INIT, "start"], "/tmp/ci-vpn-start", 65)
    vpn_ready(g, required=True)


def extra_state(g, *, include_vpn):
    # Early console transport can truncate a burst of multiple UCI reads.
    pairs = {}
    for key, (path, _) in EXTRA_UCI.items():
        command = rf'printf "\nCI_SETTING_{key}=%s\n" "$(uci -q get {shlex.quote(path)})"'
        out = g.command(command)
        match = re.search(r"^CI_SETTING_([a-z_]+)=([^\n]*)$", out, re.M)
        if match is None or match[1] != key:
            raise RuntimeError(f"Unparseable UCI fixture field: {key}")
        pairs[key] = match[2]
    if set(pairs) != set(EXTRA_UCI):
        raise RuntimeError("Unparseable UCI fixture state")
    # SoftEther writes runtime timestamps/auxiliary values. Compare supported behavior
    # and known fields, not the raw bytes of a running daemon's configuration.
    ready = vpn_ready(g, required=False) if include_vpn else False
    hub_live = False
    if ready:
        try:
            vpn_fixture(g, ["/CMD", "HubList"], "/tmp/ci-hublist")
            hub_live = True
        except RuntimeError:
            pass
    probes = {
        "cron_autostart_disabled": "test -x /etc/init.d/cron && ! /etc/init.d/cron enabled",
        "softether_autostart_enabled": f"test -x {VPN_INIT} && {VPN_INIT} enabled",
        "softether_config_present":
            f"test -s {VPN_CONF} && grep -Eq '^[[:space:]]*declare[[:space:]]+{VPN_HUB}[[:space:]]*$' {VPN_CONF}",
        "softether_hub_live":
            f"grep -Eq '(^|[^A-Za-z0-9]){VPN_HUB}([^A-Za-z0-9]|$)' /tmp/ci-hublist"
            if hub_live else "false",
        "softether_listener_live": (
            f"netstat -lnt | grep -Eq ':{VPN_PORT}[[:space:]]'" if ready else "false"),
    }
    for key, probe in probes.items():
        if not include_vpn and key.startswith("softether_"):
            continue
        probe_out = g.command(f"if {probe}; then echo CI_PROBE_OK; else echo CI_PROBE_FAILED; fi", timeout=40)
        pairs[key] = "yes" if "CI_PROBE_OK" in probe_out.splitlines() else "no"
    return pairs


def seed_committed_wan(g):
    """Write a synthetic policy to the OLD disposable VM, never the target."""
    path = "/tmp/ci-wanseed"
    source = "ciwan_" + secrets.token_hex(4)
    seeded = "ciwan_" + secrets.token_hex(4)
    opts = f"uci -q -c {path}"
    g.command(f"umask 077; mkdir -p {path}; test ! -e /tmp/.uci/{source} && "
              f"test ! -e /tmp/.uci/{seeded} && cp -p /etc/config/firewall {path}/{source}")
    try:
        out = g.command(
            rf'''{opts} show {source} | sed -n "s/^\({source}\..*\)\.name='wan'$/\1/p"''')
        matches = re.findall(rf"^{source}\.@zone\[(\d+)\]$", out, re.M)
        if len(matches) != 1:
            raise RuntimeError("Exact stock January image has no unique anonymous WAN zone")
        i = int(matches[0])
        # Change only the input policy for that one anonymous zone on a
        # synthetic fixture, without relying on the old UCI delta/commit path.
        awk = ('$1=="config"{want=($2=="zone"&&n++==idx)} '
               '$1=="option"&&$2=="input"&&want{$0="\toption input REJECT"; changed++} '
               '{print} END{if(changed!=1)exit 8}')
        g.command(f"awk -v idx={i} {shlex.quote(awk)} {path}/{source} >{path}/{seeded}")
        sel = shlex.quote(f"{seeded}.@zone[{i}]")
        name = g.command(f"{opts} get {sel}.name")
        probe = g.command(f"{opts} get {sel}.input")
        if "wan" not in name.splitlines() or "REJECT" not in probe.splitlines():
            raise RuntimeError("The independently parsed January policy seed failed")
        g.command("uci -q revert firewall || true")
        g.command(f"cp -p {path}/{seeded} /etc/config/.ci-firewall "
                  "&& mv -f /etc/config/.ci-firewall /etc/config/firewall")
    finally:
        g.command(f"rm -f {path}/{source} {path}/{seeded}; rmdir {path}")


def firewall_probe(g, source):
    """Inspect only the isolated test guest's hash and exact named WAN zone."""
    stem = "/tmp/ci-fwcheck"
    raw = "ci_fw_" + secrets.token_hex(4)
    # Separate the config basename so UCI cannot load /tmp/.uci/firewall.
    g.command(f"umask 077; mkdir -p {stem}; test ! -e /tmp/.uci/{raw}")
    if source == "archive":
        g.command(r"tar -tzf /tmp/ci-config-backup.tar.gz | grep -E '^(\./)?etc/config/firewall$' > /tmp/ci-fw-member")
        g.command(f'read entry < /tmp/ci-fw-member; tar -xOzf /tmp/ci-config-backup.tar.gz "$entry" >{stem}/{raw}')
    else:
        g.command(f"cp /etc/config/firewall {stem}/{raw}")
    try:
        sha = re.search(r"^([a-f0-9]{64})[ \t]", g.command(f"sha256sum {stem}/{raw}"), re.M)
        opts = f"uci -q -c {stem}"
        g.command(f"{opts} show {raw} > {stem}/fields")
        output = g.command(rf'''sed -n "s/^\({raw}\..*\)\.name='wan'$/\1/p" {stem}/fields''')
        zones = re.findall(rf"^({raw}\.(?:[a-zA-Z0-9_]+|@zone\[\d+\]))$", output, re.M)
        if sha is None or len(zones) != 1:
            raise RuntimeError("Cannot identify a single committed WAN zone/hash in " + source)
        committed = g.command(f"{opts} get {shlex.quote(zones[0] + '.input')}")
        value = re.search(r"^(ACCEPT|REJECT|DROP)$", committed, re.M)
        if value is None:
            raise RuntimeError("Unrecognized committed WAN input policy in " + source)
        return {"sha256": sha[1], "section": zones[0], "input": value[1]}
    finally:
        g.command(f"rm -f {stem}/{raw} {stem}/fields /tmp/ci-fw-member; rmdir {stem}")


def assert_native_backup(g, *, include_vpn, evidence):
    # No custom sysupgrade keep file or manual copy is added by the harness.
    # This independently verifies the exact January image's native backup chooses them.
    members = (
        "etc/config/network", "etc/config/system", "etc/config/firewall", "etc/config/dhcp",
        "etc/shadow", "etc/uci-defaults/10_disable_services",
    )
    if include_vpn:
        members += (VPN_CONF.lstrip("/"),)
    g.command("umask 077; sysupgrade --create-backup /tmp/ci-config-backup.tar.gz", timeout=125)
    try:
        g.command(r"tar -tzf /tmp/ci-config-backup.tar.gz | sed -e 's#^\./##' -e 's#^/##' > /tmp/ci-archive-members", timeout=85)
        for member in members:
            g.command("grep -Fxq -- " + shlex.quote(member) + " /tmp/ci-archive-members")
        evidence["native_backup"] = firewall_probe(g, "archive")
        out = g.command(r"grep -E '^etc/(init[.]d/advancedplus|rc[.]local|uci-defaults/)' /tmp/ci-archive-members || true")
        evidence["native_startup_members"] = re.findall(r"^etc/[A-Za-z0-9_./-]+$", out, re.M)
    finally:
        g.command("rm -f /tmp/ci-config-backup.tar.gz /tmp/ci-archive-members")
    return list(members)


def rpc(g, obj, method, args):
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
        if os.environ.get("IWRT_JANUARY_ONLY") == "1":
            result["fresh_ui"] = "covered by separate LuCI acceptance job"
        else:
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
        seed_extra_config(g)
        vpn_seeded = False
        try:
            seed_vpn_config(g)
            vpn_seeded = all(value == "yes" for key, value in extra_state(g, include_vpn=True).items()
                             if key.startswith("softether_"))
            if not vpn_seeded:
                result["vpn_fixture_error"] = "January VPN fixture did not become ready with the test configuration."
        except Exception as error:
            result["vpn_fixture_error"] = str(error)[:350]
        g.command(r"mkdir -p /mnt/upgrade-test && mount -t vfat -o ro /dev/vdb /mnt/upgrade-test && "
                  r"cp /mnt/upgrade-test/candidate.img.gz /tmp/candidate.img.gz && umount /mnt/upgrade-test", 90)
        g.command(f"printf '%s  %s\\n' {NEW_SHA} /tmp/candidate.img.gz | sha256sum -c -")
        check = g.command("sysupgrade -T /tmp/candidate.img.gz", 120)
        if "Partition layout has changed" in check or "Image check failed" in check:
            raise RuntimeError("Image check was not clean; not flashing even the disposable disk")
        result["image_check"] = "passed without force"
        g.command(r"sysupgrade -l | grep -q 'etc/shadow' && sysupgrade -l | grep -q 'etc/config/system'")
        # Let the January boot hooks and TCP listeners settle before
        # writing our WAN policy sample. They are never disabled or modified.
        g.command("sleep 20", timeout=30)
        seed_committed_wan(g)
        result["before"] = state(g)
        if result["before"] != PRE:
            raise RuntimeError("Synthetic settings not installed")
        expected_extra = {key: value for key, value in EXTRA_EXPECTED.items()
                          if vpn_seeded or not key.startswith("softether_")}
        result["extra_configuration_before"] = extra_state(g, include_vpn=vpn_seeded)
        result["preservation_exclusions"] = CONFIG_EXCLUSIONS.copy()
        if result["extra_configuration_before"] != expected_extra:
            raise RuntimeError("Synthetic DHCP, startup or SoftEther settings did not take effect on January firmware")
        fw_evidence = result.setdefault("firewall_probes", {})
        fw_evidence["old_committed_before_backup"] = firewall_probe(g, "live")
        result["native_backup_members_verified"] = assert_native_backup(g, include_vpn=vpn_seeded, evidence=fw_evidence)
        fw_evidence["old_committed_before_flash"] = firewall_probe(g, "live")
        if any(fw_evidence[x]["input"] != "REJECT" for x in
               ("old_committed_before_backup", "native_backup", "old_committed_before_flash")):
            raise RuntimeError("January boot rewrote the WAN fixture before actual upgrade; no disk flashed.")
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
        fw_evidence["upgraded_committed_at_boot"] = firewall_probe(g, "live")
        g.command("sha256sum /etc/init.d/advancedplus /rom/etc/init.d/advancedplus")
        if result["after"]["version"] != "25.12.2":
            raise RuntimeError("Upgrade did not boot 25.12.2")
        for pkg in PACKAGES:
            g.command(f"apk info -e {pkg}")
        result["packages_present"] = list(PACKAGES)
        g.command("grep -Fq 'Preserved upgrade: skipped factory defaults' /etc/config/uci-defaults-log.txt")
        g.command("test -s /usr/share/luci/menu.d/luci-app-softether4-admin.json && "
                  "test -s /usr/share/luci/menu.d/luci-app-immortal-release.json")
        result["extra_configuration_after"] = extra_state(g, include_vpn=vpn_seeded)
        fw_evidence["upgraded_committed_after_services"] = firewall_probe(g, "live")
        result["changed"] = {k: [PRE[k], result["after"][k]] for k in PRE
                             if k not in ("version", "wan_input") and PRE[k] != result["after"][k]}
        # Compare the named WAN zone, not the transient @zone[1] ordering.
        if any(fw_evidence[key]["input"] != PRE["wan_input"] for key in
               ("old_committed_before_backup", "native_backup", "old_committed_before_flash",
                "upgraded_committed_at_boot", "upgraded_committed_after_services")):
            result["changed"]["wan_input_trace"] = {key: value["input"] for key, value in fw_evidence.items()
                                                    if isinstance(value, dict)}
        result["changed"].update({k: [v, result["extra_configuration_after"][k]]
                                  for k, v in expected_extra.items()
                                  if v != result["extra_configuration_after"][k]})
        result["backup_restored"] = not result["changed"]
        result["stage"] = "upgraded boot and package checks complete"
        return 1 if result["changed"] or not vpn_seeded else 0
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
