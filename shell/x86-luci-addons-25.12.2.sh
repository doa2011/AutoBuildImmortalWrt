#!/usr/bin/env bash
# Resolve the requested packages for the exact x86/64 25.12.2 ABI.
set -euo pipefail

output=$(realpath -m -- "${1:?usage: $0 OUTPUT_DIR}")
mkdir -p "$output"
work=$(mktemp -d "${RUNNER_TEMP:-/tmp}/iwrt-addon.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
base=https://downloads.immortalwrt.org/releases/25.12.2/targets/x86/64
sdk=immortalwrt-sdk-25.12.2-x86-64_gcc-14.3.0_musl.Linux-x86_64.tar.zst
sdk_sha=4d4631f134c2f27215a91aa7ef5bf9a01ea96c2450d3b8a5c38048c32462ac60
project=$(cd -- "$(dirname -- "$0")/.." && pwd -P)

fetch() {
    curl --proto '=https' -fLsS --retry 3 --retry-all-errors \
        --connect-timeout 20 --max-time 600 "$1" -o "$2"
}
check_sha() {
    printf '%s *%s\n' "$1" "$2" | sha256sum --check -
}
checkout_exact() {
    local repo=$1 sha=$2 dest=$3
    git init -q "$dest"
    git -C "$dest" fetch -q --depth=1 "https://github.com/$repo.git" "$sha"
    git -C "$dest" checkout -q --detach FETCH_HEAD
    test "$(git -C "$dest" rev-parse HEAD)" = "$sha"
}

# Look for the exact upstream pair first. An integrity failure never falls back.
advanced_release=https://github.com/sirpdboy/luci-app-advancedplus/releases/download/v1.8.7
advanced=luci-app-advancedplus-1.8.7-r20251116.apk
zh=luci-i18n-advancedplus-zh-cn-0.apk
build_advanced=0
if fetch "$advanced_release/$advanced" "$work/$advanced" &&
   fetch "$advanced_release/$zh" "$work/$zh"; then
    check_sha 23a22f421e3f36a8278286044ec6ca5d44a7a42620a095d9c0e6081e8b13f7a3 "$work/$advanced"
    check_sha 48487e23e40b3b32acdad911caed71b3f7a858d39d308afa179aaa222c6c882e "$work/$zh"
else
    build_advanced=1
fi

sdk_tar=${SDK_TARBALL:-"$work/$sdk"}
if [[ -z ${SDK_TARBALL:-} ]]; then
    if command -v aria2c >/dev/null; then
        aria2c --dir="$work" --out="$sdk" --checksum="sha-256=$sdk_sha" \
            --check-integrity=true --file-allocation=none --max-tries=3 \
            --connect-timeout=20 --timeout=45 -x 6 -s 6 "$base/$sdk"
    else
        fetch "$base/$sdk" "$sdk_tar"
    fi
fi
check_sha "$sdk_sha" "$sdk_tar"
mkdir "$work/sdk"
tar --zstd --strip-components=1 -xf "$sdk_tar" -C "$work/sdk"
cd "$work/sdk"
apk="$PWD/staging_dir/host/bin/apk"

checkout_exact laipeng668/luci-app-gecoosac 2c406733bac34d1ee554aa103f6a76c1b535e0a6 "$work/geco"
checkout_exact chenmozhijin/turboacc 530092c532839efb96e9f328d34dbf3adff4b557 "$work/turbo"
addon=package/extra-luci
mkdir -p "$addon/geco" dl
cp -a "$work/geco/gecoosac" "$work/geco/luci-app-gecoosac" "$work/geco/LICENSE" "$addon/geco/"
cp -a "$work/turbo/luci-app-turboacc" "$addon/"
python3 "$project/shell/port-turboacc-25.12.2.py" "$addon/luci-app-turboacc"
for name in luci-app-softether4-admin luci-app-immortal-release; do
    test -f "$project/package/addons/$name/Makefile"
    cp -a "$project/package/addons/$name" "$addon/"
done

# Only the packaging and LuCI sources are open upstream. Pin and verify the
# publisher-provided x86_64 daemon, then let the SDK build its APK and LuCI APK.
daemon=gecoosac-2.2.20251015-ac_linux_amd64
fetch https://github.com/laipeng668/luci-app-gecoosac/releases/download/V2.2.20251015/ac_linux_amd64 "dl/$daemon"
check_sha 2fa24bce8cf2cb6923f8f01197eb68ca07507d61f1ecaefd0d1e82c7fde16086 "dl/$daemon"
readelf -h "dl/$daemon" | grep -qE 'Machine:.*(X86-64|x86-64)'

requested=(gecoosac luci-app-gecoosac luci-app-turboacc luci-app-softether4-admin luci-app-immortal-release)
targets=(package/extra-luci/geco/gecoosac/compile
         package/extra-luci/geco/luci-app-gecoosac/compile
         package/extra-luci/luci-app-turboacc/compile
         package/extra-luci/luci-app-softether4-admin/compile
         package/extra-luci/luci-app-immortal-release/compile)
if (( build_advanced )); then
    checkout_exact sirpdboy/luci-app-advancedplus aba81aa40e0f9aa1f1c5a69ee66a7a943a5f6384 "$work/advanced"
    mkdir "$addon/luci-app-advancedplus"
    git -C "$work/advanced" archive HEAD | tar -x -C "$addon/luci-app-advancedplus"
    requested+=(luci-app-advancedplus luci-i18n-advancedplus-zh-cn)
    targets+=(package/extra-luci/luci-app-advancedplus/compile)
fi

# SDK feeds.conf.default belongs to this release and pins the package sources.
# base supplies target libcap and lua/host, which are not in packages/luci.
./scripts/feeds update base luci packages
# curl/libcurl already come from the exact ImageBuilder repositories. Importing
# the optional curl source recipe into the SDK redeclares libcurl and results
# in PACKAGE_libcurl <-> LIBCURL_LDAP during Kconfig generation.
./scripts/feeds install libcap lua openssl-util coreutils luci-base luci-compat firewall4 kmod-nft-fullcone \
    softethervpn-server rpcd libubox luci-mod-system jq ca-bundle coreutils-timeout
test -f package/feeds/base/libcap/Makefile || {
    echo "SDK base feed did not install target libcap" >&2
    exit 1
}
{
    printf '%s\n' 'CONFIG_ALL_NONSHARED=n' 'CONFIG_ALL_KMODS=n' 'CONFIG_ALL=n'
    printf 'CONFIG_PACKAGE_%s=m\n' "${requested[@]}"
    if (( build_advanced )); then printf '%s\n' 'CONFIG_LUCI_LANG_zh_Hans=y'; fi
} >> .config
make defconfig 2>&1 | tee "$work/defconfig.log"
if grep -qi 'recursive dependency detected' "$work/defconfig.log"; then
    echo "SDK Kconfig is inconsistent" >&2
    exit 1
fi
for name in "${requested[@]}"; do
    grep -Fxq -e "CONFIG_PACKAGE_${name}=m" -e "CONFIG_PACKAGE_${name}=y" .config ||
        { echo "SDK did not select required package $name" >&2; exit 1; }
done
make -j"${BUILD_JOBS:-2}" "${targets[@]}" V=s

record_apk() {
    local name=$1 file=$2 kind=$3 expected meta
    expected=noarch
    if [[ "$name" == gecoosac ]]; then expected=x86_64; fi
    meta=$("$apk" adbdump "$file")
    if ! grep -Fxq "  name: $name" <<<"$meta" ||
       ! grep -Fxq "  arch: $expected" <<<"$meta"; then
        printf 'APK metadata mismatch: %s (expected name=%s arch=%s)\n' "$(basename "$file")" "$name" "$expected" >&2
        sed -nE '/^  (name|arch|version): /p' <<<"$meta" >&2
        return 1
    fi
    printf 'Verified APK: %s (%s)\n' "$name" "$expected"
    install -m 0644 "$file" "$output/"
    printf '%s\t%s\t%s\n' "$name" "$kind" "$(basename "$file")" >>"$work/sources.tsv"
}
for name in "${requested[@]}"; do
    matches=()
    while IFS= read -r -d '' file; do
        info=$("$apk" adbdump "$file")
        if grep -Fxq "  name: $name" <<<"$info"; then matches+=("$file"); fi
    done < <(find bin -type f -name "$name-*.apk" -print0)
    if (( ${#matches[@]} != 1 )); then
        echo "Expected one $name APK from SDK, found ${#matches[@]}" >&2
        exit 1
    fi
    record_apk "$name" "${matches[0]}" "SDK-25.12.2"
done
if (( ! build_advanced )); then
    record_apk luci-app-advancedplus "$work/$advanced" upstream-v1.8.7
    record_apk luci-i18n-advancedplus-zh-cn "$work/$zh" upstream-v1.8.7
fi
sort "$work/sources.tsv" >"$output/sources.tsv"
(cd "$output" && sha256sum -- *.apk > SHA256SUMS)
