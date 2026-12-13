"""Verify a proposed lifecycle patch only in a throwaway QEMU overlay."""
import hashlib
import json
from pathlib import Path
import shlex
import shutil

from x86_uefi_upgrade import Guest, ovmf, rpc

REPORT = Path("report")
PLUGIN = "/usr/libexec/rpcd/softether4-admin"
PAYLOAD = Path("tests/fixtures/softether-lifecycle-proposed.sh")


def changed(g, action):
    return rpc(g, "softether4-admin", "service", {"action": action})


def probe(g, result):
    g.boot()
    expected = hashlib.sha256(PAYLOAD.read_bytes()).hexdigest()
    g.command("mkdir -p /mnt/ci-patch && mount -t vfat -o ro /dev/vdb /mnt/ci-patch")
    g.command(f"printf '%s  %s\\n' {expected} /mnt/ci-patch/overlay.sh | sha256sum -c -")
    g.command(f"sh -n /mnt/ci-patch/overlay.sh && cat /mnt/ci-patch/overlay.sh >{PLUGIN} && umount /mnt/ci-patch")
    # Initial image boot can restart rpcd once while installing defaults.
    g.command(r"""i=0; until ip -4 addr show br-lan | grep -q '192\.168\.99\.1' &&
                  ubus list softether4-admin | grep -qx softether4-admin; do
                  i=$((i+1)); test "$i" -lt 40 || exit 1; sleep 1; done""".replace("\n"," "), timeout=50)
    g.command("sleep 3; ubus list softether4-admin | grep -qx softether4-admin")
    result["initial"] = rpc(g, "softether4-admin", "status", {})
    assert result["initial"].get("installed") and not result["initial"].get("running")
    assert changed(g, "bogus") == {"ok": False, "message": "invalid_action"}
    result["start"] = changed(g, "start")
    assert result["start"].get("message") == "service_queued", result["start"]
    g.command("i=0; until [ ! -d /var/run/softether4-admin.service.lock ] && pidof vpnserver >/dev/null && netstat -lnt | grep -q ':5555 '; do i=$((i+1)); test \"$i\" -lt 62 || exit 1; sleep 1; done", timeout=70)
    result["started"] = rpc(g, "softether4-admin", "status", {})
    assert result["started"].get("last_service_result") == "applied" and result["started"].get("running"), result["started"]
    result["management"] = []
    # These credentials are synthetic and never leave the isolated guest.
    admin, hub = "UpgradeCiAdmin2026!", "CI_ONLY"
    cases = [
        ("server_status", "", "", "", ""),
        ("admin_password", "", "", "", admin),
        ("create_hub", admin, hub, "", "UpgradeCiVpn2026!"),
        ("create_user", admin, hub, "ci-only-user", ""),
        ("user_password", admin, hub, "ci-only-user", "UpgradeCiVpn2026!"),
        ("users", admin, hub, "", ""),
    ]
    try:
        for op,password,name,user,secret in cases:
            response = rpc(g, "softether4-admin", "manage",
                           {"op":op,"port":"5555","admin":password,"hub":name,"user":user,"secret":secret})
            result["management"].append({"op":op,"ok":response.get("ok"),"message":response.get("message")})
            assert response.get("ok"), op
            if op=="users":
                assert "ci-only-user" in response.get("output",""), op
    finally:
        result["stop"] = changed(g, "stop")
        assert result["stop"].get("message") == "service_queued", result["stop"]
        g.command("i=0; until [ ! -d /var/run/softether4-admin.service.lock ] && ! pidof vpnserver >/dev/null && ! netstat -lnt | grep -q ':5555 '; do i=$((i+1)); test \"$i\" -lt 62 || exit 1; sleep 1; done", timeout=70)
        result["stopped"] = rpc(g, "softether4-admin", "status", {})
        assert result["stopped"].get("last_service_result") == "applied" and not result["stopped"].get("running"), result["stopped"]


if __name__ == "__main__":
    code, vars_template = ovmf()
    shutil.copyfile(vars_template, Path("vm/vars.fd"))
    guest = Guest("softether-overlay", code, True, disk="fresh.img")
    result = {}
    rc = 0
    try:
        probe(guest, result)
    except Exception as exc:
        result["error"] = f"{type(exc).__name__}: {str(exc)[:300]}"
        rc = 1
    finally:
        guest.close()
    report = json.dumps(result, indent=2)
    (REPORT / "softether-overlay-result.json").write_text(report + "\n")
    print(report)
    raise SystemExit(rc)
