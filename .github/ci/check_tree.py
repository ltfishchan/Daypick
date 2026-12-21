"""Scan every blob in the clean checkout index before running PR builds.

Keep rules and reviewed fixture digests aligned with the local Daypick pre-commit
scanner. Commit identity checks belong to the local hook, not the merge runner.
"""
import gzip
import hashlib
import io
import os
import re
import subprocess
import sys
from xml.parsers import expat
import zlib

LIMIT = 16 * 1024 * 1024
PRIVATE_DIRS = {".idea", "xcuserdata", "deriveddata", "backups"}
WINDOWS_FILES = {"workspace.dat", "interface-language.txt", "skipped-beta.txt"}
PRIVATE_NAMES = WINDOWS_FILES | {"workspace.json", "collaboration.json", "id_rsa", "id_ed25519", ".env"}
PRIVATE_SUFFIXES = (".enc", ".key", ".pem", ".p8", ".p12", ".pfx", ".keychain",
                    ".keychain-db", ".mobileprovision", ".provisionprofile", ".iml", ".xcuserstate")
CREDENTIAL_KEY = rb"(?:[\w-]*?(?:token|password|passphrase|secret|api[_-]?key|private[_-]?key))"
RULES = {
    "私钥": rb"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY(?: BLOCK)?-----",
    "GitHub 凭据": rb"(?:gh[pousr]_[A-Za-z0-9_]{30,}|github_pat_[A-Za-z0-9_]{40,})",
    "云服务或 API 凭据": rb"(?:AKIA|ASIA)[A-Z0-9]{16}|AIza[\w-]{35}|(?:(?<![a-zA-Z0-9])sk-|xox[bpars]-|glpat-)[\w-]{20,}",
    "授权信息": rb"(?i)\b(?:bearer|basic)[ \t]+[a-z0-9_./+=-]{20,}|https?://[^/\s:@]+:[^/\s@]+@",
    "明文凭据": (
        rb"(?i)(?<![\w-])" + CREDENTIAL_KEY
        + rb"""["']?[ \t]*[:=][ \t]*(?:"(?P<double>[^"\r\n\\]{12,})"|'(?P<single>(?:''|[^'\r\n\\]){12,})'|[a-z0-9_+/=-]{20,}"""
        rb"""|(?P<action>[^\s"'${},]*\$\{\{))"""
    ),
    "个人邮箱": rb"(?i)(?<![\w.+-])[\w.+-]+@(?:gmail|googlemail|outlook|hotmail|icloud|qq|163|126|yahoo)\.com\b",
    "本机用户目录": (
        rb"(?:/Users/|(?i:[a-z]:[\\/]+Users[\\/]+))[\w.\x80-\xff ()-]+(?=[\\/\r\n\t\x00\"'?&#=,;|:<>\]}\x60]|$)"
        rb"|/private/var/folders/[a-z0-9]{2}/"
    ),
    "Xcode 开发团队标识": rb"""["']?DEVELOPMENT_TEAM["']?\s*[:=]\s*["']?[A-Z0-9]{10}\b""",
}
RULES = {label: re.compile(pattern) for label, pattern in RULES.items()}


# Only mask the users segment of HTTP(S) routes. Preserve drive letters,
# queries, fragments, other private paths and offsets for line diagnostics.
# Stop at field separators, Markdown delimiters, doubled slashes and query
# assignments, including an outer query resuming after a nested URL.
HTTP_PATH = re.compile(
    r"(?i)(?<![a-z0-9_])https?://(?:[\w.-]+|\[[0-9a-f:]+\])(?::\d+)?"
    # A balanced pair belongs to one segment. A bare ')' can close a Markdown link.
    r"(?:/(?!/)[\w.%~+@-]*(?:(?:\([\w.%~+@-]*\)|（[\w.%~+@-]*）)[\w.%~+@-]*)*)*"
)


def mask_http_routes(data):
    # Unicode word characters include Chinese text but not adjacent punctuation.
    # Preserve arbitrary non-UTF-8 bytes and the offsets of all remaining matches.
    if b"://" not in data:
        return data
    text = data.decode("utf-8", "surrogateescape")
    masked = HTTP_PATH.sub(lambda m: re.sub(r"(?ai)(?<!:)/users(?=/)", "/route", m[0]), text)
    return masked.encode("utf-8", "surrogateescape")


# Exempt only whole references, never partial values or the rest of a file.
ENV_REFERENCE = re.compile(rb"\$\{[A-Za-z_][A-Za-z0-9_]*\}|%[A-Za-z_][A-Za-z0-9_]*%")


def action_access(name):
    return rb"(?:\." + name + rb"|\[\s*'" + name + rb"'\s*\])"


ACTIONS_REFERENCE = re.compile(
    rb"(?i)\$\{\{\s*(?:(?:secrets|vars)" + action_access(rb"[a-z_][a-z0-9_]*")
    + rb"|env" + action_access(rb"[a-z_][a-z0-9_-]*") + rb")\s*\}\}"
)

# A plain scalar may end at a line break or a whitespace-separated comment.
# Match only the reference itself so later assignments still get scanned.
ACTION_END = re.compile(rb"[ \t]*\r?$|[ \t]+#", re.MULTILINE)


