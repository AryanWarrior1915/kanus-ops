"""Read-only inventory check for source files observed in the original .12 binaries.

This checks a minimum file inventory, never source behavior, provenance or a
reproducible build. It does not execute, import, compile or scan source content
for credentials. Run it against an explicitly selected, owner-authorized copy.
"""
import argparse
import errno
import hashlib
import json
import os
import pathlib
import re
import stat

INVENTORY = pathlib.Path(__file__).with_name("original_source_inventory.json")
MAX_MANIFEST_BYTES = 32 << 10
MAX_MODULE_BYTES = 64 << 10
MAX_FILE_BYTES = 2 << 20
MAX_TOTAL_BYTES = 32 << 20
EXPECTED_BINARIES = {
    "linux_amd64": "7107b16a32c76b4fb4bff959ea9bb57dd20b4285684752f00d533eb28fded332",
    "windows_amd64": "7a826392097bb2de86819c081a8b2610467780efb1e61540592afb5816bc9917",
}


class SourceInventoryError(Exception):
    """A fixed public reason code; never a source value or raw OS exception."""


def load_inventory():
    if INVENTORY.is_symlink() or not INVENTORY.is_file():
        raise SourceInventoryError("inventory_not_regular")
    data = INVENTORY.read_bytes()
    if len(data) > MAX_MANIFEST_BYTES:
        raise SourceInventoryError("inventory_bounds")
    try:
        value = json.loads(data)
        rows = value["required_files"]
        if (value["schema_version"] != 1 or value["module"] != "kiyas"
                or value["binary_sha256"] != EXPECTED_BINARIES
                or value["evidence"] != "linked_go_file_tables_minimum"
                or not isinstance(rows, list) or len(rows) != 68):
            raise ValueError()
        names = []
        counts = {platform: 0 for platform in EXPECTED_BINARIES}
        for row in rows:
            name, platforms = row["path"], row["platforms"]
            if (set(row) != {"path", "platforms"} or not isinstance(name, str)
                    or not re.fullmatch(r"[A-Za-z0-9_]+(?:/[A-Za-z0-9_]+)*\.go", name)
                    or len(name) > 256 or not isinstance(platforms, list)
                    or not platforms or len(platforms) != len(set(platforms))
                    or set(platforms) - set(counts)):
                raise ValueError()
            names.append(name)
            for platform in platforms:
                counts[platform] += 1
        if names != sorted(set(names)) or counts != {"linux_amd64": 57, "windows_amd64": 60}:
            raise ValueError()
    except (KeyError, TypeError, ValueError):
        raise SourceInventoryError("inventory_shape") from None
    return value, hashlib.sha256(data).hexdigest()


def _safe_directory(parent_fd, component):
    try:
        info = os.stat(component, dir_fd=parent_fd, follow_symlinks=False)
        if stat.S_ISLNK(info.st_mode):
            raise SourceInventoryError("symlink_rejected")
        if not stat.S_ISDIR(info.st_mode):
            raise SourceInventoryError("not_directory")
        return os.open(component, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                       dir_fd=parent_fd)
    except OSError as error:
        if error.errno == errno.ENOENT:
            raise SourceInventoryError("missing") from None
        raise SourceInventoryError("directory_unreadable_or_changed") from None


def _open_root(source_root):
    if not hasattr(os, "O_NOFOLLOW") or not hasattr(os, "O_DIRECTORY") or os.open not in os.supports_dir_fd:
        raise SourceInventoryError("safe_directory_open_unsupported")
    requested = pathlib.Path(source_root)
    if ".." in requested.parts:
        raise SourceInventoryError("parent_traversal_rejected")
    absolute = pathlib.Path(os.path.abspath(requested))
    descriptor = os.open(absolute.anchor, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for component in absolute.parts[1:]:
            next_descriptor = _safe_directory(descriptor, component)
            os.close(descriptor)
            descriptor = next_descriptor
        return descriptor
    except Exception:
        os.close(descriptor)
        raise


def _read_regular(root_fd, relative, limit):
    parent_fd = os.dup(root_fd)
    try:
        parts = pathlib.PurePosixPath(relative).parts
        for component in parts[:-1]:
            next_descriptor = _safe_directory(parent_fd, component)
            os.close(parent_fd)
            parent_fd = next_descriptor
        try:
            before = os.stat(parts[-1], dir_fd=parent_fd, follow_symlinks=False)
            if stat.S_ISLNK(before.st_mode):
                raise SourceInventoryError("symlink_rejected")
            if not stat.S_ISREG(before.st_mode):
                raise SourceInventoryError("not_regular")
            if before.st_size > limit:
                raise SourceInventoryError("file_bounds")
            descriptor = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                                 dir_fd=parent_fd)
            with os.fdopen(descriptor, "rb") as stream:
                opened = os.fstat(stream.fileno())
                if (not stat.S_ISREG(opened.st_mode)
                        or (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino)):
                    raise SourceInventoryError("file_changed")
                data = stream.read(limit + 1)
                after = os.fstat(stream.fileno())
            if len(data) > limit:
                raise SourceInventoryError("file_bounds")
            if (opened.st_size, opened.st_mtime_ns, opened.st_ctime_ns) != (after.st_size, after.st_mtime_ns, after.st_ctime_ns):
                raise SourceInventoryError("file_changed")
            return data
        except OSError as error:
            if error.errno == errno.ENOENT:
                raise SourceInventoryError("missing") from None
            raise SourceInventoryError("file_unreadable_or_changed") from None
    finally:
        os.close(parent_fd)


