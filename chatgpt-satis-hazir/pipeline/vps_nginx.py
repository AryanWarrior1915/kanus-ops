"""Nginx route transaction reused from the tested owner installer; only ports change."""

import dataclasses, glob, os, pathlib, re, stat

READONLY_CONFIG_DIRS = (pathlib.Path("/usr/share/nginx/modules-available"),)

READONLY_CONFIG_FILES = (pathlib.Path("/etc/letsencrypt/options-ssl-nginx.conf"),)


class Guard(Exception):
    pass


@dataclasses.dataclass
class Token:
    value: str
    start: int
    end: int
    punctuation: bool = False


@dataclasses.dataclass
class Node:
    words: list
    children: object = None


def tokenize(text):
    out, i = [], 0
    while i < len(text):
        if text[i].isspace():
            i += 1
            continue
        if text[i] == "#":
            end = text.find("\n", i)
            i = len(text) if end < 0 else end + 1
            continue
        start, value = i, ""
        if text[i] in "{};":
            out.append(Token(text[i], i, i + 1, True))
            i += 1
            continue
        quote = None
        while i < len(text):
            c = text[i]
            if quote:
                if c == quote:
                    quote = None
                    i += 1
                    continue
            elif c in "\"'":
                quote = c
                i += 1
                continue
            elif c.isspace() or c in "{};#":
                break
            if c == "\\":
                i += 1
                if i >= len(text):
                    raise Guard("nginx_escape_invalid")
                value += text[i]
                i += 1
            elif c == "$" and i + 1 < len(text) and text[i + 1] == "{":
                end = text.find("}", i + 2)
                if end < 0:
                    raise Guard("nginx_variable_invalid")
                value += text[i : end + 1]
                i = end + 1
            else:
                value += c
                i += 1
        if quote or i == start:
            raise Guard("nginx_quote_invalid")
        out.append(Token(value, start, i))
    return out


def parse(text):
    tokens, index = tokenize(text), 0

    def level(nested):
        nonlocal index
        nodes, words = [], []
        while index < len(tokens):
            token = tokens[index]
            index += 1
            if token.punctuation and token.value == "}":
                if not nested or words:
                    raise Guard("nginx_braces_invalid")
                return nodes
            if token.punctuation and token.value == "{":
                if not words:
                    raise Guard("nginx_block_invalid")
                nodes.append(Node(words, level(True)))
                words = []
            elif token.punctuation and token.value == ";":
                if not words:
                    raise Guard("nginx_directive_invalid")
                nodes.append(Node(words))
                words = []
            else:
                words.append(token)
        if nested or words:
            raise Guard("nginx_incomplete")
        return nodes

    return level(False)


