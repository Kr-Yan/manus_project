import asyncio, json, os, socket, subprocess, sys, tempfile
from pathlib import Path
import httpx, httpx2
from mcp import ClientSession, StdioServerParameters, stdio_client
from mcp.client.streamable_http import streamable_http_client

OUT=Path(__file__).parent
results={}
async def exercise(client, kind):
    await client.initialize()
    ts=await client.list_tools()
    schemas={t.name:t.input_schema for t in ts.tools}
    (OUT/f'round3_{kind}_schemas.json').write_text(json.dumps(schemas,ensure_ascii=False,indent=2)+'\n')
    rows=[]
    async def call(tag,name,args):
        r=await client.call_tool(name,args)
        p=r.structured_content
        text=json.loads(r.content[0].text)
        rows.append({'case':tag,'args':args,'is_error':r.is_error,'payload':p,'content_equal':text==p})
        return p
    s=await call('create','terminal_create_session',{})
    sid=s['session_id']
    try:
        for tag,name,args in [
            ('extra_read','terminal_read',{'session_id':sid,'unexpected':123}),
            ('negative_cursor','terminal_read',{'session_id':sid,'cursor':-1}),
            ('integer_key','terminal_write',{'session_id':sid,'special_key':123}),
            ('no_write_payload','terminal_write',{'session_id':sid}),
            ('bool_cols','terminal_resize',{'session_id':sid,'cols':True,'rows':30}),
            ('null_wait','terminal_read',{'session_id':sid,'wait_ms':None}),
            ('bool_wait','terminal_read',{'session_id':sid,'wait_ms':True}),
            ('string_wait','terminal_read',{'session_id':sid,'wait_ms':'0'}),
            ('unknown_tool','missing_terminal_tool',{}),
            ('domain_no_hint','terminal_create_session',{'command':'   '}),
            ('empty_shell','terminal_create_session',{'shell':''}),
            ('nul_cwd','terminal_create_session',{'cwd':'\u0000'}),
            ('missing_session','terminal_get_status',{'session_id':'absent'}),
            ('extra_run','terminal_run_command',{'session_id':sid,'command':'echo EXTRA_EXECUTED > extra_marker','unexpected':True}),
        ]: await call(tag,name,args)
    finally: await call('terminate','terminal_terminate_session',{'session_id':sid,'force':True,'remove':True})
    results[kind]=rows

async def main():
    with tempfile.TemporaryDirectory(prefix='round3_') as root:
        params=StdioServerParameters(command=sys.executable,args=['-m','mcp_terminal.cli','--transport','stdio','--workspace-root',root])
        async with stdio_client(params) as (rs,ws):
            async with ClientSession(rs,ws) as c: await exercise(c,'stdio')
        results['stdio_extra_marker_exists']=(Path(root)/'extra_marker').exists()
        with socket.socket() as sock:
            sock.bind(('127.0.0.1',0)); port=sock.getsockname()[1]
        token='round3_audit_token_123456'
        with (OUT/'round3_http_stderr.log').open('w') as err:
            proc=subprocess.Popen([sys.executable,'-m','mcp_terminal.cli','--transport','streamable-http','--port',str(port),'--auth-token',token,'--workspace-root',root],stdout=subprocess.DEVNULL,stderr=err)
            try:
                url=f'http://127.0.0.1:{port}'
                async with httpx.AsyncClient() as hc:
                    for _ in range(50):
                        try:
                            if (await hc.get(url+'/health')).status_code==200: break
                        except Exception: pass
                        await asyncio.sleep(.1)
                    unauth=await hc.post(url+'/mcp',json={})
                    results['http_auth_error']={'status':unauth.status_code,'payload':unauth.json()}
                async with httpx2.AsyncClient(headers={'Authorization':'Bearer '+token}) as hc2:
                    async with streamable_http_client(url+'/mcp',http_client=hc2) as (rs,ws):
                        async with ClientSession(rs,ws) as c: await exercise(c,'http')
            finally:
                proc.terminate()
                try: proc.wait(timeout=5)
                except subprocess.TimeoutExpired: proc.kill(); proc.wait()
        from mcp_terminal.manager import SessionManager
        from mcp_terminal.security import SecurityConfig,SecurityPolicy
        from mcp_terminal.server import create_mcp_server
        manager=SessionManager(SecurityPolicy(SecurityConfig(workspace_root=Path(root),max_wait_ms=50,max_read_bytes=64,max_idle_timeout_sec=10,default_idle_timeout_sec=5)))
        server=create_mcp_server(manager)
        try:
            s=await server.call_tool('terminal_create_session',{})
            sid=s.structured_content['session_id']
            r=await server.call_tool('terminal_read',{'session_id':sid,'wait_ms':100})
            results['custom_config']={'schema_wait_max':10000,'actual_max_wait_ms':50,'read_wait_100':r.structured_content}
        finally: await manager.close_all()
    (OUT/'round3_probes.json').write_text(json.dumps(results,ensure_ascii=False,indent=2)+'\n')
    for kind in ('stdio','http'):
        for row in results[kind]:
            p=row['payload']; print(kind,row['case'],'is_error=',row['is_error'],'code=',p.get('error_code'),'hint=',p.get('hint'),'equal=',row['content_equal'])
    print(json.dumps({k:v for k,v in results.items() if k not in ('stdio','http')},ensure_ascii=False))

asyncio.run(main())
