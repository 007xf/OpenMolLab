#!/bin/zsh
# Build a zero-cost, offline, ad-hoc signed macOS DMG installer using built-in hdiutil.
# No paid Apple Developer ID signing or Apple notarization required.
set -euo pipefail

if [[ $# -lt 1 || $# -gt 2 ]]; then
  print -u2 "Usage: $0 <path/to/OpenMolLab.app> [output.dmg]"
  exit 2
fi

app_src="${1:A}"
if [[ ! -d "$app_src" || ! -f "$app_src/Contents/Info.plist" ]]; then
  print -u2 "Error: valid .app bundle not found: $app_src"
  exit 1
fi

app_name="${app_src:t}"
app_stem="${app_name%.app}"
version=$(/usr/libexec/PlistBuddy -c "Print :CFBundleShortVersionString" "$app_src/Contents/Info.plist" 2>/dev/null || echo "dev")
out_dmg="${2:-${app_src:h}/${app_stem// /-}-arm64.dmg}"
out_dmg="${out_dmg:A}"

if [[ -e "$out_dmg" ]]; then
  print -u2 "Error: output DMG already exists (refusing to overwrite): $out_dmg"
  exit 1
fi

# Verify the .app bundle passes strict local ad-hoc signature verification before packaging.
/usr/bin/codesign --verify --strict "$app_src"

stage=$(mktemp -d "${out_dmg:h}/.openmollab-dmg.XXXXXX")
trap '[[ ! -d "$stage" ]] || rm -rf -- "$stage"' EXIT

/usr/bin/ditto "$app_src" "$stage/$app_name"
/bin/ln -s /Applications "$stage/Applications"

cat > "$stage/README-FIRST-OPEN.txt" <<EOF
OpenMolLab ${version} — Zero-Cost Open-Source macOS Build (Ad-Hoc Signed)
=======================================================================

[中文说明]
本镜像为开源零成本自签名（ad-hoc signed）离线安装包，未经 Apple 付费开发者账号公证。
在新 Mac 上首次打开时，macOS Gatekeeper 可能会拦截并提示“无法验证开发者”或“已损坏”。

安装与首次打开步骤：
1. 将「${app_name}」拖入「Applications」文件夹。
2. 若双击提示无法打开，请打开「终端（Terminal）」执行一次清理隔离属性命令：
     xattr -cr "/Applications/${app_name}"
   或者右键点击应用图标 -> 选择「打开（Open）」-> 确认打开；
   或在「系统设置 -> 隐私与安全性」底部点击「仍要打开（Open Anyway）」。
3. 打开应用后，点击工具栏「环境自检与设置…」可查看 Python / Primer3 / BLAST+ 状态，
   并指定本地已安装的 NCBI BLAST+ bin 目录（应用默认 100% 离线，绝不自动联网下载）。

[English Instructions]
This DMG contains a zero-cost, locally ad-hoc signed open-source macOS build
(not signed with a paid Apple Developer ID and not Apple-notarized).

Install & First Launch on a New Mac:
1. Drag "${app_name}" into the "Applications" folder.
2. If macOS Gatekeeper blocks the first launch ("unverified developer" or "damaged"),
   either clear the download quarantine flag once in Terminal:
     xattr -cr "/Applications/${app_name}"
   or Control-click (Right-click) the app -> Open -> Open, or allow it under
   System Settings -> Privacy & Security -> "Open Anyway".
3. Inside OpenMolLab, open "Environment & Settings…" from the toolbar to inspect
   Python, Primer3, and BLAST+ status and configure your local BLAST+ bin folder
   (100% offline; no binaries are downloaded automatically).
EOF

vol_name="OpenMolLab ${version}"
/usr/bin/hdiutil create \
  -volname "$vol_name" \
  -srcfolder "$stage" \
  -format UDZO \
  -imagekey zlib-level=9 \
  -fs HFS+ \
  -ov \
  "$out_dmg" >/dev/null

/usr/bin/hdiutil verify "$out_dmg" >/dev/null
sha=$(/usr/bin/shasum -a 256 "$out_dmg" | awk '{print $1}')
size=$(/usr/bin/stat -f%z "$out_dmg")
print "Built DMG: $out_dmg"
print "Size:      $size bytes"
print "SHA-256:   $sha"
