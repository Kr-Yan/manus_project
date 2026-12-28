import asyncio,json,os,sys,tempfile,subprocess,socket,time,signal,ctypes,re
from pathlib import Path
from mcp import ClientSession,StdioServerParameters,stdio_client
from mcp.client.streamable_http import streamable_http_client
import httpx,httpx2
ROOT=Path('/home/ubuntu/mcp-terminal-controller'); PY=str(ROOT/'.venv/bin/python')
ctypes.CDLL(None).prctl(36,1,0,0,0) # adopt orphaned probe descendants for deterministic cleanup
results=[]; tracked=[]
def log(name,**data):
    row={'probe':name,**data};results.append(row);print(json.dumps(row,ensure_ascii=False),flush=True)
def parse(r):
    x=getattr(r,'structured_content',None)
    if x:return x
    for b in r.content:
        if getattr(b,'text',None):
            try:return json.loads(b.text)
            except: return {'sdk_error':b.text,'is_error':getattr(r,'is_error',None)}
    return {'repr':str(r)}
async def call(c,n,**args):return parse(await c.call_tool(n,args))
def alive(p):
    try:return Path(f'/proc/{p}/stat').read_text().split(')')[1].strip().split()[0]
    except:return None
async def drain(c,sid):
    out='';cursor=0
    for _ in range(20):
        r=await call(c,'terminal_read',session_id=sid,cursor=cursor,wait_ms=300);out+=r.get('output','');cursor=r.get('next_cursor',cursor)
        if r.get('status')!='running' and not r.get('unread_bytes'):break
    return out,r