def plan_routes(root, source_port=8790, target_port=8791):
    """Read the active include graph; reject a route shared with another site."""
    if (source_port, target_port) not in ((8790, 8791), (8791, 8792), (8792,8793), (8793,8794), (8794,8795)):
        raise Guard("unsupported_loopback_transition")
    root = pathlib.Path(root).resolve()
    sources, edits, usages, required = {}, {}, {}, set()
    visits = 0

    def file(path, target=False, location="", stack=()):
        nonlocal visits
        reference = pathlib.Path(path)
        path = reference.resolve()
        if path in stack:
            raise Guard("nginx_include_cycle: " + str(path))
        if not path.is_relative_to(root):
            allowed = path in READONLY_CONFIG_FILES or any(
                path.is_relative_to(p) for p in READONLY_CONFIG_DIRS
            )
            if not allowed or path.suffix != ".conf":
                raise Guard(
                    "nginx_include_outside_supported_paths: "
                    + str(reference)
                    + " -> "
                    + str(path)
                )
            st = path.stat()
            if (
                not stat.S_ISREG(st.st_mode)
                or st.st_uid != os.geteuid()
                or st.st_mode & 0o022
            ):
                raise Guard(
                    "nginx_external_config_owner_or_permissions_invalid: " + str(path)
                )
        visits += 1
        if visits > 512:
            raise Guard("nginx_include_graph_too_large")
        if path not in sources:
            if path.stat().st_size > 1 << 20:
                raise Guard("nginx_config_too_large: " + str(path))
            sources[path] = path.read_text()
        walk(parse(sources[path]), path, target, location, stack + (path,))

    def walk(nodes, path, target, location, stack):
        for node in nodes:
            values = [x.value for x in node.words]
            if values[0] == "server" and node.children is not None:
                names = [
                    x.value
                    for n in node.children
                    if n.words[0].value == "server_name"
                    for x in n.words[1:]
                ]
                is_target = "api.kanus.org" in names
                if is_target and any(n != "api.kanus.org" for n in names):
                    raise Guard("api_server_has_other_names")
                walk(node.children, path, is_target, "", stack)
                continue
            loc = location
            if values[0] == "location" and node.children is not None:
                if len(values) == 3 and values[1] == "=":
                    loc = values[2]
                elif len(values) == 2:
                    loc = values[1]
                else:
                    loc = ""
            if values[0] == "include":
                if node.children is not None or len(values) != 2 or "$" in values[1]:
                    raise Guard("dynamic_nginx_include")
                pattern = (
                    values[1] if values[1].startswith("/") else str(root / values[1])
                )
                paths = sorted(glob.glob(pattern))
                if not paths and not any(c in pattern for c in "*?["):
                    raise Guard("nginx_include_missing")
                for inc in paths:
                    file(inc, target, loc, stack)
            elif values[0] == "proxy_pass" and len(values) == 2:
                old = "http://127.0.0.1:" + str(source_port)
                if values[1] != old and not values[1].startswith(old + "/"):
                    if target and loc in {
                        "/v1/credits/status",
                        "/v1/models",
                        "/v1/chat/completions",
                    }:
                        raise Guard("unexpected_api_backend")
                    continue
                key = (path, node.words[1].start, node.words[1].end)
                usages.setdefault(key, set()).add(target)
                if target:
                    raw = sources[path][key[1] : key[2]]
                    if old not in raw:
                        raise Guard("escaped_proxy_authority")
                    edits[key] = raw.replace(
                        old, "http://127.0.0.1:" + str(target_port), 1
                    )
                    required.add(loc)
            if node.children is not None:
                walk(node.children, path, target, loc, stack)

    file(root / "nginx.conf")
    if not {
        "/healthz",
        "/v1/credits/status",
        "/v1/models",
        "/v1/chat/completions",
    }.issubset(required):
        raise Guard("required_api_routes_not_proven")
    if any(usages[key] != {True} for key in edits):
        raise Guard("api_route_shared_with_another_site")
    result = {}
    for key, replacement in sorted(edits.items(), key=lambda p: p[0][1], reverse=True):
        path, start, end = key
        if not path.is_relative_to(root):
            raise Guard("nginx_external_route_write_forbidden: " + str(path))
        result[path] = (
            result.get(path, sources[path])[:start]
            + replacement
            + result.get(path, sources[path])[end:]
        )
    for path in result:
        # Reject literal inline credentials rather than copying them to backups.
        for node in tokenize(sources[path]):
            if re.search(
                r"(?i)(bearer\s+[^$\s]|authorization:[^$]|us1\.[A-Za-z0-9_-]+\.)",
                node.value,
            ):
                raise Guard("inline_credential_in_route_file")
    return {p: (sources[p].encode(), text.encode()) for p, text in result.items()}


def atomic_write(path, data, mode, uid=0, gid=0):
    import tempfile

    fd, temporary = tempfile.mkstemp(prefix=".kanus-route-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as output:
            os.fchmod(output.fileno(), mode)
            os.fchown(output.fileno(), uid, gid)
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def rollback_routes(saved, changed):
    ok = True
    for path in reversed(changed):
        old, new, st = saved[path]
        try:
            current = path.read_bytes()
            if current == old:
                continue
            if current != new:
                ok = False
                continue
            atomic_write(path, old, stat.S_IMODE(st.st_mode), st.st_uid, st.st_gid)
        except Exception:
            ok = False
    return ok
