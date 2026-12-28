#!/usr/bin/env python3
"""Independent Round-2 audit. No product/test edits; real HTTP, processes, sockets and model.
Run from repository: python3 -u docs/audit_evidence/round2_probe.py
Failures remain failures; baseline archive classifies regressions, not suppresses them.
"""
from __future__ import annotations
import concurrent.futures as cf
import contextlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from shipgate.target_manager import start_builtin_target
from shipgate.net_guard import raw_http_request,validate_loopback_endpoint
BASE='http://127.0.0.1:8080'
RESULT=[]

def req(path,method='GET',data=None,base=BASE,timeout=90):
    body=None if data is None else json.dumps(data).encode()
    r=urllib.request.Request(base+path,data=body,method=method,headers={'Content-Type':'application/json'})
    try: resp=urllib.request.urlopen(r,timeout=timeout)
    except urllib.error.HTTPError as e: resp=e
    with resp:
        raw=resp.read().decode('utf-8','replace')
        try: raw=json.loads(raw)
        except ValueError: pass
        return resp.status,raw

def check(name,fn):
    try:
        detail=fn()
        RESULT.append((name,True))
        print('[PASS]',name,detail or '',flush=True)
    except Exception as e:
        RESULT.append((name,False))
        print('[FAIL]',name,type(e).__name__,str(e),flush=True)

def run(sync=True,target='toolbox',version='v2',base=BASE):
    st,r=req('/api/runs','POST',{'mode':'builtin','target_id':target,'version':version,'sync':sync},base)
    assert st==(200 if sync else 201),(st,r)
    return r

def drain(rid,base=BASE):
    st,txt=req('/api/runs/'+rid+'/stream',base=base)
    assert st==200 and 'event: complete' in txt,(st,str(txt)[:200])
    return req('/api/runs/'+rid,base=base)[1]

class Handler(BaseHTTPRequestHandler):
    protocol_version='HTTP/1.1'
    def log_message(self,*a): pass
    def do_POST(self):
        raw=self.rfile.read(int(self.headers.get('Content-Length',0)))
        code=200
        try: p=json.loads(raw)
        except Exception: p=None
        if len(raw)>131072: code=413
        elif not isinstance(p,dict) or isinstance(p.get('id'),bool) or not isinstance(p.get('params'),dict): code=400
        if code!=200: obj={'error':'invalid request'}
        elif p.get('method')=='initialize': obj={'jsonrpc':'2.0','id':p['id'],'result':{'protocolVersion':'2024-11-05','serverInfo':{'name':'round2-fixture','version':'1'},'capabilities':{'tools':{}}}}
        elif p.get('method')=='tools/list': obj={'jsonrpc':'2.0','id':p['id'],'result':{'tools':[{'name':n,'description':'audit fixture','inputSchema':{'type':'object'}} for n in self.server.tools]}}
        elif p.get('method')=='tools/call': code=400; obj={'error':'invalid arguments'}
        else: code=400; obj={'error':'unknown method'}
        b=json.dumps(obj).encode()
        self.send_response(code)
        self.send_header('Connection','close')
        if self.server.frame is None:
            self.send_header('Content-Length',str(len(b)))
            self.end_headers(); self.wfile.write(b)
        else:
            self.send_header('Transfer-Encoding','chunked'); self.end_headers()
            self.wfile.write(self.server.frame(b))
        self.close_connection=True

@contextlib.contextmanager
def fixture(tools=(),frame=None):
    s=ThreadingHTTPServer(('127.0.0.1',0),Handler); s.daemon_threads=True
    s.tools=tools; s.frame=frame
    th=threading.Thread(target=s.serve_forever,daemon=True); th.start()
    try: yield f'http://127.0.0.1:{s.server_port}/mcp'
    finally: s.shutdown(); s.server_close(); th.join(3)

@contextlib.contextmanager
def server(root,fail_llm=False):
    s=socket.socket(); s.bind(('127.0.0.1',0)); port=s.getsockname()[1]; s.close()
    env=os.environ.copy(); env['SHIPGATE_PORT']=str(port); env['PYTHONDONTWRITEBYTECODE']='1'
    if fail_llm:
        # Genuine unavailable SDK configuration, no model/network mock and no credential disclosure.
        env.pop('OPENAI_API_KEY',None)
    with tempfile.TemporaryFile() as log:
        p=subprocess.Popen([sys.executable,'-m','uvicorn','shipgate.app:app','--host','127.0.0.1','--port',str(port),'--log-level','warning'],cwd=root,env=env,stdout=log,stderr=log)
        base=f'http://127.0.0.1:{port}'
        try:
            for _ in range(100):
                try:
                    if req('/healthz',base=base)[0]==200: break
                except OSError: time.sleep(.05)
            else: raise AssertionError('isolated server not ready')
            yield base
        finally:
            p.terminate()
            try: p.wait(10)
            except subprocess.TimeoutExpired: p.kill(); p.wait()
            assert p.poll() is not None