YAML_FIELD = re.compile(
    rb"""(?i)^(?P<indent> *(?:- +)?)["']?""" + CREDENTIAL_KEY + rb"""["']?[ \t]*:[ \t]*(?P<value>.*)"""
)
YAML_BLOCK = re.compile(rb"[>|](?:[+-]?[1-9]?|[1-9][+-])(?:[ \t]+#.*)?")


def mixed_yaml_action(data):
    # A line break need not end a YAML scalar. Inspect indented continuations
    # of credential fields only, without consuming the next sibling or list item.
    lines = enumerate(io.BytesIO(data.removeprefix(b"\xef\xbb\xbf")), 1)
    item = next(lines, None)
    while item:
        number, line = item
        item = next(lines, None)
        field = YAML_FIELD.match(line)
        if not field:
            continue
        indent = len(field["indent"])
        first = field["value"].strip()
        block = YAML_BLOCK.fullmatch(first)
        if block or first.startswith(b"#"):
            first = b""
        value = bytearray(first)
        continued = False
        while item:
            raw = item[1]
            part = raw.strip()
            if part and len(raw) - len(raw.lstrip(b" ")) <= indent:
                break
            item = next(lines, None)
            if not part:
                continue
            if not block and part.startswith(b"#") and not value.startswith((b"'", b'"')):
                continue
            continued = True
            if value:
                value.extend(b" ")
            value.extend(part)
        if not continued or b"${{" not in value:
            continue
        # '#' is literal in block scalars and within quotes.
        scalar = value
        if not block:
            if value.startswith((b"'", b'"')):
                quote = value[:1]
                end = value.rfind(quote)
                if end and re.fullmatch(rb"(?:[ \t]+#.*)?", value[end + 1:]):
                    scalar = value[1:end]
                    if quote == b"'":
                        scalar = scalar.replace(b"''", b"'")
            else:
                scalar = re.split(rb"[ \t]+#", value, maxsplit=1)[0]
        if not ACTIONS_REFERENCE.fullmatch(scalar):
            return number
    return None


# Reviewed test literals, matched by exact bytes and path. Never exempt a whole test file.
FIXTURES = {
    "tests/GitTests.swift": {"3e55290b401d6a7b"},
    "tests/GitHubOAuthTests.swift": {"0eb1aba114e4993d"},
    "tests/MultiRepositoryTests.swift": {"c0cf4b11aa2d494f", "ea64a53aed59c9e3", "5bbfcdb92b4ac079"},
    "tests/NativeTests.swift": {"4a632336faec8a38"},
    "tests/RepositorySyncTests.swift": {"cba9bcf6ddf009f4", "4a632336faec8a38"},
    "tests/StorageTests.swift": {"837fda61d46ffe48"},
}


def git(*args):
    return subprocess.check_output(["git", "--no-replace-objects", *args], stderr=subprocess.DEVNULL)


def private_path(path):
    path = path.lower()
    *folders, name = path.split("/")
    return (bool(PRIVATE_DIRS.intersection(folders)) or name in PRIVATE_NAMES
            or (name.endswith(".tmp") and any(name.startswith(f + ".") for f in WINDOWS_FILES))
            or name.endswith(PRIVATE_SUFFIXES) or (name.startswith(".env.") and name != ".env.example")
            or path == "daypickpreview/daypickpreview.xcodeproj/project.xcproj")


def index_blobs():
    for entry in git("ls-files", "--stage", "-z").split(b"\0"):
        if not entry:
            continue
        header, path = entry.split(b"\t", 1)
        mode, oid, stage = header.split()
        if stage != b"0" or mode == b"160000":
            sys.exit("Cannot scan unresolved entries or submodules.")
        yield os.fsdecode(path), oid


def utf32_text(data):
    # Expat does not accept raw UTF-32. Test four-byte signatures before
    # UTF-16 (which shares the first two bytes of the little-endian BOM).
    if data.startswith((b"\0\0\xfe\xff", b"\xff\xfe\0\0")):
        return data.decode("utf-32")
    if re.match(rb"\x00{3}[< \t\r\n]", data) and data.lstrip(b"\0 \t\r\n").startswith(b"<"):
        return data.decode("utf-32-be")
    if re.match(rb"[< \t\r\n]\x00{3}", data) and data.lstrip(b"\0 \t\r\n").startswith(b"<"):
        return data.decode("utf-32-le")
    return None


def is_nuget_candidate(path, data):
    # --configfile accepts arbitrary filenames. XML element names cannot contain
    # character references, but the key and value attributes can.
    if path.rsplit("/", 1)[-1].lower() == "nuget.config":
        return True
    xml = data.removeprefix(b"\xef\xbb\xbf")
    if data.startswith((b"\xff\xfe", b"\xfe\xff", b"<\0", b"\0<")):
        xml = data[2:] if data[:2] in (b"\xff\xfe", b"\xfe\xff") else data
        xml = xml.replace(b"\0", b"")
    return xml.lstrip().startswith(b"<") and re.search(
        rb"(?i)<(?:configuration|packageSourceCredentials|add)(?=[\s/>])", xml
    )


