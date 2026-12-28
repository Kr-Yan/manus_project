import asyncio, ctypes, errno, json, os, re, signal, socket, subprocess, sys, tempfile
from pathlib import Path
from unittest.mock import patch
import httpx2, uvicorn
from mcp import ClientSession, StdioServerParameters, stdio_client
from mcp.client.streamable_http import streamable_http_client
from mcp_terminal.manager import SessionManager
from mcp_terminal.security import SecurityConfig, SecurityPolicy
from mcp_terminal.server import create_mcp_server, build_http_asgi_app
from mcp_terminal.process_tracker import SessionProcessTracker, read_proc_stat, HAS_PIDFD
from mcp_terminal.pty_session import PtySession, SessionConfig
OUT=Path(__file__).parent
R={}

def fds(): return len(os.listdir('/proc/self/fd'))
def reap():
    while True:
        try:
            pid,_=os.waitpid(-1,os.WNOHANG)
            if not pid: break
        except ChildProcessError: break

async def exercise(c,kind,limit):
    await c.initialize()
    ts=await c.list_tools()
    schemas={t.name:t.input_schema for t in ts.tools}
    R[kind]={'schemas':schemas,'cases':[]}
    async def call(tag,name,args):
        r=await c.call_tool(name,args)
        p=r.structured_content
        row={'case':tag,'args':args,'is_error':r.is_error,'payload':p,'content_equal':json.loads(r.content[0].text)==p}
        R[kind]['cases'].append(row)
        return p
    s=await call('create','terminal_create_session',{})
    sid=s['session_id']
    try:
        for tag,name,args in [
          ('string_int','terminal_read',{'session_id':sid,'wait_ms':'10'}),
          ('string_bool','terminal_terminate_session',{'session_id':sid,'force':'true'}),
          ('bool_cols','terminal_create_session',{'cols':True}),
          ('bool_timeout','terminal_create_session',{'idle_timeout_sec':True}),
          ('string_timeout','terminal_create_session',{'idle_timeout_sec':'10'}),
          ('float_integer','terminal_read',{'session_id':sid,'wait_ms':10.0}),
          ('extra_field','terminal_write',{'session_id':sid,'data':'echo BAD','unknown':1}),
          ('missing_payload','terminal_write',{'session_id':sid}),
          ('null_payload','terminal_write',{'session_id':sid,'data':None}),
          ('numeric_key','terminal_write',{'session_id':sid,'special_key':123}),
          ('multibyte_over_bytes','terminal_write',{'session_id':sid,'data':'你'*(limit//3+1)}),
          ('ascii_exact_limit','terminal_write',{'session_id':sid,'data':'x'*limit}),
          ('aggregate_over_bytes','terminal_write',{'session_id':sid,'data':'x'*limit,'append_newline':True,'special_key':'ENTER'}),
          ('normalized_key','terminal_write',{'session_id':sid,'special_key':'ctrl-c'}),
        ]: await call(tag,name,args)
    finally: await call('remove','terminal_terminate_session',{'session_id':sid,'force':True,'remove':True})
    # A long-poll starts on the active object but finishes after the archive snapshot.
    s=await call('cursor_create','terminal_create_session',{})
    sid=s['session_id']
    first=await call('cursor_first','terminal_read',{'session_id':sid})
    second=await call('cursor_finishing_read','terminal_run_command',{'session_id':sid,'command':'printf END; exit','wait_ms':1000,'settle_ms':500})
    await asyncio.sleep(.1)
    third=await call('cursor_retained_read','terminal_read',{'session_id':sid})
    R[kind]['cursor_duplicate']=second['raw_bytes_read']>0 and third['start_cursor']<second['next_cursor']
    await call('cursor_remove','terminal_terminate_session',{'session_id':sid,'force':True,'remove':True})

async def lifecycle(root):
    m=SessionManager(SecurityPolicy(SecurityConfig(workspace_root=root,closed_retention_sec=300)),watchdog_interval_sec=100)
    rows=[]
    try:
        await asyncio.sleep(0)
        base=fds()
        for i in range(12):
            s=await m.create_session(command='sleep .02; printf done')
            sid=s['session_id']; t=m.get_process_tracker(sid)
            initial=t._leader_pidfd
            for _ in range(100):
                if m.get_status(sid)['status']=='exited': break
                await asyncio.sleep(.01)
            rows.append({'kind':'natural','pidfd_initial':initial,'pidfd_final':t._leader_pidfd,'retained_type':type(m.get_session(sid)).__name__})
            await m.terminate_session(sid,remove=True)
        for i in range(12):
            s=await m.create_session(command='sleep 20');sid=s['session_id'];t=m.get_process_tracker(sid)
            initial=t._leader_pidfd
            res=await m.terminate_session(sid,force=True,remove=True)
            rows.append({'kind':'terminate','pidfd_initial':initial,'pidfd_final':t._leader_pidfd,'removed':res['removed']})
        for i in range(6):
            p=PtySession(SessionConfig('fail',root,'/definitely/missing',{}),asyncio.get_running_loop())
            try:p.start()
            except Exception as e:rows.append({'kind':'spawn_failure','exception':type(e).__name__,'pidfd_final':p.tracker._leader_pidfd})
        await asyncio.sleep(.1)
        R['fd_cycles']={'before':base,'after':fds(),'rows':rows}
        s=await m.create_session(command='trap "" HUP; sleep 20 >/dev/null 2>&1 & echo CHILD=$!; exit 0')
        sid=s['session_id'];t=m.get_process_tracker(sid)
        for _ in range(100):
            if m.get_status(sid)['status']=='exited':break
            await asyncio.sleep(.01)
        out=await m.read(sid,cursor=0)
        child=int(re.search(r'CHILD=(\d+)',out['output']).group(1))
        R['surviving_child']={'leader':s['pid'],'child':child,'child_stat_before':read_proc_stat(child),'active':sid in m._active_sessions,'retained':type(m._retained_outputs[sid]).__name__,'pending':sid in m._pending_cleanups,'pidfd_before_cleanup':t._leader_pidfd}
        res=await m.terminate_session(sid,force=True,remove=True)
        await asyncio.sleep(.05);reap()
        R['surviving_child'].update({'remove_result':res,'child_stat_after':read_proc_stat(child),'pidfd_after':t._leader_pidfd,'remaining_containers':[sid in m._active_sessions,sid in m._retained_outputs,sid in m._pending_cleanups]})
        # Exercise actual pidfd signal, independently of preceding killpg sweep.
        p=subprocess.Popen(['sleep','20'],start_new_session=True)
        t=SessionProcessTracker('direct_pidfd');t.attach(p)
        opened=[];sent=[]
        orig_open=os.pidfd_open;orig_send=signal.pidfd_send_signal
        def op(*a,**kw):opened.append(a);return orig_open(*a,**kw)
        def send(*a,**kw):sent.append(a);return orig_send(*a,**kw)
        try:
            with patch('os.pidfd_open',op),patch('signal.pidfd_send_signal',send):
                t._signal_pid_atomic(p.pid,t.leader_starttime,signal.SIGTERM)
            p.wait(timeout=3)
            t.mark_retired_if_clean()
            R['actual_pidfd']={'method':t.signal_method,'sent':sent,'exit':p.returncode,'pidfd_final':t._leader_pidfd}
        finally:
            if p.poll() is None:p.kill();p.wait()
            t.close_handles()
        # Runtime syscall unavailability: capabilities exist but pidfd_open returns ENOSYS.
        p=subprocess.Popen(['sleep','20'],start_new_session=True)
        t=SessionProcessTracker('unavailable')
        try:
            with patch('os.pidfd_open',side_effect=OSError(errno.ENOSYS,'unsupported')):
                t.attach(p);t._signal_pid_atomic(p.pid,t.leader_starttime,signal.SIGTERM)
            await asyncio.sleep(.05)
            R['pidfd_runtime_unavailable']={'advertised_method':t.signal_method,'alive_after_per_pid_signal':p.poll() is None}
        finally:p.kill();p.wait();t.close_handles()
    finally:await m.close_all();reap()

async def main():
    ctypes.CDLL(None).prctl(36,1,0,0,0)
    with tempfile.TemporaryDirectory(prefix='r5_independent_') as td:
        root=Path(td)
        params=StdioServerParameters(command=sys.executable,args=['-m','mcp_terminal.cli','--transport','stdio','--workspace-root',td])
        async with stdio_client(params) as (rs,ws):
            async with ClientSession(rs,ws) as c:await exercise(c,'stdio',65536)
        cfg=SecurityConfig(workspace_root=root,max_wait_ms=1500,max_read_bytes=128,max_write_bytes=16,max_idle_timeout_sec=10,max_lifetime_sec_cap=30)
        m=SessionManager(SecurityPolicy(cfg));server=create_mcp_server(m)
        with socket.socket() as s:s.bind(('127.0.0.1',0));port=s.getsockname()[1]
        uv=uvicorn.Server(uvicorn.Config(build_http_asgi_app(server,m,auth_token='independent_r5_token'),host='127.0.0.1',port=port,log_level='warning'))
        task=asyncio.create_task(uv.serve())
        try:
            for _ in range(100):
                if uv.started:break
                await asyncio.sleep(.02)
            async with httpx2.AsyncClient(headers={'Authorization':'Bearer independent_r5_token'}) as hc:
                async with streamable_http_client(f'http://127.0.0.1:{port}/mcp',http_client=hc) as (rs,ws):
                    async with ClientSession(rs,ws) as c:await exercise(c,'http',16)
        finally:uv.should_exit=True;await asyncio.wait_for(task,5);await m.close_all()
        await lifecycle(root)
        reap()
    R['remaining_direct_children']=Path(f'/proc/{os.getpid()}/task/{os.getpid()}/children').read_text().strip()
    (OUT/'round5_probe.json').write_text(json.dumps(R,ensure_ascii=False,indent=2)+'\n')
    for k in ['stdio','http']:
        for row in R[k]['cases']:
            print(k,row['case'],row['is_error'],row['payload'].get('error_code'),{f:row['payload'].get(f) for f in ['raw_bytes_read','start_cursor','next_cursor','bytes_written']})
        print(k,'CURSOR_DUPLICATE',R[k]['cursor_duplicate'])
    print('FD_COUNTS',R['fd_cycles']['before'],R['fd_cycles']['after'])
    print('PIDFD',R['actual_pidfd'],'RUNTIME_UNAVAILABLE',R['pidfd_runtime_unavailable'])
    print('CHILD',R['surviving_child'])
    print('REMAINING_CHILDREN',R['remaining_direct_children'])
asyncio.run(main())
