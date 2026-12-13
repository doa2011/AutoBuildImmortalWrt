#!/usr/bin/env python3
"""Stage defaults for this x86 test image only, leaving other targets untouched."""
import argparse
import pathlib
import shutil

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("project", type=pathlib.Path)
parser.add_argument("out", type=pathlib.Path)
args = parser.parse_args()
project, out = args.project, args.out
assert not out.exists(), "Staging output already exists"
shutil.copytree(project / "files", out, symlinks=True)
shutil.copytree(project / "x86-64/release-files", out, symlinks=True, dirs_exist_ok=True)
script = out / "etc/uci-defaults/99-custom.sh"
text = script.read_text(encoding="utf-8")
entry = 'LOGFILE="/etc/config/uci-defaults-log.txt"'
wan_open = "uci set firewall.@zone[1].input='ACCEPT'"
password_reset = '''# 设置 root 默认无密码（清空 /etc/shadow 中 root 的密码哈希）
if [ -f /etc/shadow ]; then
    sed -i 's/^root:[^:]*:/root::/' /etc/shadow
    echo "root password cleared (no password)" >>$LOGFILE
fi'''
assert all(text.count(x) == 1 for x in (entry, wan_open, password_reset)), "Unreviewed default script revision"
guard = '''
# Do not apply factory networking, access or service defaults over a restore.
if [ -e /tmp/.iwrt-restoring-config ] || [ -f /sysupgrade.tgz ] || [ -f /tmp/sysupgrade.tar ]; then
    printf '%s\\n' 'Preserved upgrade: skipped factory defaults' >>"$LOGFILE"
    exit 0
fi
'''
fresh = '''# Leave root authentication as supplied by the base image.
# Do not start an unconfigured VPN server on a fresh install.
if [ -x /etc/init.d/softethervpnserver ]; then
    /etc/init.d/softethervpnserver disable
fi'''
script.write_text(
    text.replace(entry, entry + "\n" + guard)
        .replace(wan_open, "# The standard firewall already permits LAN management. Do not open WAN here.")
        .replace(password_reset, fresh), encoding="utf-8")