async def stdio_probes(ws):
    params=StdioServerParameters(command=PY,args=['-m','mcp_terminal.cli','--workspace-root',str(ws),'--buffer-bytes','32768'])
    async with stdio_client(params) as (rs,wsstream):
      async with ClientSession(rs,wsstream) as c:
        await c.initialize();tools=await c.list_tools(); log('schema',tools=[{'name':t.name,'input_schema':getattr(t,'input_schema',None)} for t in tools.tools])
        s=await call(c,'terminal_create_session');sid=s['session_id'];tracked.append(s['pid'])
        a=await call(c,'terminal_run_command',session_id=sid,command='export AUDIT_VAR=42; mkdir -p state; cd state');b=await call(c,'terminal_run_command',session_id=sid,command='printf "STATE=%s CWD=%s\\n" "$AUDIT_VAR" "$PWD"')
        q=await call(c,'terminal_run_command',session_id=sid,command="python3 -c \"a=input('AUDIT_PROMPT:');print('ANSWER='+a)\"");await call(c,'terminal_write',session_id=sid,data='yes',append_newline=True);await asyncio.sleep(.15);ans=await call(c,'terminal_read',session_id=sid,wait_ms=500)
        log('p0_persistent_interaction',state=b,prompt=q,answer=ans)
        for name,args in [('negative_cursor',{'cursor':-1}),('zero_read',{'max_bytes':0}),('huge_wait',{'wait_ms':10001})]:log(name,result=await call(c,'terminal_read',session_id=sid,**args))
        for name,args in [('empty_write',{'data':''}),('nul_write',{'data':'\x00'}),('oversize_write',{'data':'X'*65537})]:log(name,result=await call(c,'terminal_write',session_id=sid,**args))
        await call(c,'terminal_write',session_id=sid,special_key='CTRL_U')
        for name,args in [('empty_create_command',{'command':''}),('nul_create_command',{'command':'echo\x00x'}),('env_invalid_type',{'env':{'PATH':123}}),('env_nul',{'env':{'A':'x\x00y'}})]:
            r=await call(c,'terminal_create_session',**args);log(name,result=r)
            if r.get('session_id'):await call(c,'terminal_terminate_session',session_id=r['session_id'],remove=True)
        es=await call(c,'terminal_create_session',command='printf "PATH=%s\\n" "$PATH"; /usr/bin/env',env={'PATH':'/tmp/audit_fake_path','LD_PRELOAD':'/nonexistent-audit.so','AUDIT_TOKEN':'explicit-secret'})
        eo,_=await drain(c,es['session_id']);log('env_override',output=eo)
        bad=await call(c,'terminal_run_command',session_id=sid,command='echo EXECUTED_DESPITE_REJECTION > unexpected_side_effect',wait_ms=-1)
        await asyncio.sleep(.2);log('invalid_run_side_effect',result=bad,file_exists=(ws/'state/unexpected_side_effect').exists())
        fut=await call(c,'terminal_read',session_id=sid,cursor=10**12);await call(c,'terminal_write',session_id=sid,data='echo AFTER_FUTURE_CURSOR',append_newline=True);await asyncio.sleep(.2)
        implicit=await call(c,'terminal_read',session_id=sid);explicit=await call(c,'terminal_read',session_id=sid,cursor=fut['total_bytes']);log('future_cursor_poison',future=fut,implicit=implicit,explicit=explicit)
        uni=await call(c,'terminal_create_session',command="printf '你'; sleep 3")
        await asyncio.sleep(.2);u1=await call(c,'terminal_read',session_id=uni['session_id'],cursor=0,max_bytes=1);u2=await call(c,'terminal_read',session_id=uni['session_id'],cursor=u1['next_cursor'],max_bytes=1);log('utf8_small_read_stall',first=u1,second=u2);await call(c,'terminal_terminate_session',session_id=uni['session_id'])
        osc=await call(c,'terminal_create_session',command="python3 -c \"import os,time;os.write(1,b'\\x1b]0;PRIVATE_TITLE');time.sleep(.4);os.write(1,b'\\x07VISIBLE\\n');time.sleep(.4)\"")
        o1=await call(c,'terminal_read',session_id=osc['session_id'],cursor=0,wait_ms=500);o2=await call(c,'terminal_read',session_id=osc['session_id'],cursor=o1['next_cursor'],wait_ms=1000);log('split_osc',first=o1,second=o2)
        binary=await call(c,'terminal_create_session',command="python3 -c \"import os;os.write(1,b'\\xff\\xfeA\\x00B\\n')\"");bo,br=await drain(c,binary['session_id']);log('binary_non_utf8',output=bo,status=br)
        pw=await call(c,'terminal_create_session',command="python3 -c \"import getpass; p=getpass.getpass('Password:');print('LENGTH='+str(len(p)))\"");pr=await call(c,'terminal_read',session_id=pw['session_id'],cursor=0,wait_ms=500);await call(c,'terminal_write',session_id=pw['session_id'],data='audit-password-marker',append_newline=True,sensitive=True);po,pfinal=await drain(c,pw['session_id']);log('password_no_echo',prompt=pr,output=po,secret_visible='audit-password-marker' in po)
        flood=await call(c,'terminal_create_session',command='yes AUDIT_FLOOD');await asyncio.sleep(.15);t=time.monotonic();fr=await call(c,'terminal_terminate_session',session_id=flood['session_id'],force=True);log('flood_immediate_terminate',elapsed=time.monotonic()-t,status=fr,proc_state=alive(flood['pid']))
        reads=await asyncio.gather(*(call(c,'terminal_read',session_id=sid,cursor=0,max_bytes=32) for _ in range(12)));log('concurrent_reads',count=len(reads),consistent=len({r.get('output') for r in reads})==1)
        # Interactive job control puts foreground command in a different process group.
        child=await call(c,'terminal_run_command',session_id=sid,command="python3 -c \"import os,signal,time;signal.signal(signal.SIGHUP,signal.SIG_IGN);print('JOB_PID='+str(os.getpid()),flush=True);time.sleep(60)\"",wait_ms=500,settle_ms=100)
        match=re.search(r'\nJOB_PID=(\d+)',child.get('output',''))
        pid=int(match.group(1)) if match else None
        if pid:tracked.append(pid)
        term=await call(c,'terminal_terminate_session',session_id=sid,force=True);await asyncio.sleep(.2);log('interactive_foreground_job_teardown',child_output=child,child_pid=pid,child_state=alive(pid) if pid else 'unknown',termination=term)
    # ordinary stdio disconnect without terminal_terminate
    async with stdio_client(params) as (rs,ww):
      async with ClientSession(rs,ww) as c:
        await c.initialize();s=await call(c,'terminal_create_session',command='sleep 60');pid=s['pid'];tracked.append(pid)
    await asyncio.sleep(.2);log('stdio_disconnect_cleanup',pid=pid,state=alive(pid))
