"""NEW guard over the hash-verified GCEProvider; no new credential/worker/limit.
Start is delegated once; operation reads use the provider's existing transport.
Only confirmed, identity-bound failures may release an old start intent.
"""
import ast,contextlib,hashlib,inspect,math,pathlib,re,threading,urllib.parse,uuid

PROVIDER_SHA256='f2de2bc53ce4e292ab71d915234941b7ceea42de645c8de8d3d838bc5ced5667'
TARGET=('project-27082a40-6083-4952-9db','europe-west4-b','ds-a100','6979174631840438511','deepseek-v4.1-flash')
GOOGLE_HOSTS={'www.googleapis.com','compute.googleapis.com'}
FAILURE_CODES=frozenset({'provider_capacity_unavailable','provider_quota_exceeded','provider_permission_denied','provider_start_failed','provider_operation_unverified','provider_operation_read_failed','provider_start_pending','provider_intent_changed','provider_state_unavailable','request_canceled','startup_deadline_elapsed','owner_authority_check_failed'})
CAPACITY={'ZONE_RESOURCE_POOL_EXHAUSTED','ZONE_RESOURCE_POOL_EXHAUSTED_WITH_DETAILS','RESOURCE_POOL_EXHAUSTED'}
QUOTA={'QUOTA_EXCEEDED','RESOURCE_EXHAUSTED','LIMIT_EXCEEDED'}
PERMISSION={'PERMISSION_DENIED','FORBIDDEN'}

class StartFailure(RuntimeError):
    def __init__(self,code):
        self.code=code if code in FAILURE_CODES else 'provider_operation_unverified'
        super().__init__(self.code)

def identity(policy):return tuple(getattr(policy,k,None) for k in ('project','zone','instance','instance_id','model'))
def number(value):return type(value) in (int,float) and math.isfinite(value) and 0<=value<=1e12

def verified_prefix(provider,expected_digest=PROVIDER_SHA256):
    if type(provider).__name__!='GCEProvider':raise StartFailure('provider_operation_unverified')
    path=pathlib.Path(inspect.getsourcefile(type(provider)))
    if path.is_symlink() or path.stat().st_size>131072:raise StartFailure('provider_operation_unverified')
    source=path.read_bytes()
    if hashlib.sha256(source).hexdigest()!=expected_digest:raise StartFailure('provider_operation_unverified')
    if getattr(provider.transport,'__self__',None)is not provider or getattr(provider.transport,'__func__',None)is not type(provider)._http:
        raise StartFailure('provider_operation_unverified')
    tree=ast.parse(source)
    classes=[n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='GCEProvider']
    if len(classes)!=1:raise StartFailure('provider_operation_unverified')
    methods=[n for n in classes[0].body if isinstance(n,ast.FunctionDef) and n.name=='_http']
    if len(methods)!=1:raise StartFailure('provider_operation_unverified')
    calls=[n for n in ast.walk(methods[0]) if isinstance(n,ast.Call) and isinstance(n.func,ast.Attribute) and n.func.attr=='Request']
    if len(calls)!=1 or not calls[0].args:raise StartFailure('provider_operation_unverified')
    expr=calls[0].args[0]
    if not (isinstance(expr,ast.BinOp) and isinstance(expr.op,ast.Add) and isinstance(expr.left,ast.Constant) and type(expr.left.value)is str and isinstance(expr.right,ast.Name) and expr.right.id=='path'):
        raise StartFailure('provider_operation_unverified')
    base=expr.left.value;url=urllib.parse.urlsplit(base)
    if url.scheme!='https' or url.netloc not in GOOGLE_HOSTS or url.query or url.fragment or url.path not in ('','/','/compute','/compute/','/compute/v1','/compute/v1/'):
        raise StartFailure('provider_operation_unverified')
    return base

