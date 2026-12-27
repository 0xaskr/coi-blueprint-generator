#!/usr/bin/env bash
set -euo pipefail

repo_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
install_dir="${COI_INSTALL:?请设置 COI_INSTALL}"
manifest="${COI_MANIFEST:?请设置 COI_MANIFEST}"
valtest="${COI_VALTEST:?请设置 COI_VALTEST}"
managed="${COI_MANAGED:-$install_dir/Captain of Industry_Data/Managed}"
output="$repo_dir/local-data/coi/0.8.9.0/prototypes.json"
forward_args=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    --output)
      [[ $# -ge 2 ]] || { echo "--output 缺少路径" >&2; exit 2; }
      output="$2"
      shift 2
      ;;
    *)
      forward_args+=("$1")
      shift
      ;;
  esac
done

for required in "$install_dir" "$managed" "$manifest" "$valtest"; do
  [[ -e "$required" ]] || { echo "缺少依赖: $required" >&2; exit 1; }
done

run_dir="$(mktemp -d "${TMPDIR:-/tmp}/coi-sdk.XXXXXX")"
trap 'rm -rf "$run_dir"' EXIT
export DOTNET_CLI_HOME="$run_dir/cli-home"
export NUGET_PACKAGES="$run_dir/nuget"
export DOTNET_CLI_TELEMETRY_OPTOUT=1
export DOTNET_SKIP_FIRST_TIME_EXPERIENCE=1
export DOTNET_NOLOGO=1
export DOTNET_CLI_WORKLOAD_UPDATE_NOTIFY_DISABLE=1
export DOTNET_CLI_DO_NOT_USE_MSBUILD_SERVER=1
export MSBUILDDISABLENODEREUSE=1
export UseSharedCompilation=false
export DOTNET_GENERATE_ASPNET_CERTIFICATE=false
mkdir -p "$DOTNET_CLI_HOME" "$NUGET_PACKAGES"
mkdir -p "$run_dir/empty-feed"

dotnet restore "$repo_dir/tools/coi_sdk/CoI.Sdk.csproj" --ignore-failed-sources \
  -p:RestoreSources="$run_dir/empty-feed" -p:NuGetAudit=false \
  -p:CoiManagedDir="$managed" -p:ValTestPath="$valtest" \
  -p:BaseIntermediateOutputPath="$run_dir/obj/" -p:MSBuildProjectExtensionsPath="$run_dir/obj/"
dotnet build "$repo_dir/tools/coi_sdk/CoI.Sdk.csproj" --no-restore --no-self-contained \
  -p:CoiManagedDir="$managed" -p:ValTestPath="$valtest" \
  -p:BaseIntermediateOutputPath="$run_dir/obj/" -p:MSBuildProjectExtensionsPath="$run_dir/obj/" \
  -o "$run_dir/build"
dotnet "$run_dir/build/CoI.Sdk.dll" \
  --managed "$managed" --install "$install_dir" --manifest "$manifest" \
  --valtest "$valtest" --output "$output" "${forward_args[@]}"