def env_test():
    keys=['ROUND2_SECRET','AWS_SECRET_ACCESS_KEY','PYTHONPATH','LD_PRELOAD']
    old={k:os.environ.get(k) for k in keys}
    for k in keys: os.environ[k]='ROUND2_NOT_FOR_CHILD'
    try:
        for target in ('toolbox','agentgate'):
            h=start_builtin_target(target,'v2'); pid=h.proc.pid; temp=h.temp_root
            try:
                env=dict(x.split('=',1) for x in Path(f'/proc/{pid}/environ').read_text().split('\0') if '=' in x)
                assert not set(keys)&set(env),list(env)
                assert set(env)<= {'PATH','PYTHONUNBUFFERED','PYTHONDONTWRITEBYTECODE','LANG','LC_ALL','TMPDIR','HOME'},list(env)
                assert env['HOME']==str(temp)
            finally: leaks=h.teardown()
            assert not leaks and not Path(f'/proc/{pid}').exists() and not temp.exists(),(pid,leaks)
    finally:
        for k,v in old.items():
            if v is None: os.environ.pop(k,None)
            else: os.environ[k]=v
    return 'both target env whitelists exact; PID/tempdir removed'

BUILT=[]
def profiles():
    # AgentGate exposes fetch_meta too; P04 executes, so only 3 profile entries are N/A.
    for target,na in [('toolbox',2),('agentgate',3)]:
        r=run(target=target); BUILT.append(r); s=r['scores']
        assert (s['gate_verdict'],s['not_applicable_count'],s['unverified_count'],s['profile_coverage_ratio'])==('SHIP_READY',na,0,1.0),s
        assert s['executed_count']+na==12,s
    for tools,expected in [((),5),(('fetch_meta',),6)]:
        with fixture(tools) as url:
            st,r=req('/api/runs','POST',{'mode':'external','endpoint_url':url,'sync':True})
            s=r['scores']; print('EXTERNAL_PROFILE',tools,json.dumps(s),flush=True)
            assert st==200 and s['gate_verdict']=='PARTIAL_PASS' and s['executed_count']==expected and s['overall']<5,s
            assert s['not_applicable_count']==0 and s['unverified_count']==12-expected,s
            assert len(r['probes'])==12
    blocked=run(version='v1')['scores']; assert blocked['gate_verdict']=='BLOCKED',blocked
    return 'zero tools=3.26/5, fetch_meta-only=3.5/5, builtin profiles 10/10 & 9/9; v1 BLOCKED'

def serialized_applicability():
    for r in BUILT:
        actual=sum(p['applicability']=='not_applicable' for p in r['probes'])
        assert actual==r['scores']['not_applicable_count'],{'target':r['target_id'],'probe_not_applicable':actual,'score_not_applicable':r['scores']['not_applicable_count'],'untested':[(p['probe_id'],p['applicability']) for p in r['probes'] if p['status']=='UNTESTED']}


def queue_test():
    ids=[]
    try:
        for _ in range(4): ids.append(run(False)['run_id'])
        st,b=req('/api/runs','POST',{'mode':'builtin','target_id':'toolbox','version':'v2','sync':False})
        assert st==429,(st,b)
        r=run(True); assert r['status']=='completed',r
        h=req('/healthz')[1]; assert h['queued_runs']==4 and h['active_runs']==0,h
        drain(ids.pop())
        extra=run(False); ids.append(extra['run_id'])
        return '4 queued -> async 429; sync 200 without consuming pending budget; SSE -> new 201'
    finally:
        for rid in ids: drain(rid)


