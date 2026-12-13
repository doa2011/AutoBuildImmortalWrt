#!/bin/bash
IB_ROOT="$(pwd -P)"
# Log file for debugging
# 目前支持少部分第三方软件apk 通过打开shell/apk-custom-packages.sh的注释来集成
source shell/apk-custom-packages.sh
echo "第三方apk软件包: $CUSTOM_PACKAGES"
LOGFILE="/tmp/uci-defaults-log.txt"
echo "Starting 99-custom.sh at $(date)" >> $LOGFILE
echo "编译固件大小为: $PROFILE MB"
echo "Include Docker: $INCLUDE_DOCKER"

echo "Create pppoe-settings"
mkdir -p  "$IB_ROOT/files/etc/config"

# 创建pppoe配置文件 yml传入环境变量ENABLE_PPPOE等 写入配置文件 供99-custom.sh读取
cat << EOF > "$IB_ROOT/files/etc/config/pppoe-settings"
enable_pppoe=${ENABLE_PPPOE}
pppoe_account=${PPPOE_ACCOUNT}
pppoe_password=${PPPOE_PASSWORD}
EOF

echo "cat pppoe-settings"
cat /home/build/immortalwrt/files/etc/config/pppoe-settings

if [ -z "$CUSTOM_PACKAGES" ]; then
  echo "⚪️ 未选择 任何第三方软件包"
else
  # ============= 同步第三方插件库==============
  # 同步第三方软件仓库run/apk
  echo "🔄 正在同步第三方软件仓库 Cloning run file repo..."
  store_repo="$(mktemp -d "${TMPDIR:-/tmp}/immortalwrt-apk.XXXXXXXX")" || exit 1
  if [ -n "${WUKONG_APK_REF:-}" ]; then
    git init -q "$store_repo" &&
    git -C "$store_repo" fetch -q --depth=1 https://github.com/wukongdaily/apk.git "$WUKONG_APK_REF" &&
    git -C "$store_repo" checkout -q --detach FETCH_HEAD &&
    test "$(git -C "$store_repo" rev-parse HEAD)" = "$WUKONG_APK_REF" || exit 1
  else
    git clone --depth=1 https://github.com/wukongdaily/apk.git "$store_repo" || exit 1
  fi

  # 拷贝 run/x86 下所有 run 文件和apk文件 到 extra-packages 目录
  mkdir -p "$IB_ROOT/extra-packages"
  cp -r "$store_repo/run/x86/"* "$IB_ROOT/extra-packages/" || exit 1
  rm -rf -- "$store_repo"

  # 说明：wukongdaily/store 是 24.10 的 IPK 源，已确认没有 25.12 可用的 APK，
  # 因此不再同步；上游适配包统一走 wukongdaily/apk。
  echo "✅ Run files copied to extra-packages:"
  # 解压并拷贝apk到packages目录
  sh shell/apk-prepare-packages.sh || exit 1
  ls -lah "$IB_ROOT/packages/"
fi


# Custom SDK/APK packages are inserted after the legacy prep script (which
# recreates packages/). They are indexed by ImageBuilder's normal signed flow.
if [ -n "${EXTRA_APK_DIR:-}" ]; then
    extra_names="luci-app-advancedplus luci-i18n-advancedplus-zh-cn luci-app-gecoosac luci-app-turboacc"
    (cd "$EXTRA_APK_DIR" && sha256sum -c SHA256SUMS) || exit 1
    mkdir -p "$IB_ROOT/packages" || exit 1
    for addon in "$EXTRA_APK_DIR/"*.apk; do
        test -s "$addon" || exit 1
        cp -f -- "$addon" "$IB_ROOT/packages/" || exit 1
    done
    CUSTOM_PACKAGES="$CUSTOM_PACKAGES $extra_names"
    if [ "${INCLUDE_RELEASE_ADDONS:-no}" = yes ]; then
        CUSTOM_PACKAGES="$CUSTOM_PACKAGES softethervpn-server softethervpn-base luci-app-softether4-admin luci-app-immortal-release"
    fi
fi

