"""Apply the x86 stock-fw4 profile to the pinned GPL-3.0 Turbo ACC source."""
import re
import sys
from pathlib import Path


def replace_one(text, pattern, replacement):
    result, count = re.subn(pattern, lambda _: replacement, text, flags=re.M | re.S)
    if count != 1:
        raise RuntimeError(f"Upstream structure changed: {pattern}")
    return result


app = Path(sys.argv[1])
makefile = app / "Makefile"
make = makefile.read_text()
make = replace_one(make, r"^PKG_CONFIG_DEPENDS:=.*?(?=^LUCI_TITLE:=)", "")
make = replace_one(
    make, r"^LUCI_DEPENDS:=.*?(?=^LUCI_PKGARCH:=)",
    "LUCI_DEPENDS:=+luci-base +luci-compat +firewall4 +kmod-nft-offload +kmod-nft-fullcone +kmod-tcp-bbr\n",
)
make = replace_one(make, r"^define Package/\$\(PKG_NAME\)/config\n.*?^endef\n", "")
make = replace_one(make, r"^PKG_RELEASE:=1$", "PKG_RELEASE:=2")
makefile.write_text(make)

config = app / "root/etc/config/turboacc"
config.write_text(
    "config turboacc 'config'\n"
    "\toption enabled '0'\n"
    "\toption sw_flow '0'\n"
    "\toption fullcone_nat '0'\n"
    "\toption bbr_cca '0'\n"
)

init = app / "root/etc/init.d/turboacc"
init.write_text(replace_one(init.read_text(), r"^restart_utils=.*?(?=^check_status\(\))", """\
# Do not change an existing router's acceleration defaults on install/boot.
start() {
	config_load turboacc
	local enabled sw_flow fullcone_nat bbr_cca kernel_version
	config_get_bool enabled config enabled 0
	[ "$enabled" = 1 ] || return 0
	config_get_bool sw_flow config sw_flow 0
	config_get_bool fullcone_nat config fullcone_nat 0
	config_get_bool bbr_cca config bbr_cca 0
	kernel_version="$(uname -r)"

	[ -e "/lib/modules/$kernel_version/nft_flow_offload.ko" ] || sw_flow=0
	[ -e "/lib/modules/$kernel_version/nft_fullcone.ko" ] || fullcone_nat=0
	if [ "$bbr_cca" = 1 ]; then
		modprobe tcp_bbr || return 1
		sysctl -w net.ipv4.tcp_congestion_control=bbr || return 1
	elif [ "$(sysctl -n net.ipv4.tcp_congestion_control)" = bbr ]; then
		sysctl -w net.ipv4.tcp_congestion_control=cubic || return 1
	fi

	uci -q get firewall.@defaults[0] >/dev/null || return 1
	[ "$(uci -q get firewall.@defaults[0].flow_offloading)" = "$sw_flow" ] &&
		[ "$(uci -q get firewall.@defaults[0].flow_offloading_hw)" = 0 ] &&
		[ "$(uci -q get firewall.@defaults[0].fullcone)" = "$fullcone_nat" ] && return 0
	uci -q batch <<-EOF || return 1
		set firewall.@defaults[0].flow_offloading=$sw_flow
		set firewall.@defaults[0].flow_offloading_hw=0
		set firewall.@defaults[0].fullcone=$fullcone_nat
		commit firewall
	EOF
	/etc/init.d/firewall reload
}

stop() { return 0; }
restart() { start; }

"""))

model = app / "luasrc/model/cbi/turboacc.lua"
model_text = model.read_text()
model.write_text(replace_one(model_text, r"^-- nftables:.*?(?=^return m$)", """\
enabled = s:option(Flag, "enabled", translate("Manage acceleration with Turbo ACC"))
enabled.rmempty = false
enabled.default = "0"
enabled.description = translate("Off: leave firewall and TCP settings unchanged. This does not revert settings already applied.")

if nixio.fs.access("/lib/modules/" .. kernel_version .. "/nft_flow_offload.ko") then
    sw_flow = s:option(Flag, "sw_flow", translate("Software flow offloading"))
    sw_flow:depends("enabled", "1")
end
if nixio.fs.access("/lib/modules/" .. kernel_version .. "/nft_fullcone.ko") then
    fullcone_nat = s:option(Flag, "fullcone_nat", translate("FullCone NAT"))
    fullcone_nat:depends("enabled", "1")
end
if nixio.fs.access("/lib/modules/" .. kernel_version .. "/tcp_bbr.ko") then
    bbr_cca = s:option(Flag, "bbr_cca", translate("BBR CCA"))
    bbr_cca:depends("enabled", "1")
end

"""))

defaults = app / "root/etc/uci-defaults/luci-turboacc"
defaults.write_text("#!/bin/sh\n# Registration is provided by the package's ucitrack JSON.\nexit 0\n")
