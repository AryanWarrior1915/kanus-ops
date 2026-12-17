"""Read-only, bounded source-location hints for an owner-operated Linux console."""
import argparse, json, math, os, pathlib, re, stat, time
HINTS = ("gui.go", "attachments.go", "connections.go", "rebuilt_license.go",
         "rebuilt_model.go", "mcp_http.go", "panelmodel/model.go", "productcatalog/pricing.go")
PRUNE = frozenset((".git", "node_modules", ".cache", "vendor", ".ssh", ".gnupg"))
MOD_LIMIT = 65536
def open_root(value):
    path = pathlib.Path(value)
    if ".." in path.parts: raise ValueError("parent_traversal")
    path = pathlib.Path(os.path.abspath(path))
    fd = os.open(path.anchor, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in path.parts[1:]:
            nxt = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = nxt
        return fd, str(path)
    except Exception:
        os.close(fd)
        raise
def regular_hint(fd, name):
    current = os.dup(fd)
    try:
        parts = name.split("/")
        for part in parts[:-1]:
            nxt = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=current)
            os.close(current)
            current = nxt
        return stat.S_ISREG(os.stat(parts[-1], dir_fd=current, follow_symlinks=False).st_mode)
    except OSError: return False
    finally:
        os.close(current)
def find_sources(roots, max_seconds=20, max_entries=100000, max_depth=12, clock=time.monotonic):
    if (not roots or not math.isfinite(max_seconds) or not 0 < max_seconds <= 300
            or not 1 <= max_entries <= 1000000 or not 0 <= max_depth <= 64):
        raise ValueError("invalid_scan_limits")
    started = clock()
    counts = dict(entries=0, directories=0, module_files_read=0, module_candidates=0,
                  archives=0, symlinks_skipped=0, directories_pruned=0, errors=0)
    reasons, visited, candidates, archives = set(), set(), [], []
    output_limited = False
    def stopped():
        if clock() - started >= max_seconds:
            reasons.add("time_limit")
        if counts["entries"] >= max_entries:
            reasons.add("entry_limit")
        return bool(reasons & {"time_limit", "entry_limit"})
    def retain(rows, item, limit, key):
        nonlocal output_limited
        if len(item["path"]) > 4096:
            output_limited = True
            return
        rows.append(item)
        rows.sort(key=key)
        if len(rows) > limit:
            del rows[limit:]
            output_limited = True
    def inspect_module(fd, path):
        try:
            info = os.stat("go.mod", dir_fd=fd, follow_symlinks=False)
            if not stat.S_ISREG(info.st_mode):
                return
            if info.st_size > MOD_LIMIT: reasons.add("module_size_limit"); return
            mod_fd = os.open("go.mod", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
            with os.fdopen(mod_fd, "rb") as stream:
                if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                    reasons.add("module_changed")
                    return
                data = stream.read(MOD_LIMIT + 1)
            counts["module_files_read"] += 1
            if len(data) > MOD_LIMIT: reasons.add("module_size_limit"); return
            text = re.sub(r"/\*.*?\*/", "", data.decode("utf-8"), flags=re.S)
            lines = [x.split("//", 1)[0].strip() for x in text.splitlines()]
            directives = [x for x in lines if re.match(r"module(?:\s|$)", x)]
            if len(directives) == 1 and re.fullmatch(r'module\s+(?:kiyas|"kiyas")', directives[0]):
                hints = [name for name in HINTS if regular_hint(fd, name)]
                counts["module_candidates"] += 1
                retain(candidates, {"path": path, "score": len(hints), "hints_present": hints}, 10,
                       lambda x: (-x["score"], x["path"]))
        except FileNotFoundError: pass
        except (OSError, UnicodeError):
            counts["errors"] += 1
            reasons.add("module_unreadable")
    def walk(fd, path, depth):
        identity = os.fstat(fd)
        key = (identity.st_dev, identity.st_ino)
        if key in visited or stopped(): return
        visited.add(key)
        counts["directories"] += 1
        inspect_module(fd, path)
        with os.scandir(fd) as entries:
            while not stopped():
                entry = next(entries, None)
                if entry is None:
                    return
                counts["entries"] += 1
                try:
                    info = entry.stat(follow_symlinks=False)
                    child = path + "/" + entry.name
                    if stat.S_ISLNK(info.st_mode):
                        counts["symlinks_skipped"] += 1
                    elif stat.S_ISDIR(info.st_mode):
                        if entry.name in PRUNE:
                            counts["directories_pruned"] += 1
                        elif depth >= max_depth:
                            reasons.add("depth_limit")
                        else:
                            nested = os.open(entry.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                            try:
                                walk(nested, child, depth + 1)
                            finally:
                                os.close(nested)
                    elif stat.S_ISREG(info.st_mode) and re.search(r"kanus|kiyas|us[-_]?panel", entry.name, re.I) and entry.name.lower().endswith((".zip", ".tar", ".tgz", ".tar.gz")):
                        counts["archives"] += 1
                        retain(archives, {"path": child, "bytes": info.st_size, "source_name_hint": bool(re.search(r"source|src|kaynak", entry.name, re.I))}, 20, lambda x: (not x["source_name_hint"], x["path"]))
                except OSError:
                    counts["errors"] += 1
                    reasons.add("entry_unreadable_or_changed")
    for root in roots:
        if stopped(): break
        try:
            fd, path = open_root(root)
            try:
                walk(fd, path, 0)
            finally:
                os.close(fd)
        except (OSError, ValueError):
            counts["errors"] += 1
            reasons.add("root_unavailable_or_symlink")
    return {"schema_version": 1, "candidates": candidates, "archives": archives,
            "counters": counts, "scan_complete": not reasons, "scan_truncated": bool(reasons),
            "output_truncated": output_limited, "truncated": bool(reasons) or output_limited,
            "incomplete_reasons": sorted(reasons),
            "excluded_descendant_directory_names": sorted(PRUNE), "source_absence_proven": False,
            "file_content_scope": "bounded go.mod only; no source/archive/env content",
            "build": "NOT TESTED", "commercial_ready": False}
def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--roots", nargs="+", required=True)
    for flag, kind, default in (("--max-seconds", float, 20), ("--max-entries", int, 100000), ("--max-depth", int, 12)):
        parser.add_argument(flag, type=kind, default=default)
    args = parser.parse_args()
    try:
        report = find_sources(args.roots, args.max_seconds, args.max_entries, args.max_depth)
    except (ValueError, OSError):
        report = {"scan_complete": False, "truncated": True, "error_code": "invalid_scan_input",
                  "build": "NOT TESTED", "commercial_ready": False}
    print(json.dumps(report, ensure_ascii=True))
if __name__ == "__main__":
    main()
