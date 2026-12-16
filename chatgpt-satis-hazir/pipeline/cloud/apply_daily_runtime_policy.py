"""Explicitly authorized daily runtime policy change for the pinned worker only.

Build-time AST patch of three verified methods. No counters or other limits change.
Unknown live method implementations fail closed before publication/deployment.
"""

import ast
import hashlib
import json
import pathlib

TARGET = (
    "project-27082a40-6083-4952-9db",
    "europe-west4-b",
    "ds-a100",
    "6979174631840438511",
    "deepseek-v4.1-flash",
)
EXPECTED = {
    "acquire": "158005d6d23e1fd31f347e03dbdbab10f12e59110ff46229e8e67c09b08ecd59",
    "_claim": "bd19b2c523ff1e4ebd2e32cc3b09b85ffd7d23c0e32fdfaee78c0cd244f29b20",
    "_start_request_window": "d30f15391be73d13afa85a733c095f01516b552b39c5c8021a95e9bb06a2f2a7",
}


class PolicyPatchError(Exception):
    pass


def patch_source(source):
    tree = ast.parse(source)
    classes = [
        n
        for n in tree.body
        if isinstance(n, ast.ClassDef) and n.name == "LifecycleController"
    ]
    if len(classes) != 1 or any(
        isinstance(n, ast.Name) and n.id.startswith("_kanus_daily_runtime")
        for n in ast.walk(tree)
    ):
        raise PolicyPatchError("runtime_policy_surface_not_verified")
    methods = {
        n.name: n
        for n in classes[0].body
        if isinstance(n, ast.FunctionDef) and n.name in EXPECTED
    }
    if set(methods) != set(EXPECTED) or any(
        hashlib.sha256(ast.dump(n, include_attributes=False).encode()).hexdigest()
        != EXPECTED[name]
        for name, n in methods.items()
    ):
        raise PolicyPatchError("runtime_method_identity_mismatch_no_patch_applied")
    counts = {name: 0 for name in EXPECTED}

    class Transform(ast.NodeTransformer):
        def __init__(self, method):
            self.method = method

        def visit_If(self, node):
            self.generic_visit(node)
            if self.method == "acquire" and any(
                isinstance(n, ast.Constant)
                and n.value == "daily runtime budget exhausted"
                for n in ast.walk(node)
            ):
                node.test = ast.BoolOp(
                    op=ast.And(),
                    values=[
                        ast.parse("_kanus_daily_runtime_enforced(p)", mode="eval").body,
                        node.test,
                    ],
                )
                counts[self.method] += 1
            return node

        def visit_Assign(self, node):
            self.generic_visit(node)
            if self.method == "_claim" and any(
                isinstance(n, ast.Name) and n.id == "limit_due" for n in node.targets
            ):
                if (
                    not isinstance(node.value, ast.BoolOp)
                    or not isinstance(node.value.op, ast.Or)
                    or len(node.value.values) != 2
                ):
                    raise PolicyPatchError("daily_stop_expression_mismatch")
                node.value.values[1] = ast.BoolOp(
                    op=ast.And(),
                    values=[
                        ast.parse("_kanus_daily_runtime_enforced(p)", mode="eval").body,
                        node.value.values[1],
                    ],
                )
                counts[self.method] += 1
            if self.method == "_start_request_window" and any(
                isinstance(n, ast.Attribute) and n.attr == "daily_runtime_seconds"
                for n in ast.walk(node)
            ):
                counts[self.method] += 1
                return ast.If(
                    test=ast.parse(
                        "_kanus_daily_runtime_enforced(p)", mode="eval"
                    ).body,
                    body=[node],
                    orelse=[],
                )
            return node

    for name, node in methods.items():
        Transform(name).visit(node)
    if counts != {name: 1 for name in EXPECTED}:
        raise PolicyPatchError("daily_policy_patch_count_mismatch")
    helper = """
KANUS_DAILY_RUNTIME_DISABLED_FOR = %r
def _kanus_daily_runtime_enforced(policy):
    return tuple(getattr(policy,key,None) for key in ('project','zone','instance','instance_id','model')) != KANUS_DAILY_RUNTIME_DISABLED_FOR
""" % (TARGET,)
    tree.body.extend(ast.parse(helper).body)
    ast.fix_missing_locations(tree)
    result = ast.unparse(tree) + "\n"
    compile(result, "<verified-daily-runtime-policy>", "exec")
    return result


def main():
    target = json.loads(pathlib.Path("/app/kanus_go_target.json").read_text())
    if target.get("daily_runtime_enforced", True) is not False:
        return
    if (
        tuple(
            target.get(k)
            for k in ("project", "zone", "instance", "instance_id", "model")
        )
        != TARGET
    ):
        raise PolicyPatchError("daily_policy_target_not_verified")
    path = pathlib.Path("/app/inference_lifecycle.py")
    original = path.read_text()
    revised = patch_source(original)
    path.write_text(revised)
    print(
        json.dumps(
            {
                "daily_runtime_policy": "DISABLED_FOR_PINNED_WORKER",
                "counter_reset": False,
                "max_uptime": 1800,
                "idle": 600,
                "original_controller_sha256": hashlib.sha256(
                    original.encode()
                ).hexdigest(),
                "patched_controller_sha256": hashlib.sha256(
                    revised.encode()
                ).hexdigest(),
            }
        )
    )


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        raise SystemExit(
            "DAILY_POLICY_BLOCKED: "
            + (
                str(error)
                if isinstance(error, PolicyPatchError)
                else "source_not_verified"
            )
        ) from None
