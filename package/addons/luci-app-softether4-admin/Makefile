include $(TOPDIR)/rules.mk

PKG_NAME:=luci-app-softether4-admin
PKG_VERSION:=1.0.0
PKG_RELEASE:=2
PKG_LICENSE:=MIT
PKG_LICENSE_FILES:=LICENSE

include $(INCLUDE_DIR)/package.mk

define Package/$(PKG_NAME)
  SECTION:=luci
  PKGARCH:=all
  CATEGORY:=LuCI
  SUBMENU:=3. Applications
  TITLE:=LuCI administration for SoftEther VPN Server 4
  DEPENDS:=+luci-base +softethervpn-server +rpcd +jshn +coreutils-timeout
endef

define Package/$(PKG_NAME)/description
  Manage the existing SoftEther VPN 4 server in LuCI. Fixed loopback
  commands, no remote management listener or automatic firewall rules.
endef

define Build/Prepare
	mkdir -p $(PKG_BUILD_DIR)
	$(CP) ./LICENSE $(PKG_BUILD_DIR)/
endef

define Build/Compile
endef

define Package/$(PKG_NAME)/install
	$(CP) ./files/* $(1)/
	chmod 0755 $(1)/usr/libexec/rpcd/softether4-admin
endef

$(eval $(call BuildPackage,$(PKG_NAME)))
