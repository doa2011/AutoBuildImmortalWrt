# SPDX-License-Identifier: Apache-2.0
include $(TOPDIR)/rules.mk

PKG_LICENSE:=Apache-2.0
PKG_VERSION:=1.0.0
PKG_RELEASE:=1
LUCI_TITLE:=Verified project Release firmware upgrades
LUCI_DEPENDS:=+luci-base +luci-mod-system +ca-bundle +curl +jq +coreutils-timeout
LUCI_PKGARCH:=all

include $(TOPDIR)/feeds/luci/luci.mk