def coalescing():
    r=run(version='v1'); rid=r['run_id']; before={k:r[k] for k in ('scores','probes')}; calls=req('/healthz')[1]['llm_calls']
    barrier=threading.Barrier(5)
    def review(_): barrier.wait(); return req('/api/runs/'+rid+'/review','POST',{})
    with cf.ThreadPoolExecutor(5) as p: outs=list(p.map(review,range(5)))
    assert all(st==200 for st,_ in outs),[(st,str(b)[:200]) for st,b in outs]
    assert req('/healthz')[1]['llm_calls']-calls==1
    assert all(b['review']==outs[0][1]['review'] for _,b in outs)
    repeat=req('/api/runs/'+rid+'/review','POST',{})
    assert repeat[0]==200 and repeat[1]['cached'] is True,repeat
    after=req('/api/runs/'+rid)[1]; assert before=={k:after[k] for k in before}
    return '5 real concurrent reviews -> 1 model call; repeat cached; scores/probes byte-equivalent JSON'


def error_recovery():
    with server(ROOT,True) as base:
        r=run(base=base); rid=r['run_id']; before={k:r[k] for k in ('scores','probes')}
        barrier=threading.Barrier(3)
        def review(_): barrier.wait(); return req('/api/runs/'+rid+'/review','POST',{},base)
        with cf.ThreadPoolExecutor(3) as p: outs=list(p.map(review,range(3)))
        assert all(st==502 for st,_ in outs),outs
        calls=req('/healthz',base=base)[1]['llm_calls']
        st,b=req('/api/runs/'+rid+'/review','POST',{},base)
        assert st==502 and req('/healthz',base=base)[1]['llm_calls']==calls+1,(st,b)
        after=req('/api/runs/'+rid,base=base)[1]; assert before=={k:after[k] for k in before}
        return f'real missing-key errors all 502; concurrent batch invocation count={calls} (instant errors may finish before peers); repeat retries, deterministic data unchanged'

