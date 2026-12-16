"""Explicit 2026-11-09 user policy: pinned ds-a100 uptime3600/idle600.
No counter reset, provider action, identity or other-worker limit change.
"""
import ast,hashlib
try:
    from .apply_daily_runtime_policy import TARGET,PolicyPatchError
except ImportError:
    from apply_daily_runtime_policy import TARGET,PolicyPatchError

def patch_runtime_source(source):
    tree=ast.parse(source)
    classes=[n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='WorkerPolicy']
    if len(classes)!=1:raise PolicyPatchError('worker_policy_class_not_verified')
    methods=[n for n in classes[0].body if isinstance(n,ast.FunctionDef) and n.name=='__post_init__']
    if len(methods)!=1:raise PolicyPatchError('worker_policy_validator_not_verified')
    expected='ab651b7c53922de926cb303129eac4639a0a732716f4c93ddfd8488469007f45'
    if hashlib.sha256(ast.dump(methods[0],include_attributes=False).encode()).hexdigest()!=expected:raise PolicyPatchError('worker_policy_validator_identity_mismatch')
    if any(isinstance(n,ast.Name) and n.id.startswith('_kanus_runtime_profile') for n in ast.walk(tree)):raise PolicyPatchError('runtime_profile_already_patched')
    methods[0].body.insert(0,ast.parse('_kanus_runtime_profile_apply(self)').body[0])
    helper='''
KANUS_RUNTIME_PROFILE_FOR = %r
def _kanus_runtime_profile_apply(policy):
    identity=tuple(getattr(policy,k,None) for k in ('project','zone','instance','instance_id','model'))
    if identity==KANUS_RUNTIME_PROFILE_FOR:
        if policy.max_uptime_seconds not in (1800,3600) or policy.idle_seconds!=600:
            raise ValueError('runtime profile source values not verified')
        object.__setattr__(policy,'max_uptime_seconds',3600)
        object.__setattr__(policy,'idle_seconds',600)
''' % (TARGET,)
    tree.body.extend(ast.parse(helper).body);ast.fix_missing_locations(tree)
    result=ast.unparse(tree)+'\n';compile(result,'<verified-runtime-profile>','exec');return result

