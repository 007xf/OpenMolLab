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
script_dir="${0:A:h}"
repo_root="${script_dir:h}"
out_dmg="${2:-${app_src:h}/${app_stem// /-}-arm64.dmg}"
out_dmg="${out_dmg:A}"

if [[ -e "$out_dmg" ]]; then
  print -u2 "Error: output DMG already exists (refusing to overwrite): $out_dmg"
  exit 1
fi

gpl3_src="$repo_root/docs/licenses/GPL-3.0.txt"
mit_src="$repo_root/LICENSE"
notices_src="$repo_root/THIRD_PARTY_NOTICES.md"
for req_file in "$gpl3_src" "$mit_src" "$notices_src"; do
  if [[ ! -f "$req_file" ]]; then
    print -u2 "Error: required license/notice file not found: $req_file"
    exit 1
  fi
done

# Verify the .app bundle passes strict local ad-hoc signature verification before packaging.
/usr/bin/codesign --verify --strict "$app_src"

stage=$(mktemp -d "${out_dmg:h}/.openmollab-dmg.XXXXXX")
trap '[[ ! -d "$stage" ]] || rm -rf -- "$stage"' EXIT

/usr/bin/ditto "$app_src" "$stage/$app_name"
/bin/ln -s /Applications "$stage/Applications"
/bin/cp "$gpl3_src" "$stage/LICENSE-GPL-3.0.txt"
/bin/cp "$mit_src" "$stage/LICENSE-MIT-SOURCE.txt"
/bin/cp "$notices_src" "$stage/THIRD_PARTY_NOTICES.md"

cat > "$stage/LICENSE-DISTRIBUTION-NOTICE.txt" <<EOF
OpenMolLab ${version} — Bundled Distribution License Notice (GPL-3.0-or-later)
===========================================================================

[中文说明]
1. 整体分发许可证（GNU GPL-3.0-or-later）：
   本 macOS 发行镜像（.dmg / .app）内嵌了可选生物信息学引擎 primer3-py 2.4.0（许可证：
   GPL-2.0-or-later，含 libprimer3 / primer3_core / ntthal / oligotm 及热力学参数表）
   及 Apache-2.0 等兼容运行时依赖。因此，包含 primer3-py 的本发行版整体按
   GNU General Public License v3.0 or later（GPL-3.0-or-later）许可证分发。
   完整的 GNU GPL-3.0 许可证全文已随本镜像附在同目录 LICENSE-GPL-3.0.txt 中。

2. OpenMolLab 源码许可证（MIT）：
   OpenMolLab 项目自身源码按 MIT 许可证开源（见同目录 LICENSE-MIT-SOURCE.txt）。
   primer3-py 仅为可选依赖（[project.optional-dependencies.engines]），其全部调用收敛
   在 services/api/openmollab/thermo.py 单一模块中；不包含 primer3-py 的核心安装仅使用
   宽松许可依赖。全部 54 项锁定依赖及第三方声明见同目录 THIRD_PARTY_NOTICES.md。

3. 对应源码获取地址（Corresponding Source）：
   - primer3-py 2.4.0（GPL-2.0-or-later）：
     GitHub: https://github.com/libnano/primer3-py
     PyPI:   https://pypi.org/project/primer3-py/2.4.0/
     底层 Primer3 C 核心：https://github.com/primer3-org/primer3
   - OpenMolLab ${version} 对应源码：
     随发布页提供的源码归档包（OpenMolLab-${version}-source.zip，由仓库内
     tools/build-source-archive.py 生成）或项目发布渠道获取。

[English Notice]
1. Combined Distribution License (GNU GPL-3.0-or-later):
   This macOS binary distribution (.dmg / .app) bundles the optional bioinformatics
   engine primer3-py 2.4.0 (licensed under GPL-2.0-or-later, including libprimer3 /
   primer3_core / ntthal / oligotm and thermodynamic parameter tables) together with
   GPLv3-compatible runtime dependencies (including Apache-2.0 packages). Accordingly,
   this distribution containing primer3-py is distributed as a whole under the
   GNU General Public License v3.0 or later (GPL-3.0-or-later).
   The verbatim full text of GNU GPL-3.0 is included alongside this notice in
   LICENSE-GPL-3.0.txt.

2. OpenMolLab Source Code License (MIT):
   OpenMolLab's own source code is licensed under the MIT License (see
   LICENSE-MIT-SOURCE.txt). primer3-py is strictly an optional extra
   ([project.optional-dependencies.engines]) isolated in services/api/openmollab/thermo.py;
   core source installations without primer3-py use only permissive dependencies.
   See THIRD_PARTY_NOTICES.md for the full 54-package audit and notices.

3. Corresponding Source Code Locations:
   - primer3-py 2.4.0 (GPL-2.0-or-later):
     GitHub: https://github.com/libnano/primer3-py
     PyPI:   https://pypi.org/project/primer3-py/2.4.0/
     Upstream Primer3 C core: https://github.com/primer3-org/primer3
   - OpenMolLab ${version} Corresponding Source:
     Available via the accompanying source archive (OpenMolLab-${version}-source.zip,
     built with tools/build-source-archive.py) or the official release channel.
EOF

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
3. 打开应用后，通过「设置 (⌘,)」可查看 Python / Primer3 / BLAST+ 状态，
   并指定本地已安装的 NCBI BLAST+ bin 目录（应用默认 100% 离线，绝不自动联网下载）。
4. 许可证说明：本镜像包含可选引擎 primer3-py（GPL-2.0-or-later），因此整体按
   GNU GPL-3.0-or-later 分发；详见同目录 LICENSE-DISTRIBUTION-NOTICE.txt、
   LICENSE-GPL-3.0.txt 与 THIRD_PARTY_NOTICES.md。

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
3. Inside OpenMolLab, open "Settings (⌘,)" to inspect Python, Primer3, and BLAST+
   status and configure your local BLAST+ bin folder (100% offline; no binaries are
   downloaded automatically).
4. License: Because this DMG bundles optional primer3-py (GPL-2.0-or-later), the
   combined distribution is distributed as a whole under GNU GPL-3.0-or-later. See
   LICENSE-DISTRIBUTION-NOTICE.txt, LICENSE-GPL-3.0.txt, and THIRD_PARTY_NOTICES.md.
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
