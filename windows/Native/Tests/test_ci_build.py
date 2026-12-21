"""Integration test for the audited build, using one shared assets file."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

BUILD = Path(__file__).resolve().parents[1] / "build.sh"

PROJECT = """<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <TargetFramework>net10.0</TargetFramework>
    <EnableDefaultCompileItems>false</EnableDefaultCompileItems>
    <Variant Condition="'$(Configuration)' == 'Release' and '$(SelfContained)' == 'true' and '$(RuntimeIdentifier)' == 'win-x64'">ReleaseOnly</Variant>
    <Variant Condition="'$(Configuration)' == 'Debug' and '$(DaypickSmoke)' == 'true' and '$(RuntimeIdentifier)' == 'win-x64'">SmokeOnly</Variant>
  </PropertyGroup>
  <ItemGroup Condition="'$(Variant)' != ''">
    <ProjectReference Include="$(Variant)/$(Variant).csproj" />
  </ItemGroup>
  <Target Name="ObserveRestore" BeforeTargets="Restore">
    <WriteLinesToFile File="trace" Lines="restore $(Variant)" />
    <Error Condition="'$(FailRestore)' == 'true'" Text="Synthetic restore failure" />
  </Target>
  <Target Name="ObserveBuild" BeforeTargets="PrepareForBuild">
    <WriteLinesToFile File="trace" Lines="build $(Variant)" />
  </Target>
</Project>
"""
DEPENDENCY = """<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup><TargetFramework>net10.0</TargetFramework></PropertyGroup>
  <ItemGroup><PackageReference Include="BouncyCastle.Cryptography" Version="2.7.0" /></ItemGroup>
</Project>
"""
VARIANTS = {"ReleaseOnly": "release", "SmokeOnly": "smoke"}


class AuditTests(unittest.TestCase):
    def test_conditional_dependencies_and_restore_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project = root / "Test.csproj"
            project.write_text(PROJECT)
            for variant in VARIANTS:
                (root / variant).mkdir()
                (root / variant / (variant + ".csproj")).write_text(DEPENDENCY)

            trace = root / "trace"
            assets = root / "obj/project.assets.json"
            for variant, mode in VARIANTS.items():
                for fail in (False, True):
                    with self.subTest(variant=variant, fail=fail):
                        trace.write_text("")
                        cmd = ["bash", BUILD, mode, project]
                        if fail:
                            cmd.append("-p:FailRestore=true")
                        result = subprocess.run(cmd, env=dict(os.environ, DAYPICK_AUDIT_NUGET="1"),
                                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
                        steps = trace.read_text().splitlines()
                        if fail:
                            self.assertNotEqual(result.returncode, 0)
                            self.assertIn(b"Synthetic restore failure", result.stdout)
                            self.assertEqual(steps, ["restore " + variant])
                            continue
                        self.assertEqual(result.returncode, 0, result.stdout.decode(errors="replace"))
                        self.assertEqual(steps, ["restore " + variant, "build " + variant])
                        graph = json.loads(assets.read_bytes())
                        names = {key.split("/")[0] for key in graph["libraries"]}
                        self.assertEqual(names.intersection(VARIANTS), {variant})
                        self.assertIn("BouncyCastle.Cryptography", names)
                        restore = graph["project"]["restore"]
                        audit = restore["restoreAuditProperties"]
                        self.assertEqual(audit["enableAudit"], "true")
                        self.assertEqual(audit["auditMode"], "all")
                        self.assertEqual(audit["auditLevel"], "low")
                        self.assertTrue(restore["warningProperties"]["allWarningsAsErrors"])
                        self.assertEqual(len(restore["configFilePaths"]), 1)


if __name__ == "__main__":
    unittest.main()