def _module_matches(data):
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return False
    # Ignore comments before identifying the sole module directive. This is
    # module identity validation, not a replacement for the Go module parser.
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    lines = [line.split("//", 1)[0].strip() for line in text.splitlines()]
    directives = [line for line in lines if re.match(r"module(?:\s|$)", line)]
    return len(directives) == 1 and bool(re.fullmatch(r'module[ \t]+(?:kiyas|"kiyas")', directives[0]))


def check_source(source_root):
    inventory, manifest_sha = load_inventory()
    report = {
        "status": "SOURCE_INVENTORY_BLOCKED", "source_inventory_complete": False,
        "expected_module": "kiyas", "module_verified": False,
        "inventory_sha256": manifest_sha, "required_file_count": len(inventory["required_files"]),
        "present_files": [], "missing_files": [], "blocked_files": [],
        "build": "NOT TESTED", "source_provenance": "NOT VERIFIED", "commercial_ready": False,
        "scope": "Minimum linked-source inventory only; no source execution, imports, network or credential scan",
    }
    descriptor = None
    try:
        descriptor = _open_root(source_root)
        module = _read_regular(descriptor, "go.mod", MAX_MODULE_BYTES)
        report["go_mod"] = {"bytes": len(module), "sha256": hashlib.sha256(module).hexdigest()}
        if not _module_matches(module):
            raise SourceInventoryError("module_mismatch")
        report["module_verified"] = True
        total = len(module)
        for row in inventory["required_files"]:
            name = row["path"]
            try:
                data = _read_regular(descriptor, name, MAX_FILE_BYTES)
                if total + len(data) > MAX_TOTAL_BYTES:
                    raise SourceInventoryError("total_bounds")
                total += len(data)
                report["present_files"].append({"path": name, "bytes": len(data),
                                                 "sha256": hashlib.sha256(data).hexdigest()})
            except SourceInventoryError as error:
                if str(error) == "missing":
                    report["missing_files"].append(name)
                else:
                    report["blocked_files"].append({"path": name, "code": str(error)})
                if str(error) == "total_bounds":
                    break
        report["bytes_hashed"] = total
        report["source_inventory_complete"] = not report["missing_files"] and not report["blocked_files"]
        report["status"] = ("SOURCE_INVENTORY_COMPLETE" if report["source_inventory_complete"] else
                            "SOURCE_INVENTORY_BLOCKED" if report["blocked_files"] else "SOURCE_INVENTORY_INCOMPLETE")
    except SourceInventoryError as error:
        report["blocked_files"].append({"path": "go.mod" if descriptor is not None else ".", "code": str(error)})
    except OSError:
        report["blocked_files"].append({"path": ".", "code": "source_unreadable"})
    finally:
        if descriptor is not None:
            os.close(descriptor)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-root", required=True, type=pathlib.Path,
                        help="Explicit owner-authorized module root; no default or automatic discovery")
    args = parser.parse_args()
    try:
        report = check_source(args.source_root)
    except SourceInventoryError as error:
        report = {"status": "SOURCE_INVENTORY_BLOCKED", "error": str(error),
                  "source_inventory_complete": False, "build": "NOT TESTED", "commercial_ready": False}
    print(json.dumps(report, ensure_ascii=True, indent=2))
    return 0 if report["source_inventory_complete"] else 2 if report.get("blocked_files") or report.get("error") else 1


if __name__ == "__main__":
    raise SystemExit(main())
