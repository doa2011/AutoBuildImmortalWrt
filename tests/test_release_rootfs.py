"""Non-root host test of the early restore guard and the fresh-image recipe."""
from pathlib import Path
import os
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
with tempfile.TemporaryDirectory() as name:
    d = Path(name)
    stage = d / "staged"
    subprocess.run([sys.executable, ROOT/"x86-64/prepare-release-rootfs.py", ROOT, stage], check=True)
    script = stage/"etc/uci-defaults/99-custom.sh"
    hook = stage/"lib/preinit/79_mark_restore"
    for item in (script, hook):
        subprocess.run(["sh","-n",item], check=True)
    s = script.read_text()
    assert "sed -i 's/^root:" not in s
    assert "uci set firewall.@zone[1].input='ACCEPT'" not in s
    assert "network.lan.ipaddr='192.168.99.1'" in s
    assert "/etc/init.d/softethervpnserver disable" in s
    assert (stage/"etc/immortal-release/build-id").read_text()=="x86-64-v25.12.2-r1\n"
    replacements = {
        "/tmp/.iwrt-restoring-config": d/"flag",
        "/sysupgrade.tgz": d/"archive.tgz",
        "/tmp/sysupgrade.tar": d/"archive.tar",
        "/etc/config/uci-defaults-log.txt": d/"boot.log",
    }
    boot = hook.read_text()
    for k,v in replacements.items():
        s=s.replace(k,str(v)); boot=boot.replace(k,str(v))
    cli = d/"99-check"
    cli.write_text(s)
    preinit = d/"check-hook"
    preinit.write_text('boot_hook_add() { "$2"; }\n'+boot)
    subprocess.run(["sh",preinit],check=True)
    assert not (d/"flag").exists(), "fresh boot incorrectly marked as restore"
    trapdir = d/"bin"
    trapdir.mkdir()
    (trapdir/"uci").write_text('#!/bin/sh\necho "unexpected uci call" >&2\nexit 59\n')
    (trapdir/"uci").chmod(0o755)
    env = {**os.environ, "PATH": f"{trapdir}:{os.environ['PATH']}"}
    for source in ("archive.tgz","archive.tar"):
        (d/source).touch()
        subprocess.run(["sh",preinit],check=True)
        assert (d/"flag").exists()
        (d/source).unlink()
        # Archive may already be consumed before UCI defaults run.
        result=subprocess.run(["sh","-ex",cli],env=env,check=True,capture_output=True,text=True)
        assert "uci " not in result.stderr
        assert (d/"boot.log").read_text()=="Preserved upgrade: skipped factory defaults\n"
        (d/"flag").unlink()
        (d/"boot.log").unlink()
print("PASS: factory recipe, both supported backup formats, and early no-write guard")
