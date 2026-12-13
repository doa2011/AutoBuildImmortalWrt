#!/usr/bin/env bash
set -euo pipefail
scenario=${1:?scenario required}
[[ $scenario == luci || $scenario == january ]] || exit 2
mkdir -p report vm
name=immortalwrt-25.12.2-x86-64-generic-squashfs-combined-efi.img.gz
manifest=immortalwrt-25.12.2-x86-64-generic.manifest
# Validate only the two named, expected files, and neither paths nor alternate images.
(
    cd input
    awk -v a="$name" -v b="$manifest" '$2==a {print; na++} $2==b {print; nb++} END {if (na!=1 || nb!=1) exit 1}' SHA256SUMS \
        | sha256sum --strict -c -
)
new="input/$name"
sha256sum "$new" | cut -d' ' -f1 >vm/candidate.sha256
printf '%s\n' "$SOURCE_RUN_ID $SOURCE_HEAD_SHA" >report/source-build.txt
cp vm/candidate.sha256 report/candidate.sha256
cp "input/$manifest" report/candidate.manifest
gunzip -c "$new" >vm/fresh.img
test "$(stat -c%s vm/fresh.img)" = 1107590656
if [[ $scenario == january ]]; then
    curl --proto '=https' -fLSs --retry 2 --max-time 180 \
      'https://github.com/doa2011/AutoBuildImmortalWrt/releases/download/Autobuild-x86-64/immortalwrt-24.10.4-x86-64-generic-squashfs-combined-efi.img.gz' \
      --output vm/january.img.gz
    printf '%s  %s\n' 3d96a6a8e4e40ddbedb3b72a55c9cbfe772d6bad5b44a142506449899e63a2ff vm/january.img.gz | sha256sum -c -
    # January's known OpenWrt metadata trailer produces gzip status 2.
    gunzip -c vm/january.img.gz >vm/disk.img || test "$?" = 2
    test "$(stat -c%s vm/disk.img)" = 1107590656
    truncate -s 384M vm/carrier.img
    mformat -i vm/carrier.img -F ::
    mcopy -i vm/carrier.img "$new" ::/candidate.img.gz
fi
