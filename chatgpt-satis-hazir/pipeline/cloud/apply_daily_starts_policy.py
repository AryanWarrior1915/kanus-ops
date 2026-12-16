"""Explicit removal of the pinned worker's daily start cap; keep accounting."""
import ast
import hashlib
try:
    from .apply_daily_runtime_policy import TARGET, PolicyPatchError
except ImportError:
    from apply_daily_runtime_policy import TARGET, PolicyPatchError

CLAIM_SHA256 = '369fad4b6dce3fa0960640a5df62f8ada707eec042edd7063d2b0c6502a83442'

def patch_daily_starts_source(source):
    tree=ast.parse(source)
    if any(isinstance(n,ast.Name) and n.id.startswith('_kanus_daily_starts') for n in ast.walk(tree)):
        raise PolicyPatchError('daily_starts_already_patched')
    methods=[n for c in tree.body if isinstance(c,ast.ClassDef) and c.name=='LifecycleController'
             for n in c.body if isinstance(n,ast.FunctionDef) and n.name=='_claim']
    if len(methods)!=1 or hashlib.sha256(ast.dump(methods[0],include_attributes=False).encode()).hexdigest()!=CLAIM_SHA256:
        raise PolicyPatchError('daily_starts_claim_identity_mismatch')
    guards=[n for n in ast.walk(methods[0]) if isinstance(n,ast.If) and any(
        isinstance(x,ast.Constant) and x.value=='daily start budget exhausted' for s in n.body if isinstance(s,ast.Raise) for x in ast.walk(s))]
    if len(guards)!=1:raise PolicyPatchError('daily_starts_guard_count_mismatch')
    guards[0].test=ast.BoolOp(op=ast.And(),values=[ast.parse('_kanus_daily_starts_enforced(p)',mode='eval').body,guards[0].test])
    tree.body.extend(ast.parse('''
KANUS_DAILY_STARTS_DISABLED_FOR = %r
def _kanus_daily_starts_enforced(policy):
    return tuple(getattr(policy,k,None) for k in ('project','zone','instance','instance_id','model')) != KANUS_DAILY_STARTS_DISABLED_FOR
''' % (TARGET,)).body)
    ast.fix_missing_locations(tree)
    result=ast.unparse(tree)+'\n';compile(result,'<verified-daily-starts-policy>','exec');return result
