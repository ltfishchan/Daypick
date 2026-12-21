"""Exercise the PR scanner with synthetic data in a temporary Git index."""
import gzip
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCANNER = Path(__file__).with_name("check_tree.py").resolve()


class ScanTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        self.env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        self.git("init", "-q")

    def git(self, *args, data=None):
        return subprocess.check_output(["git", *args], cwd=self.root, env=self.env, input=data)

    def stage(self, name, data):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        self.git("add", "-f", "--", name)
        return path

    def scan(self, expected, reason, *redacted):
        result = subprocess.run([sys.executable, "-IB", SCANNER], cwd=self.root,
                                env=self.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                timeout=15)
        self.assertEqual(result.returncode, expected)
        for value in redacted:
            self.assertTrue(value not in result.stdout, "Scanner disclosed input")
        self.assertTrue(reason.encode() in result.stdout, "Missing expected diagnostic")
        self.assertNotIn(b"Traceback", result.stdout)
        return result.stdout

    def test_full_index_and_redaction(self):
        token = b"ghp_" + b"x" * 36
        path = self.stage("a\n::warning::hidden", token)
        path.write_bytes(b"safe")
        self.stage("z", b"safe")
        output = self.scan(1, "GitHub", token, b"::warning::")
        self.assertIn(b"2 tracked files", output)
        self.git("add", "-A")
        path.write_bytes(token)
        self.scan(0, "2 tracked files")
        self.stage(token.decode(), b"safe")
        self.scan(1, "文件名疑似含有GitHub", token)

    def test_content_including_fixture_paths(self):
        token = b"github_pat_" + b"x" * 82
        cases = [
            (gzip.compress(token), "GitHub"), (token.decode().encode("utf-16"), "GitHub"),
            (b"-----BEGIN " + b"PRIVATE KEY-----", "私钥"),
            (b"person@" + b"gmail.com", "个人邮箱"),
            (b"client_secret=" + b"x" * 32, "明文凭据"),
            (b"/Users" + b"/fixture/config", "本机用户目录"),
            (b"Bearer " + b"x" * 32, "授权信息"),
            (b"AKIA" + b"X" * 16, "云服务或 API 凭据"),
            (b"DEVELOPMENT_TEAM = " + b"A" * 10, "Xcode 开发团队标识"),
        ]
        for data, reason in cases:
            with self.subTest(reason=reason):
                self.stage("tests/GitTests.swift", data)
                self.scan(1, reason, data, token)

    def test_private_paths(self):
        self.stage(".env.example", b"NAME=")
        self.scan(0, "1 tracked files")
        for name in (".env.local", "release.key", "workspace.json", "Backups/file",
                     "collaboration.json", "archive.enc", ".idea/local.xml"):
            with self.subTest(name=name):
                self.stage(name, b"safe")
                self.scan(1, "本机配置、数据或密钥文件", name.encode())
                self.git("rm", "--cached", "-q", "--", name)

    def test_task_names_do_not_hide_api_keys(self):
        name = "docs/task-" + "management-introduction.md"
        self.stage(name, name.encode())
        self.scan(0, "1 tracked files")
        fake = b"sk-" + b"x" * 20
        self.stage(name, b"prefix " + fake)
        self.scan(1, "云服务或 API 凭据", fake)
        self.stage(name, b"safe")
        self.stage("task-" + fake.decode() + ".txt", b"safe")
        self.scan(1, "文件名疑似含有云服务或 API 凭据", fake)

    def test_windows_workspace(self):
        for name in ("workspace.dat", "Daypick/workspace.dat", "local/WORKSPACE.DAT",
                     "Daypick/workspace.dat.00000000-0000-0000-0000-000000000000.tmp",
                     "Daypick/interface-language.txt", "Daypick/skipped-beta.txt",
                     "Daypick/backups/1.dat"):
            with self.subTest(name=name):
                self.stage(name, bytes(64))
                self.scan(1, "本机配置、数据或密钥文件", name.encode())
                self.git("rm", "--cached", "-q", "--", name)
        self.stage("data/measurements.dat", b"safe")
        self.stage("docs/workspace.dat.md", b"safe")
        self.scan(0, "2 tracked files")

    def test_user_directories(self):
        for home in (r"C:" + r"\Users\Test User\local", r"D:" + r"\\users\\示例\\local",
                     r"C:" + r"\Users\demo", "/Users" + "/示例", "c:" + "/Users" + "/fixture/local", "/Users" + "/测试 用户/local"):
            with self.subTest(home=home):
                self.stage("paths", home.encode())
                self.scan(1, "本机用户目录", home.encode())
        self.stage("paths", b"https://example.invalid/users/demo/repos")
        self.scan(0, "1 tracked files")

    def test_only_complete_references_are_exempt(self):
        env = b"${" + b"DATABASE_PASSWORD}"
        action = b"${{" + b" secrets.TEST_TOKEN }}"
        indexed = b"${{" + b" secrets['TEST_TOKEN'] }}"
        def assignment(key, value, quote=b'"'):
            return key + b": " + quote + value + quote

        for ref in (env, action, indexed, b"%DATABASE_PASSWORD%"):
            self.stage("test.yml", assignment(b"password", ref))
            self.scan(0, "1 tracked files")
            self.stage("test.yml", assignment(b"password", ref + b"-suffix"))
            self.scan(1, "明文凭据", ref)
        self.stage("test.yml", assignment(b"token", action, b"'") + b"\n" + assignment(b"password", env, b"'"))
        self.scan(0, "1 tracked files")
        literal = b"x" * 16
        self.stage("test.yml", assignment(b"password", env) + b"\n" + assignment(b"token", literal))
        self.scan(1, "明文凭据", literal)

    def test_nuget_passwords(self):
        name = "nested/NuGet.Config"
        def config(row):
            return ("<configuration><packageSourceCredentials><test>" + row
                    + "</test></packageSourceCredentials></configuration>")
        for row in ('<add key="ClearTextPassword" value="demo"/>',
                    "<add value='demo'\n key='cleartextpassword' />",
                    '<add key="ClearTextPass&#119;ord" value="%NAME%-demo" />'):
            for encoding in ("utf-8", "utf-16"):
                self.stage(name, config(row).encode(encoding))
                self.scan(1, "NuGet 明文凭据", b"demo", name.encode())
        for row in ('<add key="ClearTextPassword" value="%DEMO_PASSWORD%" />',
                    '<add key="ClearTextPassword" value="" />',
                    '<add key="Username" value="demo" />'):
            self.stage(name, config(row).encode())
            self.scan(0, "1 tracked files")
        self.stage(name, config('<add key="ClearTextPassword" value="%TEST%" />'
                                '<add key="ClearTextPassword" value="demo" />').encode())
        self.scan(1, "NuGet 明文凭据", b"demo")
        self.stage(name, b"<configuration>")
        self.scan(1, "Incomplete scan")
        self.stage(name, b'<!DOCTYPE configuration><configuration/>')
        self.scan(1, "Incomplete scan")

    def test_custom_xml_configs(self):
        def config(value):
            return ('<?xml version="1.0"?>\n<!-- synthetic -->\n'
                    '<configuration><packageSourceCredentials><feed>'
                    '<add value="' + value + '" key="ClearTextPass&#119;ord" />'
                    '</feed></packageSourceCredentials></configuration>')

        for name, encoding in (("feeds/ci.config", "utf-8"), ("sources.XML", "utf-8-sig"),
                               ("extensionless", "utf-16"), ("test/feed.cfg", "utf-16-be")):
            with self.subTest(name=name):
                self.stage(name, config("sample").encode(encoding))
                self.scan(1, "NuGet 明文凭据", b"sample", name.encode())
                self.stage(name, config("%SYNTHETIC_NAME%").encode(encoding))
                self.scan(0, "tracked files")
        self.stage("ci.config", b'<configuration><add key="ClearTextPassword" value="x"/></configuration>')
        self.scan(1, "NuGet 明文凭据")
        self.stage("ci.config", b'<configuration><add key="Username" value="sample"/></configuration>')
        self.stage("other.config", b'key=value')
        self.stage("other.xml", b'<doc><!-- <add key="ClearTextPassword" value="sample"/> --></doc>')
        self.scan(0, "7 tracked files")
        self.stage("ci.config", b'<configuration><add key="ClearTextPassword"')
        self.scan(1, "Incomplete scan")

    def test_http_routes_and_local_paths(self):
        host = b"http:" + b"//users/demo/path"
        route = b"https://example.invalid" + b"/Users" + b"/demo/profile"
        self.stage("routes", host + b" " + route + b" https://example.invalid/users/admin/profile")
        self.scan(0, "1 tracked files")
        home = b"C:" + rb"\Users\Demo (Test)\local"
        mac = "/Users" + "/测试 (本机)/local"
        for data in (home, home.replace(b"\\", b"/"), route + b" " + home,
                     host + b"?file=" + mac.encode(), route + b"#" + home,
                     b"file://" + mac.encode(), home.replace(b"\\", b"\\\\")):
            self.stage("routes", data)
            self.scan(1, "本机用户目录", home, mac.encode())
        token = b"ghp_" + b"x" * 36
        self.stage("routes", route + b"/" + token)
        self.scan(1, "GitHub", token)

    def test_yaml_escaped_secrets_index(self):
        ref = b"${{" + b" secrets[''DEPLOY_TOKEN''] }}"
        for name in ("job.yml", "ci/steps.YAML"):
            with self.subTest(name=name):
                field = b"token: " + b"'"
                self.stage(name, field + ref + b"'")
                self.scan(0, "tracked files")
                for unsafe in (ref + b"-suffix", b"prefix-" + ref,
                               ref.replace(b"]", b"] || ''fallback''"), ref[:-1]):
                    self.stage(name, field + unsafe + b"'")
                    self.scan(1, "明文凭据", ref, b"fallback")
                self.git("rm", "--cached", "-q", "--", name)

    def test_http_path_boundaries(self):
        site = b"https://example.invalid"
        route = site + b"/api/v1" + b"/Users" + b"/demo/profile"
        mac = b"/Users" + b"/Example"
        win = b"D:" + rb"\Users\Example (Test)"
        for safe in (route + b"?view=all", b"[profile](" + route + b")",
                     site + b"?next=" + route, b"url=" + route + b",safe",
                     b"http:" + b"//users/demo?test=1"):
            self.stage("routes", safe)
            self.scan(0, "1 tracked files")
        for sep in (b",", b";", b"|", b")", b"]", b"=", b"/", b" ", b"\t"):
            with self.subTest(separator=sep):
                self.stage("routes", b"[link](" + route + sep + mac + b"/file")
                self.scan(1, "本机用户目录", mac)
        for value in (site + b"?next=" + route + b"&path=" + mac + b"/file",
                      site + b"?next=" + site + b"?home=" + mac + b"&more=1",
                      route + b"?home=" + win + b"&q=x", route + b"#" + mac + b"?x",
                      site + b"?file=" + mac + b"\tother", site + b"," + mac + b",x", route + b";dir=" + win + b";",
                      site + b"/redirect/" + mac + b"/file",
                      site + b"/path=" + win.replace(b"\\", b"/")):
            self.stage("routes", value)
            self.scan(1, "本机用户目录", mac, win)

    def test_unquoted_actions_values(self):
        key = b"api_token" + b": "
        ref = b"${{" + b" secrets.TEST_TOKEN }}"
        for safe in (ref, ref + b"  # comment", ref + b" \r\nnext: ok",
                     ref.replace(b".TEST_TOKEN", b"['TEST_TOKEN']")):
            self.stage("ci.yml", key + safe)
            self.scan(0, "1 tracked files")
        for value in (ref + b"-sample", ref + b" sample", ref + b"#sample",
                      ref.replace(b" }}", b" || 'sample' }}"), b"prefix-" + ref,
                      ref[:-1], ref + b"\n" + key + ref + b"sample"):
            self.stage("ci.yml", key + value)
            self.scan(1, "明文凭据", ref, b"sample")

    def test_env_and_vars_actions_values(self):
        field = b"password" + b": "
        for source in (b"env", b"vars"):
            for access in (b".TEST_NAME", b"['TEST_NAME']"):
                ref = b"${{ " + source + access + b" }}"
                for quote in (b"", b'"', b"'"):
                    value = ref.replace(b"'", b"''") if quote == b"'" else ref
                    self.stage("job.yaml", field + quote + value + quote)
                    self.scan(0, "1 tracked files")
                    self.stage("job.yaml", field + quote + value + b"-sample" + quote)
                    self.scan(1, "明文凭据", b"sample")
                self.stage("job.yaml", field + ref.replace(b" }}", b" || 'sample' }}"))
                self.scan(1, "明文凭据", b"sample")
        self.stage("job.yaml", field + ref + b" # " + field + b"x" * 24)
        self.scan(1, "明文凭据", b"x" * 24)

    def test_utf32_custom_configs(self):
        name = "feeds/no-extension"
        xml = ('<configuration><add key="ClearTextPass&#119;ord" value="sample"/>'
               '</configuration>')
        for codec, bom in (("utf-32-be", b"\0\0\xfe\xff"), ("utf-32-le", b"\xff\xfe\0\0")):
            for prefix, header in ((b"", ""), (b"", " \n"), (bom, '<?xml version="1.0" encoding="utf-32"?>')):
                with self.subTest(codec=codec, bom=bool(prefix), header=header):
                    data = header + xml
                    self.stage(name, prefix + data.encode(codec))
                    self.scan(1, "NuGet 明文凭据", "sample".encode(codec), b"sample")
                    self.stage(name, prefix + data.replace("sample", "%SAMPLE%").encode(codec))
                    self.scan(0, "1 tracked files")
        self.stage(name, xml.encode("utf-32-be")[:-1])
        self.scan(1, "Incomplete scan")

    def test_markdown_with_nuget_examples(self):
        intro = b"<!-- intro -->\n<!-- second -->\n"
        doc = intro + b"# Guide\n\n~~~xml\n"
        xml = b'<configuration><add key="ClearTextPass&#119;ord" value="%TEST%" /></configuration>'
        name = "guide.md"
        for preamble in (doc, b"\xef\xbb\xbf" + intro + b"~~~xml\n"):
            self.stage(name, preamble + xml + b"\n~~~")
            self.scan(0, "1 tracked files")
        self.stage(name, doc + xml + xml.replace(b"%TEST%", b"sample") + b"\n~~~")
        self.scan(1, "NuGet 明文凭据", b"sample")
        token = b"ghp_" + b"x" * 36
        self.stage(name, doc + xml + b"\n~~~\n" + token)
        self.scan(1, "GitHub", token)
        self.stage(name, doc + b"<add value='a>b'\nkey='ClearTextPassword'>\n</add>")
        self.scan(1, "第 6 行疑似含有 NuGet 明文凭据", b"a>b")
        self.stage(name, intro + xml.replace(b"%TEST%", b"sample"))
        self.scan(1, "NuGet 明文凭据", b"sample")
        self.stage(name, intro + b"<configuration>")
        self.scan(1, "Incomplete scan")
        self.stage(name, b"safe")
        self.stage("NuGet.Config", doc + xml)
        self.scan(1, "Incomplete scan")

    def test_multiline_yaml_actions(self):
        ref = b"${{" + b" secrets.TEST_TOKEN }}"
        key = b"  api_token" + b":"
        for style in (b"", b" >-", b" |", b" > # folded", b" |+2"):
            with self.subTest(style=style):
                start = key + style + b"\r\n    "
                self.stage("job.yml", start + ref + b"\n  next: sample")
                self.scan(0, "1 tracked files")
                for value in (ref + b"\n    sample", b"sample\n    " + ref,
                              ref.replace(b" }}", b" ||\n    'sample' }}")):
                    self.stage("job.yml", start + value)
                    self.scan(1, "明文凭据", ref, b"sample")
        for value in (b'"' + ref + b'\n    #suffix\n    "', ref + b"\n\n    suffix", b'"' + ref + b'\n    suffix"',
                      b"prefix\n    " + ref, b"|\n    " + ref + b"\n    #suffix"):
            with self.subTest(value=value):
                self.stage("job.yml", key + b" " + value)
                self.scan(1, "明文凭据", ref, b"suffix")
        self.stage("job.yml", b"\xef\xbb\xbf" + key + b" >\n    " + ref + b"\n    suffix")
        self.scan(1, "明文凭据", ref, b"suffix")
        self.stage("job.yml", key + b" " + ref + b"\n    # comment\n  other: sample")
        self.scan(0, "1 tracked files")

        self.stage("job.yml", key + b" >-\n    " + ref.replace(b"{{ ", b"{{\n    "))
        self.scan(0, "1 tracked files")
        self.stage("job.yml", key + b"\n    " + ref + b" # comment\n  next: ok")
        self.scan(0, "1 tracked files")

    def test_hyphenated_env_references(self):
        key = b"password" + b": "
        for access in (b".TEST-NAME", b"['TEST-NAME']"):
            ref = b"${{ env" + access + b" }}"
            for quote in (b"", b'"', b"'"):
                value = ref.replace(b"'", b"''") if quote == b"'" else ref
                with self.subTest(access=access, quote=quote):
                    self.stage("ci.yaml", key + quote + value + quote)
                    self.scan(0, "1 tracked files")
                    self.stage("ci.yaml", key + quote + value + b"-sample" + quote)
                    self.scan(1, "明文凭据", b"sample")
            self.stage("ci.yaml", key + ref.replace(b" }}", b" || 'sample' }}"))
            self.scan(1, "明文凭据", b"sample")
            self.stage("ci.yaml", key + b"|\n  " + ref)
            self.scan(0, "1 tracked files")

    def test_plain_markdown_nuget_passwords(self):
        safe = b'<add key="ClearTextPassword" value="%TEST%" />'
        bad = b"<add value='sample'\n key='ClearTextPass&#119;ord' />"
        for name, intro in (("Guide.md", b"# Intro\n~~~xml\n"), ("notes.Markdown", b"Example: ")):
            with self.subTest(name=name):
                self.stage(name, intro + safe + b"\n~~~")
                self.scan(0, "1 tracked files")
                self.stage(name, intro + safe + b"\n" + bad + b"\n~~~")
                self.scan(1, "NuGet 明文凭据", b"sample")
                self.git("rm", "--cached", "-q", "--", name)
        self.stage("Guide.md", b"Usage: <add arguments> " + safe)
        self.scan(0, "1 tracked files")
        self.stage("Guide.md", b"Example\n" + safe.replace(b"%TEST%", b"demo"))
        self.scan(1, "NuGet 明文凭据", b"demo")

    def test_http_route_segments(self):
        site = b"https://example.invalid/"
        mac = b"/Users" + b"/Example"
        win = b"C:" + rb"\Users\Example"
        for segment in ("中文", "docs(v2)", "(example)", "@team", "中文/(文档)/@team", "示例（中文）"):
            with self.subTest(segment=segment):
                route = site + segment.encode() + mac + b"/profile"
                self.stage("routes", b"[link](" + route + b") " + route + b"?q=ok")
                self.scan(0, "1 tracked files")
                for value in (route + b"?path=" + mac + b"&x=1", b"[link](" + route + b")" + mac,
                              route + b"," + win, site + b"?next=" + route + b"&path=" + win):
                    self.stage("routes", value)
                    self.scan(1, "本机用户目录", mac, win)
        for separator in ("，", "。", "；", "、", "）", "\u3000"):
            self.stage("routes", site + "文档".encode() + separator.encode() + mac + b"/file")
            self.scan(1, "本机用户目录", mac)
        self.stage("routes", b"\xff" + site + b"@team" + mac + b"/view\n\xfe" + win)
        self.scan(1, "第 2 行疑似含有本机用户目录", win)
        for value in (site + b"docs(v2)" + b")" + mac, site + b"(" + mac + b"/file)",
                      site + b"@team?path=" + win.replace(b"\\", b"/")):
            self.stage("routes", value)
            self.scan(1, "本机用户目录", mac, win)

    def test_incomplete_scan_fails(self):
        self.scan(1, "Empty index")
        for data in (b"\x1f\x8b", b"\xff\xfe\x00"):
            self.stage("data", data)
            self.scan(1, "Incomplete scan")
        oversized = bytes(16 * 1024 * 1024 + 1)
        self.stage("data", oversized)
        self.scan(1, "文件超过扫描上限")
        self.stage("data", gzip.compress(oversized))
        self.scan(1, "解压后超过扫描上限")
        self.stage("data", gzip.compress(b"safe"))
        self.scan(0, "1 tracked files")

    def test_unsupported_entries_and_missing_objects(self):
        oid = self.git("hash-object", "--stdin", data=b"absent").strip()
        for mode, stage, reason in [(b"100644", b"2", "unresolved"),
                                    (b"160000", b"0", "submodules"),
                                    (b"100644", b"0", "Incomplete scan")]:
            with self.subTest(mode=mode, stage=stage):
                self.git("read-tree", "--empty")
                self.git("update-index", "--index-info",
                         data=mode + b" " + oid + b" " + stage + b"\tentry\n")
                self.scan(1, reason)


if __name__ == "__main__":
    unittest.main()
