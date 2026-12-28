import asyncio,json,sys,tempfile
from pathlib import Path
from mcp_terminal.manager import SessionManager
from mcp_terminal.security import SecurityConfig,SecurityPolicy
async def main():
 rows=[]
 with tempfile.TemporaryDirectory() as d:
  m=SessionManager(SecurityPolicy(SecurityConfig(workspace_root=Path(d))))
  try:
   for i in range(5):
    s=await m.create_session();sid=s['session_id']
    await m.read(sid)
    r=await m.run_command(sid,'printf R5_CURSOR_END; exit',wait_ms=1000,settle_ms=500)
    await asyncio.sleep(.1)
    q=await m.read(sid)
    rows.append({'run':r,'read':q,'duplicate':q['start_cursor']<r['next_cursor'],'status':m.get_status(sid)})
    await m.terminate_session(sid,remove=True)
  finally:await m.close_all()
 print(json.dumps(rows,ensure_ascii=False,indent=2))
asyncio.run(main())
