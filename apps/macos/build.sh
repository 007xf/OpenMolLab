#!/bin/zsh
set -euo pipefail
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
script="${0:A:h}"
root="${script:h:h}"
support="${OPENMOLLAB_MAC_SUPPORT:-$HOME/.local/share/openmollab-tools}"
dest="${1:-$root/OpenMolLab.app}"
if [[ -e "$dest" ]]; then
  print -u2 "目标已存在；请选择一个新路径，避免覆盖已有应用：$dest"
  exit 1
fi
export UV_PROJECT_ENVIRONMENT="$support/macos-app-venv"
mkdir -p "$support"
(cd "$root/services/api"; uv sync --reinstall-package openmollab --locked --extra engines --no-dev --no-editable --python 3.13)
stage=$(mktemp -d "${dest:h}/.openmollab-bundle.XXXXXX")
trap '[[ ! -d "$stage" ]] || rm -rf -- "$stage"' EXIT
bundle="$stage/OpenMolLab.app"
mkdir -p "$bundle/Contents/MacOS" "$bundle/Contents/Resources"
mkdir -p "$bundle/Contents/Resources/Examples"
cp "$root/examples/linear-dna.gb" "$root/examples/linear-mrna.gb" "$bundle/Contents/Resources/Examples/"
cp "$root/examples/02 ToolUniverse/01 Catalog.json" "$bundle/Contents/Resources/Examples/ToolUniverseCatalog.json"
cp "$root/examples/02 ToolUniverse/02 References.json" "$bundle/Contents/Resources/Examples/ToolUniverseReferences.json"
# Reading packs are user imports. Only the two JSON tool and reference examples ship in the app.
# Build the menu from the same registry the bundled CLI and MCP server use.
"$UV_PROJECT_ENVIRONMENT/bin/python" -IB -m openmollab.cli tools check >/dev/null
"$UV_PROJECT_ENVIRONMENT/bin/python" -IB -m openmollab.cli tools export > "$bundle/Contents/Resources/ToolCatalog.json"
if [[ -f "$script/AppIcon.icns" ]]; then
  cp -f "$script/AppIcon.icns" "$bundle/Contents/Resources/AppIcon.icns"
