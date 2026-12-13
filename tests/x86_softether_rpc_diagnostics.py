"""Compare direct, rpcd and init calls on the isolated disposable CI image."""
import json
from pathlib import Path
import shlex
import shutil

from x86_uefi_upgrade import Guest, ovmf

INIT = "/etc/init.d/softethervpnserver"
PLUGIN = "/usr/libexec/rpcd/softether4-admin"
REPORT = Path("report")


def run_wrapped(g, command):
    return g.command(
        "printf '\\nDIAG_BEGIN\\n'; (" + command
        + "); outcome=$?; printf '\\nDIAG_RC=%s\\n' \"$outcome\"", timeout=38
    ).split("\nDIAG_BEGIN\n", 1)[-1].split("\nUPGRADE_CI_", 1)[0]


def diagnostic(g):
    g.boot()
    g.command("ubus list softether4-admin | grep -qx softether4-admin")
    results = {}
    for action in ("status", "invalid"):
        payload = "{}" if action == "status" else '{"action":"bogus"}'
        method = "status" if action == "status" else "service"
        quoted = shlex.quote(payload)
        results["direct_" + action] = run_wrapped(g, f"printf '%s' {quoted} | timeout -k 1 9 {PLUGIN} call {method}")
        results["ubus_" + action] = run_wrapped(g, f"ubus -t 12 call softether4-admin {method} {quoted}")
    start_json = shlex.quote('{"action":"start"}')
    g.command(f"(ubus -t 23 call softether4-admin service {start_json} > /tmp/diag-rpc.out 2>&1; "
              "printf '%s\\n' \"$?\" > /tmp/diag-rpc.rc) </dev/null >/dev/null 2>&1 &")
    # Only inspect process and pipe metadata on the disposable candidate.
    snapshot = "date +%s; logread -e softethervpn | tail -12; ps w | grep -E '[s]oftether|[v]pn(server|cmd)|[r]pcd|[t]imeout';"
    snapshot += " for p in $(pidof vpnserver rpcd softether4-admin); do echo fd-for-$p; ls -l /proc/$p/fd | head -25; cat /proc/$p/wchan 2>/dev/null; echo; done"
    for i in range(3):
        results[f"snapshot_{i}"] = run_wrapped(g, f"sleep {3 if i == 0 else 4}; {snapshot}")
    results["rpc_start_result"] = run_wrapped(g, "i=0; while [ ! -f /tmp/diag-rpc.rc ] && [ $i -lt 18 ]; do sleep 1; i=$((i+1)); done; cat /tmp/diag-rpc.out /tmp/diag-rpc.rc")
    results["after_rpc_service"] = run_wrapped(g, "pidof vpnserver; netstat -lnt | grep -E ':(443|992|5555) ' || true")
    results["direct_init_stop"] = run_wrapped(g, f"timeout -k 1 7 {INIT} stop")
    results["direct_helper_start"] = run_wrapped(g, f"printf '%s' {start_json} | timeout -k 1 10 {PLUGIN} call service")
    results["after_direct_service"] = run_wrapped(g, "pidof vpnserver; logread -e softethervpn | tail -15")
    return results


if __name__ == "__main__":
    code, vars_template = ovmf()
    shutil.copyfile(vars_template, Path("vm/vars.fd"))
    guest = Guest("softether-diag", code, False, disk="fresh.img")
    try:
        evidence = diagnostic(guest)
    finally:
        guest.close()
    report = json.dumps(evidence, indent=2)
    (REPORT / "softether-diagnostics.json").write_text(report + "\n")
    print(report)
