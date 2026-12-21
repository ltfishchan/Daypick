#!/bin/bash
# Keep each restore/build pair together: WPF configurations share obj/project.assets.json.
set -euo pipefail
variant=$1
shift
# Use MSBuild properties for both commands. In particular, restore -r can set
# RuntimeIdentifiers without setting RuntimeIdentifier for conditional references.
case "$variant" in
  debug) set -- "$@" -p:Configuration=Debug ;;
  release) set -- "$@" -p:Configuration=Release -p:RuntimeIdentifier=win-x64 -p:SelfContained=true ;;
  smoke) set -- "$@" -p:Configuration=Debug -p:RuntimeIdentifier=win-x64 -p:DaypickSmoke=true ;;
  *) echo "Unknown build variant" >&2; exit 1 ;;
esac

if [[ "${DAYPICK_AUDIT_NUGET:-}" != 1 ]]; then
  exec dotnet build "$@"
fi

scratch="$(mktemp -d)"
trap 'rm -f "$scratch/NuGet.Config"; rmdir "$scratch"' EXIT
cat > "$scratch/NuGet.Config" <<'XML'
<configuration>
  <packageSources><add key="nuget.org" value="https://api.nuget.org/v3/index.json" /></packageSources>
  <auditSources><add key="nuget.org" value="https://api.nuget.org/v3/index.json" /></auditSources>
</configuration>
XML
dotnet restore "$@" --configfile "$scratch/NuGet.Config" --force \
  -p:NuGetAudit=true -p:NuGetAuditMode=all -p:NuGetAuditLevel=low -p:TreatWarningsAsErrors=true
dotnet build "$@" --no-restore