fi
export MACOSX_DEPLOYMENT_TARGET=14.0
export CLANG_MODULE_CACHE_PATH="$stage/clang-cache"
xcrun swiftc -module-cache-path "$stage/swift-cache" -swift-version 5 -O "$script/Localization.swift" "$script/DesignTokens.swift" "$script/Support.swift" "$script/ClientStates.swift" "$script/Client.swift" "$script/PaperFiling.swift" "$script/PaperFilingViews.swift" "$script/PaperFilingSmoke.swift" "$script/PaperPack.swift" "$script/PaperShelf.swift" "$script/PaperAssistant.swift" "$script/PaperCatalog.swift" "$script/PaperPrompt.swift" "$script/PaperNotes.swift" "$script/PaperReader.swift" "$script/PaperSmoke.swift" "$script/PaperViews.swift" "$script/ToolIndex.swift" "$script/Literature.swift" "$script/LiteratureView.swift" "$script/ToolCatalogView.swift" "$script/APIServices.swift" "$script/AppRouter.swift" "$script/VectorExporter.swift" "$script/DesignStudioVisuals.swift" "$script/WorkspaceToolsView.swift" "$script/WorkspaceView.swift" "$script/WorkspaceSidebar.swift" "$script/WorkspaceEditor.swift" "$script/WorkspaceInspector.swift" "$script/main.swift" "$script/SmokeTestRunner.swift" "$script/SequenceViewer.swift" "$script/PlasmidMapView.swift" "$script/SequenceOverlaysView.swift" "$script/Measurements.swift" "$script/AIExport.swift" "$script/ProjectExchange.swift" "$script/Advanced.swift" "$script/PluginWorkbench.swift" "$script/Conversion.swift" "$script/DesignStudio.swift" "$script/DesignStudioTabs.swift" "$script/DesignStudioDemo.swift" "$script/PrimerWorkflowsVisuals.swift" "$script/PrimerWorkflowsView.swift" "$script/M6ToolsView.swift" "$script/M7ToolsView.swift" "$script/M8ToolsView.swift" "$script/PipelinesView.swift" "$script/ExperimentPlansView.swift" "$script/EnvironmentSettingsView.swift" -o "$bundle/Contents/MacOS/OpenMolLab"
embed="${OPENMOLLAB_EMBED_RUNTIME:-1}"
if [[ "$embed" == 1 ]]; then
  runtime="$bundle/Contents/Resources/PythonRuntime"
  launchers="$bundle/Contents/Resources/bin"
  mkdir -p "$launchers"
  /usr/bin/install -m 0755 "$root/tools/openmollab-local" "$root/tools/openmollab-mcp" "$launchers/"
  venv_python="$UV_PROJECT_ENVIRONMENT/bin/python"
  native_engine_args=()
  if [[ -n "${OPENMOLLAB_MINIMAP2_SOURCE_ARCHIVE:-}" ]]; then
    native_engine_args=(--archive "$OPENMOLLAB_MINIMAP2_SOURCE_ARCHIVE")
  fi
  "$venv_python" -B "$root/tools/build-minimap2-engine.py" "$bundle/Contents/Resources/Tools" "${native_engine_args[@]}"
  "$venv_python" -B "$root/tools/build-bio-kernels.py" "$bundle/Contents/Resources/Tools"
  base=$("$venv_python" -Ic 'import sys; print(sys.base_prefix)')
  packages=$("$venv_python" -Ic 'import sysconfig; print(sysconfig.get_path("purelib"))')
  version=$("$venv_python" -Ic 'import platform; print(platform.python_version())')
  if [[ "$version" != 3.13.* || ! -f "$base/lib/libpython3.13.dylib" || "$(uname -m)" != arm64 ]]; then
    print -u2 "独立构建需要 Apple Silicon 上可搬移的 uv CPython 3.13。"
    exit 1
  fi
  mkdir -p "$runtime/bin" "$runtime/lib/python3.13/site-packages"
  /usr/bin/ditto "$base/bin/python3.13" "$runtime/bin/python3.13"
  /usr/bin/ditto "$base/lib/libpython3.13.dylib" "$runtime/lib/libpython3.13.dylib"
  /usr/bin/ditto "$base/lib/python3.13" "$runtime/lib/python3.13"
  /usr/bin/ditto "$packages" "$runtime/lib/python3.13/site-packages"
  if [[ -d "$base/share" ]]; then /usr/bin/ditto "$base/share" "$runtime/share"; fi
  find "$runtime" -type d -name __pycache__ -prune -exec rm -rf -- {} +
  find "$runtime" -type f -name direct_url.json -path '*.dist-info/*' -delete
  HOME="$stage" PATH=/usr/bin:/bin "$runtime/bin/python3.13" -IB -c 'import pathlib,sys,mappy,openmollab.cli,primer3,pysam; assert pathlib.Path(openmollab.cli.__file__).is_relative_to(pathlib.Path(sys.executable).parent.parent)'
fi
"$UV_PROJECT_ENVIRONMENT/bin/python" - "$bundle" "$UV_PROJECT_ENVIRONMENT/bin/python" "$embed" <<'PY'
import pathlib, plistlib, sys
bundle, launch, embed = pathlib.Path(sys.argv[1]), sys.argv[2], sys.argv[3]
metadata = {"CFBundleIdentifier":"org.openmollab.desktop","CFBundleExecutable":"OpenMolLab",
    "CFBundleDisplayName":"OpenMolLab","CFBundleName":"OpenMolLab","CFBundlePackageType":"APPL",
    "CFBundleIconFile":"AppIcon",
    "CFBundleShortVersionString":"0.7.0","CFBundleVersion":"29",
    "CFBundleDocumentTypes":[{"CFBundleTypeName":"OpenMolLab Paper Pack",
        "LSItemContentTypes":["org.openmollab.papers"],"CFBundleTypeRole":"Viewer","LSHandlerRank":"Owner"}],
    "UTExportedTypeDeclarations":[{"UTTypeIdentifier":"org.openmollab.papers",
        "UTTypeDescription":"OpenMolLab Paper Pack","UTTypeConformsTo":["public.json"],
        "UTTypeTagSpecification":{"public.filename-extension":["omlpapers"]}}],
    "OpenMolLabWorkspace":".local/share/openmollab-dev-0.5","NSHighResolutionCapable":True}
if embed == "1":
    metadata["OpenMolLabBundledPython"] = "PythonRuntime/bin/python3.13"
else:
    metadata["OpenMolLabPython"] = launch
with (bundle/"Contents/Info.plist").open("wb") as f:
    plistlib.dump(metadata,f)
PY
codesign --force --sign - "$bundle"
codesign --verify --strict "$bundle"
mv -n -- "$bundle" "$dest"
test ! -d "$bundle"
print "已构建 $dest"