def comment_then_prose(data):
    # Do not treat an XML root, declaration or DTD after comments as prose.
    pos = re.match(rb"(?:\xef\xbb\xbf)?\s*", data).end()
    if not data.startswith(b"<!--", pos):
        return False
    whitespace = re.compile(rb"\s*")
    while data.startswith(b"<!--", pos):
        end = data.find(b"-->", pos + 4)
        if end < 0:
            return False
        pos = whitespace.match(data, end + 3).end()
    return not data.startswith(b"<", pos)


# Extract just complete start tags from prose, respecting quoted '>' characters.
ADD_TAG = re.compile(rb"""(?i)<add(?=[\s/>])[^<>"']*(?:(?:"[^"<]*"|'[^'<]*')[^<>"']*)*>""")


def markdown_problem(data):
    line, previous = 0, 0
    for tag in ADD_TAG.finditer(data):
        if not re.search(rb"(?i)\skey\s*=", tag[0]):
            continue
        line += data.count(b"\n", previous, tag.start())
        previous = tag.start()
        problem = nuget_problem(tag[0], fragment=True, line_offset=line)
        if problem:
            return problem
    return None


def nuget_problem(data, *, fragment=False, line_offset=0):
    # Use the XML parser for attribute order, quoting, encodings and character references.
    parser = expat.ParserCreate()
    problem = None

    def reject_doctype(*_):
        raise ValueError("Unexpected DTD")

    def check_element(name, attrs):
        nonlocal problem
        if name.lower() != "add" or problem:
            return
        if not any(k.lower() == "key" and v.lower() == "cleartextpassword" for k, v in attrs.items()):
            return
        # NuGet substitutes %NAME%. Do not expand it or consult the process environment.
        for key, value in attrs.items():
            if key.lower() == "value" and value and not re.fullmatch(r"%[A-Za-z_][A-Za-z0-9_]*%", value):
                problem = f"第 {line_offset + parser.CurrentLineNumber} 行疑似含有 NuGet 明文凭据"

    parser.StartDoctypeDeclHandler = reject_doctype
    parser.StartElementHandler = check_element
    parser.Parse(data, not fragment)
    return problem


def check_file(path, oid):
    if private_path(path):
        return "本机配置、数据或密钥文件"
    for label, pattern in RULES.items():
        if pattern.search(os.fsencode(path)):
            return f"文件名疑似含有{label}"
    if int(git("cat-file", "-s", oid)) > LIMIT:
        return "文件超过扫描上限"
    data = git("cat-file", "blob", oid)
    if data.startswith(b"\x1f\x8b"):
        with gzip.GzipFile(fileobj=io.BytesIO(data)) as archive:
            data = archive.read(LIMIT + 1)
        if len(data) > LIMIT:
            return "解压后超过扫描上限"
    decoded = utf32_text(data)
    if decoded is not None:
        data = decoded.encode()
    xml = is_nuget_candidate(path, data)
    prose = path.lower().endswith((".md", ".markdown")) and (not xml or comment_then_prose(data))
    if xml and not prose:
        problem = nuget_problem(decoded if decoded is not None else data)
        if problem:
            return problem
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        data = data.decode("utf-16").encode()
    if prose:
        problem = markdown_problem(data)
        if problem:
            return problem
    if path.lower().endswith((".yaml", ".yml")):
        line = mixed_yaml_action(data)
        if line:
            return f"第 {line} 行疑似含有明文凭据"
    for label, pattern in RULES.items():
        subject = data
        if label == "本机用户目录":
            subject = mask_http_routes(data)
        for match in pattern.finditer(subject):
            if label == "明文凭据":
                if match["action"]:
                    ref = ACTIONS_REFERENCE.match(subject, match.start("action"))
                    if ref and ACTION_END.match(subject, ref.end()):
                        continue
                literal = match["double"] or match["single"] or b""
                if match["single"] and path.lower().endswith((".yaml", ".yml")):
                    literal = literal.replace(b"''", b"'")
                if ENV_REFERENCE.fullmatch(literal) or ACTIONS_REFERENCE.fullmatch(literal):
                    continue
            if path in FIXTURES and hashlib.sha256(match[0]).hexdigest()[:16] in FIXTURES[path]:
                continue
            line = data.count(b"\n", 0, match.start()) + 1
            return f"第 {line} 行疑似含有{label}"
    return None


def check():
    failed = False
    count = 0
    for count, (path, oid) in enumerate(index_blobs(), 1):
        problem = check_file(path, oid)
        if problem:
            # Even a filename can contain a credential or a runner command.
            print(f"git ls-files entry #{count}: {problem}", file=sys.stderr)
            failed = True
    if not count:
        sys.exit("Empty index. No files checked.")
    print(f"Scanned {count} tracked files.")
    return int(failed)


if __name__ == "__main__":
    try:
        sys.exit(check())
    except (expat.ExpatError, LookupError, OSError, EOFError, UnicodeError, subprocess.CalledProcessError, ValueError, zlib.error):
        sys.exit("Incomplete scan. Check the Git index, blob sizes and file encodings.")