# 输出调试信息
echo "$(date '+%Y-%m-%d %H:%M:%S') - 开始构建固件..."

# ============= imm仓库内的插件==============
# 定义所需安装的包列表 下列插件你都可以自行删减
PACKAGES=""
PACKAGES="$PACKAGES curl"
PACKAGES="$PACKAGES luci-i18n-diskman-zh-cn"
PACKAGES="$PACKAGES luci-i18n-firewall-zh-cn"
PACKAGES="$PACKAGES luci-theme-argon"
PACKAGES="$PACKAGES luci-app-argon-config"
PACKAGES="$PACKAGES luci-i18n-argon-config-zh-cn"
#25.12
PACKAGES="$PACKAGES luci-i18n-package-manager-zh-cn"
PACKAGES="$PACKAGES luci-i18n-ttyd-zh-cn"
PACKAGES="$PACKAGES openssh-sftp-server"

# 文件管理器
PACKAGES="$PACKAGES luci-i18n-filemanager-zh-cn"
# ======== shell/apk-custom-packages.sh =======
# 合并imm仓库以外的第三方插件 暂时注释
PACKAGES="$PACKAGES $CUSTOM_PACKAGES"


# 判断是否需要编译 Docker 插件
if [ "$INCLUDE_DOCKER" = "yes" ]; then
    PACKAGES="$PACKAGES luci-i18n-dockerman-zh-cn"
    echo "Adding package: luci-i18n-dockerman-zh-cn"
fi

# 若构建openclash 则添加内核
if echo "$PACKAGES" | grep -q "luci-app-openclash"; then
    echo "✅ 已选择 luci-app-openclash，添加 openclash core"
    mkdir -p files/etc/openclash/core
    # Download clash_meta
    META_URL="https://raw.githubusercontent.com/vernesong/OpenClash/core/master/meta/clash-linux-amd64-v1.tar.gz"
    wget -qO- $META_URL | tar xOvz > files/etc/openclash/core/clash_meta
    chmod +x files/etc/openclash/core/clash_meta
    # Download GeoIP and GeoSite
    wget -q https://github.com/Loyalsoldier/v2ray-rules-dat/releases/latest/download/geoip.dat -O files/etc/openclash/GeoIP.dat
    wget -q https://github.com/Loyalsoldier/v2ray-rules-dat/releases/latest/download/geosite.dat -O files/etc/openclash/GeoSite.dat
    # Download latest openclash Client
    URL=$(curl -s https://api.github.com/repos/vernesong/OpenClash/releases/latest \
      | grep "browser_download_url.*apk" \
      | head -n1 \
      | cut -d '"' -f 4)
    echo "OpenClash latest apk: $URL"
    wget "$URL" -P "$IB_ROOT/packages/"
else
    echo "⚪️ 未选择 luci-app-openclash"
fi

if echo "$PACKAGES" | grep -q "luci-app-ssr-plus"; then
    echo "✅ 已选择 luci-app-ssr-plus，添加 mihomo core"
    mkdir -p files/usr/bin
    # Download mihomo
    MIHOMO_URL="https://github.com/MetaCubeX/mihomo/releases/download/v1.19.24/mihomo-linux-amd64-compatible-v1.19.24.gz"
    mkdir -p files/usr/bin
    wget -qO- "$MIHOMO_URL" | gzip -dc > files/usr/bin/mihomo
    chmod +x files/usr/bin/mihomo
    echo "✅ 已下载 mihomo core"
    ls -lah files/usr/bin
else
    echo "⚪️ 未选择 luci-app-ssr-plus"
fi

# 构建镜像
echo "$(date '+%Y-%m-%d %H:%M:%S') - Building image with the following packages:"
echo "$PACKAGES"

make image PROFILE="generic" PACKAGES="$PACKAGES" FILES="$IB_ROOT/files" ROOTFS_PARTSIZE=$PROFILE

if [ $? -ne 0 ]; then
    echo "$(date '+%Y-%m-%d %H:%M:%S') - Error: Build failed!"
    exit 1
fi

echo "$(date '+%Y-%m-%d %H:%M:%S') - Build completed successfully."