class GuardedGCEProvider:
    def __init__(self,controller,prefix):
        self.controller=controller;self.delegate=controller.provider;self.prefix=prefix;self.context=threading.local()
    def __getattr__(self,name):return getattr(self.delegate,name)
    @contextlib.contextmanager
    def request_scope(self,policy,reservation,cancel):
        previous=getattr(self.context,'request',None)
        self.context.request=(reservation,cancel,self.controller.clock())
        try:yield
        finally:self.context.request=previous
    def relative(self,policy,path):
        base=urllib.parse.urlsplit(self.prefix)
        if not path.startswith('/compute/v1/projects/'+policy.project+'/zones/'+policy.zone+'/operations') or not path.startswith(base.path):
            raise StartFailure('provider_operation_unverified')
        return path[len(base.path):]
    def checked_link(self,value,path):
        if not isinstance(value,str):raise StartFailure('provider_operation_unverified')
        u=urllib.parse.urlsplit(value)
        if u.scheme!='https' or u.netloc not in GOOGLE_HOSTS or u.query or u.fragment or u.path!=path:
            raise StartFailure('provider_operation_unverified')
    def checked_operation(self,p,request_id,value):
        if not isinstance(value,dict):raise StartFailure('provider_operation_unverified')
        name=value.get('name')
        if not isinstance(name,str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,179}',name):raise StartFailure('provider_operation_unverified')
        self.checked_link(value.get('selfLink'),'/compute/v1/projects/'+p.project+'/zones/'+p.zone+'/operations/'+name)
        self.checked_link(value.get('targetLink'),'/compute/v1/projects/'+p.project+'/zones/'+p.zone+'/instances/'+p.instance)
        if str(value.get('targetId'))!=p.instance_id or value.get('clientOperationId')!=request_id or value.get('operationType')!='start' or value.get('status') not in ('PENDING','RUNNING','DONE'):
            raise StartFailure('provider_operation_unverified')
        return value
    def read(self,p,path):
        try:return self.delegate.transport('GET',self.relative(p,path))
        except StartFailure:raise
        except Exception:raise StartFailure('provider_operation_read_failed') from None
    def get_operation(self,p,request_id,name):
        if not isinstance(name,str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,179}',name):raise StartFailure('provider_operation_unverified')
        value=self.read(p,'/compute/v1/projects/'+p.project+'/zones/'+p.zone+'/operations/'+name)
        return self.checked_operation(p,request_id,value)
    def find_operation(self,p,request_id,state):
        proof=state.get('op',{}).get('provider_operation')
        if isinstance(proof,dict) and isinstance(proof.get('name'),str):return self.get_operation(p,request_id,proof['name'])
        query=urllib.parse.urlencode({'filter':'(clientOperationId = "'+request_id+'") AND (targetId = "'+p.instance_id+'")','maxResults':2})
        result=self.read(p,'/compute/v1/projects/'+p.project+'/zones/'+p.zone+'/operations?'+query)
        if not isinstance(result,dict) or result.get('nextPageToken'):raise StartFailure('provider_operation_unverified')
        items=result.get('items',[])
        if not isinstance(items,list) or len(items)>1:raise StartFailure('provider_operation_unverified')
        if not items:raise StartFailure('provider_start_pending')
        return self.checked_operation(p,request_id,items[0])
    def active(self,state):
        leases=state.get('leases',{});now=self.controller.clock()
        if not isinstance(leases,dict):raise StartFailure('provider_state_unavailable')
        for lease in leases.values():
            if not isinstance(lease,dict) or not all(number(lease.get(k)) for k in ('expires','deadline')):raise StartFailure('provider_state_unavailable')
        return [lease for lease in leases.values() if lease['expires']>now and lease['deadline']>now]
    def state(self,p):
        value=self.controller.store.view(p.key)
        if not isinstance(value,dict):raise StartFailure('provider_state_unavailable')
        return value
    def request_id(self,value):
        try:ok=isinstance(value,str) and str(uuid.UUID(value))==value and uuid.UUID(value).version==4
        except (ValueError,TypeError,AttributeError):ok=False
        if not ok:raise StartFailure('provider_operation_unverified')
    def failure_code(self,operation):
        if operation['status']!='DONE':return None
        error=operation.get('error');http=operation.get('httpErrorStatusCode',0)
        if type(http)is not int or (http!=0 and not 400<=http<=599):raise StartFailure('provider_operation_unverified')
        if not error and not http:return None
        if error is not None and not isinstance(error,dict):raise StartFailure('provider_operation_unverified')
        if isinstance(error,dict) and not isinstance(error.get('errors',[]),list):raise StartFailure('provider_operation_unverified')
        codes={item.get('code') for item in error.get('errors',[]) if isinstance(item,dict) and isinstance(item.get('code'),str)} if isinstance(error,dict) else set()
        kinds=set()
        if codes&CAPACITY:kinds.add('provider_capacity_unavailable')
        if codes&QUOTA:kinds.add('provider_quota_exceeded')
        if codes&PERMISSION:kinds.add('provider_permission_denied')
        return next(iter(kinds)) if len(kinds)==1 else 'provider_start_failed'
    def remember(self,p,request_id,operation,code=None):
        state=self.state(p);epoch=state.get('epoch',0)
        proof={'name':operation['name']}
        if code:proof['failure_code']=code
        def record(s):
            op=s.get('op')
            if s.get('epoch',0)!=epoch or not isinstance(op,dict) or op.get('kind')!='start' or op.get('id')!=request_id:return False
            if op.get('provider_operation')!=proof:
                op['provider_operation']=proof;s['epoch']=epoch+1
            return True
        return self.controller.store.change(p.key,record)
    def repair_before_admission(self,p,reservation):
        if identity(p)!=TARGET:return
        if not self.controller.authorize(reservation):raise StartFailure('owner_authority_check_failed')
        state=self.controller.store.view(p.key) or {};op=state.get('op')
        if not isinstance(op,dict) or op.get('kind')!='start' or self.active(state):return
        request_id=op.get('id');self.request_id(request_id)
        operation=self.find_operation(p,request_id,state)
        if operation['status']!='DONE' or self.failure_code(operation)is None:raise StartFailure('provider_start_pending')
        vm=self.delegate.describe(p)
        if str(vm.get('id'))!=p.instance_id or vm.get('status')!='TERMINATED':raise StartFailure('provider_intent_changed')
        epoch=state.get('epoch',0)
        def clear(s):
            current=s.get('op')
            if s.get('epoch',0)!=epoch or not isinstance(current,dict) or current.get('id')!=request_id or current.get('kind')!='start' or self.active(s):return None
            # Only this confirmed failed runtime intent is released. No counter,
            # session timer, entitlement, or customer data is reset or deleted.
            s['op']=None;s['epoch']=epoch+1;s['phase']='start_failed'
            return s['epoch']
        new_epoch=self.controller.store.change(p.key,clear)
        if new_epoch is not None:self.controller._observe(p,vm,new_epoch)
    def operation_status(self,p):
        if identity(p)!=TARGET:raise StartFailure('provider_operation_unverified')
        state=self.controller.store.view(p.key) or {};op=state.get('op')
        result={'read_verified':True,'state':'none','active_resource_leases':len(self.active(state)),'state_write_sent':False,'provider_action_sent':False,'boot_seconds':p.boot_seconds,'request_seconds':p.request_seconds}
        if not isinstance(op,dict) or op.get('kind')!='start':return result
        request_id=op.get('id');self.request_id(request_id)
        operation=self.find_operation(p,request_id,state);code=self.failure_code(operation)
        vm=self.delegate.describe(p)
        if str(vm.get('id'))!=p.instance_id or vm.get('status')not in ('TERMINATED','RUNNING','PROVISIONING','STAGING','STOPPING'):raise StartFailure('provider_operation_unverified')
        result.update(state='failed' if code else 'succeeded' if operation['status']=='DONE' else 'pending',provider_failure_code=code,provider_vm_state=vm['status'],recovery_eligible=bool(code and vm['status']=='TERMINATED' and result['active_resource_leases']==0))
        return result
    def start(self,p,request_id):
        if identity(p)!=TARGET:return self.delegate.start(p,request_id)
        context=getattr(self.context,'request',None)
        if context and context[1] is not None and context[1].is_set():raise StartFailure('request_canceled')
        self.request_id(request_id);state=self.state(p);op=state.get('op')
        if not isinstance(op,dict) or op.get('id')!=request_id or op.get('kind')!='start':raise StartFailure('provider_intent_changed')
        if not self.active(state):raise StartFailure('request_canceled')
        proof=op.get('provider_operation')
        if isinstance(proof,dict):operation=self.get_operation(p,request_id,proof.get('name'))
        else:
            operation=self.delegate.start(p,request_id)
            if operation is None:return None # Original already-running fast path.
            operation=self.checked_operation(p,request_id,operation)
        self.remember(p,request_id,operation)
        context=getattr(self.context,'request',None)
        started=context[2] if context else self.controller.clock()
        deadline=started+p.boot_seconds
        while True:
            code=self.failure_code(operation)
            if code:
                self.remember(p,request_id,operation,code)
                raise StartFailure(code)
            if operation['status']=='DONE':return operation
            if context and context[1] is not None and context[1].is_set():raise StartFailure('request_canceled')
            state=self.state(p);active=self.active(state)
            if not active:raise StartFailure('request_canceled')
            current=state.get('op')
            if not isinstance(current,dict) or current.get('id')!=request_id:
                vm=self.delegate.describe(p)
                if state.get('op')is None and str(vm.get('id'))==p.instance_id and vm.get('status')=='RUNNING':return None
                raise StartFailure('provider_intent_changed')
            now=self.controller.clock();remaining=min(deadline,*[lease['deadline'] for lease in active])-now
            if remaining<=0:raise StartFailure('startup_deadline_elapsed')
            self.controller.sleep(min(1,remaining))
            operation=self.get_operation(p,request_id,operation['name'])

def guarded_provider(controller):
    return GuardedGCEProvider(controller,verified_prefix(controller.provider))
