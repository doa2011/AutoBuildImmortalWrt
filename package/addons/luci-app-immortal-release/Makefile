# SPDX-License-Identifier: Apache-2.0
include $(TOPDIR)/rules.mk

PKG_NAME:=luci-app-immortal-release
PKG_VERSION:=1.0.0
PKG_RELEASE:=3
PKG_LICENSE:=Apache-2.0

include $(INCLUDE_DIR)/package.mk

define Package/$(PKG_NAME)
  SECTION:=luci
  PKGARCH:=all
  CATEGORY:=LuCI
  SUBMENU:=3. Applications
  TITLE:=Verified project Release firmware upgrades
  DEPENDS:=+luci-base +luci-mod-system +ca-bundle +curl +jq +coreutils-timeout +coreutils-stat
endef

define Package/$(PKG_NAME)/description
  Check, validate, and manually install a compatible project Release.
endef

define Build/Prepare
	mkdir -p $(PKG_BUILD_DIR)
endef

define Build/Compile
endef

define Package/$(PKG_NAME)/install
	$(CP) ./root/. $(1)/
	$(INSTALL_DIR) $(1)/www
	$(CP) ./htdocs/. $(1)/www/
	chmod 0755 $(1)/usr/libexec/rpcd/immortal_release
endef

$(eval $(call BuildPackage,$(PKG_NAME)))
