"""Pinned-worker job window; no new lease, counter reset or other-worker change."""
import ast
import hashlib
try:
    from .apply_daily_runtime_policy import TARGET, PolicyPatchError
except ImportError:
    from apply_daily_runtime_policy import TARGET, PolicyPatchError

VERIFIED_RUNTIME_SHA256 = '9b6728c293c9bc2e6996cd838c7ae4914840f20164ed034137227d1122883b27'


def patch_request_window_source(source):
    if hashlib.sha256(source.encode()).hexdigest() != VERIFIED_RUNTIME_SHA256:
        raise PolicyPatchError('request_window_controller_identity_mismatch')
    tree = ast.parse(source)
    policy = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'WorkerPolicy')
    validator = next(n for n in policy.body if isinstance(n, ast.FunctionDef) and n.name == '__post_init__')
    # The original 1..600 validation runs first. Only an already valid, pinned
    # 60/10 policy is expanded, after all original identity/configuration checks.
    validator.body.append(ast.parse('_kanus_request_window_apply(self)').body[0])
    tree.body.extend(ast.parse('''
KANUS_REQUEST_WINDOW_FOR = %r
KANUS_REQUEST_WINDOW_SECONDS = 1200
def _kanus_request_window_apply(policy):
    identity = tuple(getattr(policy, k, None) for k in ('project','zone','instance','instance_id','model'))
    if identity == KANUS_REQUEST_WINDOW_FOR:
        if type(policy.request_seconds) is not int or policy.request_seconds != 600 or policy.max_uptime_seconds != 3600 or policy.idle_seconds != 600:
            raise ValueError('request window source policy not verified')
        object.__setattr__(policy, 'request_seconds', KANUS_REQUEST_WINDOW_SECONDS)
''' % (TARGET,)).body)
    ast.fix_missing_locations(tree)
    result = ast.unparse(tree) + '\n'
    compile(result, '<verified-request-window>', 'exec')
    return result