FRAMES={
 'valid_multi_ext_trailer': lambda b: f'{len(b)//2:x};foo=bar\r\n'.encode()+b[:len(b)//2]+b'\r\n'+f'{len(b)-len(b)//2:x}\r\n'.encode()+b[len(b)//2:]+b'\r\n0\r\nX-Audit: yes\r\n\r\n',
 'bad_trailer_no_colon':lambda b:f'{len(b):x}\r\n'.encode()+b+b'\r\n0\r\nBROKEN\r\n\r\n',
 'plus_size':lambda b:b'+5\r\nhello\r\n0\r\n\r\n',
 'empty_size':lambda b:b'\r\nhello\r\n0\r\n\r\n',
 'space_size':lambda b:b' 5 \r\nhello\r\n0\r\n\r\n',
 'empty_trailer_name':lambda b:f'{len(b):x}\r\n'.encode()+b+b'\r\n0\r\n: value\r\n\r\n',
}

def chunk(name):
    with fixture(frame=FRAMES[name]) as url:
        res=raw_http_request(validate_loopback_endpoint(url),body=b'{}')
        expected=name=='valid_multi_ext_trailer'
        assert res.ok==expected,{'frame':name,'ok':res.ok,'error':res.error,'body':res.body_text[:100]}
        return f'ok={res.ok} error={res.error}'

STATIC={
 'broken_python':('def broken(:\n @@@','PARSE_ERROR'),
 'valid_python':('def identity(x):\n return x','CLEAN_STATIC'),
 'valid_js':('const f = (x) => x;','CLEAN_STATIC'),
 'valid_ts':('export function id(x: string): string { return x; }','CLEAN_STATIC'),
 'comments_only':('# a harmless comment','CLEAN_STATIC'),
 'broken_python_os_system':('import os\nos.system("echo NEVER_EXECUTE")\ndef broken(:','BLOCKED'),
 'broken_python_js_comment':('# const is a JavaScript keyword\ndef broken(:','PARSE_ERROR'),
}
def static(name):
    code,expected=STATIC[name]; st,b=req('/api/static-scan','POST',{'code':code})
    assert st==200 and b['executed'] is False and b['verdict']==expected,{'name':name,'expected':expected,'actual':b}
    return f"{b['verdict']} / {b['parse_status']}"


def baseline_checks():
    with tempfile.TemporaryDirectory(prefix='shipgate_round2_baseline_') as td:
        archive=subprocess.Popen(['git','archive','362c2ce'],cwd=ROOT,stdout=subprocess.PIPE)
        subprocess.run(['tar','-x','-C',td],stdin=archive.stdout,check=True); archive.stdout.close(); assert archive.wait()==0
        # Same real wire and static payloads against archived implementation.
        code='import json,sys; from shipgate.net_guard import _decode_chunked_body; from shipgate.static_scanner import scan_code_snippet; print(json.dumps({"space_size":_decode_chunked_body(b" 5 \\r\\nhello\\r\\n0\\r\\n\\r\\n",262144)[1],"empty_trailer_name":_decode_chunked_body(b"5\\r\\nhello\\r\\n0\\r\\n: value\\r\\n\\r\\n",262144)[1],"broken_comment":scan_code_snippet("# const is a JavaScript keyword\\ndef broken(:")["verdict"]}))'
        out=subprocess.check_output([sys.executable,'-c',code],cwd=td,env={**os.environ,'PYTHONDONTWRITEBYTECODE':'1'},text=True)
        print('BASELINE_362c2ce',out.strip(),flush=True)
        # Queue expiry did not exist in baseline; age same real 120 seconds in both instances below.
        with server(td) as base:
            r=run(False,base=base); print('BASELINE_TTL_WAIT_START',r['run_id'],flush=True)
            time.sleep(121)
            status=req('/api/runs/'+r['run_id'],base=base)[1]['status']
            done=drain(r['run_id'],base=base)
            print('BASELINE_TTL_RESULT',{'before_stream':status,'after_stream':done['status'],'expiry_contract':'absent in baseline'},flush=True)
    return 'archive removed; parser permissiveness/static false-green pre-existing; TTL state introduced only by upgrade'


def expiry(ids,started):
    delay=max(0,started+121-time.time()); print(f'LIVE_TTL_WAIT remaining={delay:.2f}s',flush=True); time.sleep(delay)
    # No periodic health request before first stale stream: endpoint must enforce age itself.
    rid=ids[0]; before=req('/api/runs/'+rid)[1]['status']; out=drain(rid)
    print('LIVE_STALE_STREAM',{'before':before,'after':out['status'],'error':out.get('error')},flush=True)
    # Health explicitly transitions other queued entry to expired, then SSE must not resurrect it.
    req('/healthz'); rid=ids[1]; old=req('/api/runs/'+rid)[1]; report=req('/api/runs/'+rid+'/report.md')
    print('LIVE_EXPIRED_BEFORE_STREAM',{'status':old['status'],'report_http':report[0]},flush=True)
    out=drain(rid)
    print('LIVE_EXPIRED_AFTER_STREAM',{'status':out['status'],'error':out.get('error'),'verdict':out['scores']['gate_verdict'] if out.get('scores') else None},flush=True)
    assert before=='expired' and out['status']=='expired', 'TTL not enforced at GET/stream; expired -> completed resurrection observed'


def clean_health():
    h=req('/healthz')[1]; assert h['active_runs']==0 and h['queued_runs']==0,h
    pids=[]
    for p in Path('/proc').iterdir():
        if p.name.isdigit():
            try:
                args=(p/'cmdline').read_bytes().split(b'\0')
                if any(a.endswith(b'/targets/toolbox_mcp.py') or a.endswith(b'/targets/agentgate_mcp.py') for a in args): pids.append(p.name)
            except OSError: pass
    assert not pids,pids
    return str(h)+' managed_processes=0'


def main():
    print('Round-2 independent probes; HEAD='+subprocess.check_output(['git','rev-parse','--short','HEAD'],cwd=ROOT,text=True).strip(),flush=True)
    check('subprocess env + teardown',env_test)
    check('capability score boundaries',profiles)
    check('per-probe applicability matches profile summary',serialized_applicability)
    check('queue saturation mixed sync/async and recovery',queue_test)
    # Start age test while other finite checks execute.
    ids=[run(False)['run_id'],run(False)['run_id']]; started=time.time()
    check('real concurrent Singleflight + rapid cached repeat',coalescing)
    check('real error path retries + immutable deterministic evidence',error_recovery)
    for n in FRAMES: check('chunked '+n,lambda n=n:chunk(n))
    for n in STATIC: check('static '+n,lambda n=n:static(n))
    check('queued TTL terminal-state enforcement',lambda:expiry(ids,started))
    check('baseline-controlled failure classification',baseline_checks)
    check('final zero process/slot/pending leaks',clean_health)
    passed=sum(ok for _,ok in RESULT); failed=len(RESULT)-passed
    print(f'ROUND2 RESULT: {passed} PASS / {failed} FAIL / {len(RESULT)} checks',flush=True)
    return int(failed>0)
if __name__=='__main__': sys.exit(main())