async def http_probes(ws):
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    token='independent-audit-token';url=f'http://127.0.0.1:{port}'
    err=open('/tmp/mcp-audit-http-stderr.log','w')
    p=subprocess.Popen([PY,'-m','mcp_terminal.cli','--transport','streamable-http','--port',str(port),'--auth-token',token,'--workspace-root',str(ws)],stdout=subprocess.DEVNULL,stderr=err)
    try:
      async with httpx.AsyncClient() as hc:
        for _ in range(40):
            try:
                if (await hc.get(url+'/health')).status_code==200:break
            except:pass
            await asyncio.sleep(.1)
        base={'Authorization':'Bearer '+token,'Accept':'application/json, text/event-stream'}
        payload={'jsonrpc':'2.0','id':1,'method':'initialize','params':{'protocolVersion':'2025-03-26','capabilities':{},'clientInfo':{'name':'audit','version':'1'}}}
        for origin in ['http://localhost:80.evil.example','http://127.0.0.1:123@evil.example','http://localhost:bogus','http://localhost:80','https://evil.example']:
            r=await hc.post(url+'/mcp',headers={**base,'Origin':origin},json=payload);log('http_origin',origin=origin,status=r.status_code,body=r.text[:220])
        for host in ['evil.example','localhost.evil.example','localhost:80.evil.example','127.0.0.1:'+str(port)]:
            r=await hc.post(url+'/mcp',headers={**base,'Host':host},json=payload);log('http_host',host=host,status=r.status_code,body=r.text[:160])
        for auth in ['Bearer wrong','Bearer \xe9']:
            headers={k.encode():v.encode() for k,v in base.items()};headers[b'Authorization']=auth.encode('latin-1')
            r=await hc.post(url+'/mcp',headers=headers,json=payload);log('http_bad_auth',auth=repr(auth),status=r.status_code,body=r.text[:160])
      async with httpx2.AsyncClient(headers={'Authorization':'Bearer '+token}) as hc2:
        async with streamable_http_client(url+'/mcp',http_client=hc2) as (rs,ww):
          async with ClientSession(rs,ww) as c:
            await c.initialize();s=await call(c,'terminal_create_session',command='echo HTTP_AUDIT_OK; sleep 60');tracked.append(s['pid']);out=await call(c,'terminal_read',session_id=s['session_id'],cursor=0,wait_ms=500);log('http_real_sdk',output=out,pid=s['pid'])
      await asyncio.sleep(.2);log('http_disconnect_session_retention',pid=s['pid'],state=alive(s['pid']))
    finally:
      p.terminate()
      try:p.wait(timeout=5)
      except: p.kill();p.wait()
      err.close()
async def main():
    try:
      with tempfile.TemporaryDirectory(prefix='independent_mcp_audit_') as d:
        await stdio_probes(Path(d));await http_probes(Path(d))
    finally:
      for pid in tracked:
        try:os.kill(pid,signal.SIGKILL)
        except:pass
      for _ in range(20):
        try:
          while os.waitpid(-1,os.WNOHANG)[0]:pass
        except ChildProcessError:break
        await asyncio.sleep(.05)
      log('cleanup',tracked_states={str(p):alive(p) for p in tracked})
      Path('/tmp/mcp-independent-results.json').write_text(json.dumps(results,ensure_ascii=False,indent=2))
asyncio.run(main())
