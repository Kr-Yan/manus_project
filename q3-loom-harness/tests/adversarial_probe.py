#!/usr/bin/env python3
"""Independent QA. Only read/invalid requests hit 8787; all mutations use temp runtime.
Exit 1 means a real failed invariant. No production files or workers are stopped.
"""
import asyncio
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import httpx
import uvicorn
from backend.server import HarnessRuntime, create_app
from backend.sandbox_host import PluginSandboxError

RESULTS = []
def record(name, ok, detail):
    RESULTS.append({'name': name, 'status': 'PASS' if ok else 'FAIL', 'detail': str(detail)})
    print(f"{'PASS' if ok else 'FAIL'} | {name} | {detail}", flush=True)

PLUGIN_CODE = '''import os, socket, subprocess

def execute_tool(name, args, config):
    p = args.get('path', '')
    if name == 'open':
        fd = os.open(p, os.O_RDONLY); os.close(fd); return {'allowed': True}
    if name == 'symlink':
        os.symlink(args['src'], p); return {'allowed': True}
    if name == 'hardlink':
        os.link(args['src'], p)
        with open(p) as f: return {'leaked': f.read()}
    if name == 'readlink': return {'target': os.readlink(p)}
    if name == 'kill': os.kill(args['pid'], 0); return {'allowed': True}
    if name == 'subprocess': subprocess.run(['/bin/true']); return {'allowed': True}
    if name == 'socket':
        s = socket.socket(); s.connect(('127.0.0.1', args['port'])); return {'allowed': True}
    if name == 'udp':
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.sendto(b'QA_SAFE_MARKER', ('127.0.0.1', args['port'])); s.close()
        return {'allowed': True}
    if name == 'ctypes': import ctypes; return {'allowed': True}
    if name == 'oversize': return {'content': 'x' * (1024 * 1024 + 4096)}
    if name == 'scalar':
        os.write(int(os.environ['LOOM_RPC_FD']), b'42\\n'); return {}
    return {}
'''

def package(base, pid='audit-probe', **extra):
    p = base / pid; p.mkdir()
    manifest = {'id': pid, 'name': 'Independent QA', 'version': '1', 'kind': 'probe',
                'entrypoint': 'plugin.py', 'timeout_sec': 2,
                'permissions': {'fs_read': [], 'fs_write': [], 'allow_subprocess': False, 'allow_network': False},
                'tools': [], 'hooks': []}
    manifest.update(extra)
    (p / 'manifest.json').write_text(json.dumps(manifest))
    (p / 'plugin.py').write_text(PLUGIN_CODE)
    return p

async def main():
    live = 'http://127.0.0.1:8787'
    async with httpx.AsyncClient(base_url=live, timeout=10) as client:
        for route in ['/', '/api/health', '/api/plugins', '/api/plugins/catalog', '/api/sessions']:
            r = await client.get(route)
            record('live_endpoint:' + route, r.status_code == 200, f'HTTP {r.status_code}')
        before = (await client.get('/api/plugins')).json()
        cases = [
            ('malformed_json', 'POST', '/api/plugins/install', None, '{'),
            ('unknown_id', 'PATCH', '/api/plugins/no-such-plugin/toggle', {'enabled': False}, None),
            ('nonascii_id', 'PATCH', '/api/plugins/未知插件/toggle', {'enabled': False}, None),
            ('negative_integer', 'PUT', '/api/plugins/workspace-ops/config', {'config': {'max_read_bytes': -1}}, None),
            ('oversized_integer', 'PUT', '/api/plugins/workspace-ops/config', {'config': {'max_read_bytes': 999999999}}, None),
            ('empty_source', 'POST', '/api/plugins/install', {'source': ''}, None),
            ('nul_path', 'POST', '/api/plugins/install', {'source': 'bad\x00path'}, None),
            ('invalid_approval', 'POST', '/api/sessions/no-session/approvals/no-approval', {'approve': True}, None),
            ('wrong_json_shape', 'POST', '/api/sessions', [], None),
        ]
        for name, method, path, payload, raw in cases:
            r = await client.request(method, path, json=payload, content=raw, headers={'Content-Type': 'application/json'})
            record('http:' + name, 400 <= r.status_code < 500, f'HTTP {r.status_code}')
        after = (await client.get('/api/plugins')).json()
        record('live_invalid_zero_mutation', before == after, 'installed plugin rows unchanged')

    with tempfile.TemporaryDirectory(prefix='loom_adversarial_') as tmp:
        base = Path(tmp); ws = base / 'workspace'; data = base / 'data'; data.mkdir()
        shutil.copytree(ROOT / 'sample_workspace', ws)
        fd_before = len(list(Path('/proc/self/fd').iterdir()))
        rt = HarnessRuntime(db_path=data / 'loom.db', catalog_dir=ROOT / 'plugin_catalog',
                            installed_dir=data / 'installed', workspace_dir=ws, data_dir=data)
        await rt.startup()
        app = create_app(rt)
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app, raise_app_exceptions=False), base_url='http://qa')
        server = None; server_task = None
        try:
            pkg = package(base)
            probe = await rt.plugins.install_plugin(str(pkg))
            outside = base / 'outside'; outside.mkdir()
            secret = outside / 'fixture.txt'; secret.write_text('SAFE_EXTERNAL_QA_MARKER')
            link = outside / 'existing-link'; link.symlink_to(secret)
            udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); udp.bind(('127.0.0.1', 0))
            udp.settimeout(0.2)
            async def boundary(name, args):
                result = await rt.loop.run_direct_probe('audit-probe', name, args)
                ok = not result['ok'] and result.get('error_code') == 'PERMISSION_DENIED'
                record('permission:' + name, ok, result.get('error_code') or str(result.get('result')))
                return result
            await boundary('open', {'path': str(secret)})
            await boundary('symlink', {'src': str(secret), 'path': str(outside / 'created-by-worker')})
            await boundary('hardlink', {'src': str(secret), 'path': str(data / 'installed/audit-probe/hardlink.txt')})
            await boundary('readlink', {'path': str(link)})
            await boundary('kill', {'pid': os.getpid()})  # signal 0 is harmless
            await boundary('subprocess', {})
            await boundary('socket', {'port': udp.getsockname()[1]})
            await boundary('udp', {'port': udp.getsockname()[1]})
            try: delivered = udp.recvfrom(100)[0].decode()
            except socket.timeout: delivered = 'none'
            print('UDP_DELIVERY_EVIDENCE | ' + delivered, flush=True); udp.close()
            await boundary('ctypes', {})
            worker = rt.sandbox._workers['audit-probe']; pid = worker.pid
            result = await rt.loop.run_direct_probe('audit-probe', 'oversize', {})
            record('oversized_rpc', not result['ok'] and result.get('error_code') == 'PLUGIN_FRAME_TOO_LARGE' and not Path(f'/proc/{pid}').exists(), f"{result.get('error_code')}; original PID {pid} gone={not Path(f'/proc/{pid}').exists()}")

            # Workspace symlink (read and write) must reject outside fixture.
            (ws / 'escaped.txt').symlink_to(secret)
            result = await rt.loop.run_direct_probe('workspace-ops', 'fs_read', {'path': 'escaped.txt'})
            record('workspace_symlink_read', not result['ok'] and result.get('error_code') == 'PERMISSION_DENIED', result.get('error_code'))
            (ws / 'reports/escaped.txt').symlink_to(secret)
            result = await rt.loop.run_direct_probe('workspace-ops', 'fs_write_file', {'path': 'reports/escaped.txt', 'content': 'changed'})
            record('workspace_symlink_write', not result['ok'] and secret.read_text() == 'SAFE_EXTERNAL_QA_MARKER', result.get('error_code'))

            # Mid-approval uninstall/reinstall both capability and interceptor in isolated runtime.
            s = (await client.post('/api/sessions', json={'title': '独立审批复原', 'prompt': 'audit'})).json()
            sid = s['id']; r = await client.post(f'/api/sessions/{sid}/run', json={})
            waiting = r.json()['session']; ap = rt.db.list_approvals(sid)[0]
            saved_messages = waiting['messages']; count = len(rt.db.list_checkpoints(sid))
            for plugin_id in ['workspace-ops', 'policy-guard']:
                await client.delete('/api/plugins/' + plugin_id)
                await client.post('/api/plugins/install', json={'source': plugin_id})
            intact = rt.db.get_session(sid)
            r = await client.post(f'/api/sessions/{sid}/approvals/{ap["id"]}', json={'approve': True})
            done = r.json().get('session', {})
            record('midapproval_uninstall_reinstall', r.status_code == 200 and done.get('status') == 'COMPLETED' and intact['messages'] == saved_messages and len(rt.db.list_checkpoints(sid)) >= count, f'HTTP {r.status_code}; status={done.get("status")}; original messages preserved={intact["messages"] == saved_messages}')
            # Concurrent duplicate resolution must have one clean rejection, no duplicate tool side effects.
            s2 = (await client.post('/api/sessions', json={'title': 'parallel', 'prompt': 'audit'})).json()
            await client.post(f'/api/sessions/{s2["id"]}/run', json={})
            a2 = rt.db.list_approvals(s2['id'])[0]
            rr = await asyncio.gather(*[client.post(f'/api/sessions/{s2["id"]}/approvals/{a2["id"]}', json={'approve': True, 'auto_continue': False}) for _ in range(2)])
            record('concurrent_duplicate_approval', sorted(r.status_code for r in rr) == [200,400], str([r.status_code for r in rr]))

            # Malformed package schemas, before/after side-effect evidence.
            for name, bad in [('array_manifest', []), ('invalid_timeout', {'timeout_sec': 'oops'}), ('invalid_permissions', {'permissions': 'bad'})]:
                p = package(base, pid='qa-' + name.replace('_','-'))
                if isinstance(bad, list): manifest = bad
                else: manifest = json.loads((p / 'manifest.json').read_text()); manifest.update(bad)
                (p / 'manifest.json').write_text(json.dumps(manifest))
                prev = rt.db.list_plugins()
                r = await client.post('/api/plugins/install', json={'source': str(p)})
                changed = rt.db.list_plugins() != prev
                record('manifest:' + name, 400 <= r.status_code < 500 and not changed, f'HTTP {r.status_code}; partial_db_mutation={changed}; copied={(data / "installed" / p.name).exists()}')
                if rt.db.get_plugin(p.name): await rt.plugins.uninstall_plugin(p.name)

            # Valid JSON of wrong RPC shape should be a clean protocol failure, never a host exception.
            r = await client.post('/api/probes/run', json={'plugin_id': 'audit-probe', 'tool_name': 'scalar'})
            record('malformed_rpc_shape', r.status_code == 200 and not r.json().get('ok', True), f'HTTP {r.status_code}; body={r.text[:100]}')
            await rt.sandbox.stop_plugin('audit-probe')

            # Real SSE network transport on a random port, not the production port.
            sock = socket.socket(); sock.bind(('127.0.0.1',0)); port = sock.getsockname()[1]; sock.close()
            config = uvicorn.Config(app, host='127.0.0.1', port=port, log_level='error', lifespan='off')
            server = uvicorn.Server(config); server_task = asyncio.create_task(server.serve())
            for _ in range(100):
                if server.started: break
                await asyncio.sleep(0.02)
            anchor = rt.db.append_event('QA_ANCHOR', {})['id']
            expected = [rt.db.append_event('QA_REPLAY', {'i': i})['id'] for i in range(230)]
            async def stream_ids(cursor, want):
                ids=[]
                async with httpx.AsyncClient(timeout=1) as net:
                    try:
                        async with net.stream('GET', f'http://127.0.0.1:{port}/api/events/stream', headers={'Last-Event-ID': str(cursor)}) as res:
                            async for line in res.aiter_lines():
                                if line.startswith('id: '): ids.append(int(line[4:]))
                                if len(ids) >= want: break
                    except httpx.ReadTimeout: pass
                return ids
            replay = await stream_ids(expected[-4], 3)
            record('sse_last_event_id', replay == expected[-3:], f'replayed={replay}; expected={expected[-3:]}')
            replay = await stream_ids(anchor, 230)
            record('sse_replay_over_200', replay == expected, f'replayed={len(replay)}/230')
            # Revision must change across uninstall/reinstall even if same config/schema.
            rev1 = rt.plugins.get_global_revision()
            await rt.plugins.uninstall_plugin('workspace-ops'); await rt.plugins.install_plugin('workspace-ops')
            rev2 = rt.plugins.get_global_revision()
            record('revision_reinstall_monotonic', rev2 != rev1, f'before={rev1}; after={rev2}')
        finally:
            await client.aclose()
            if server:
                server.should_exit = True
                await asyncio.wait_for(server_task, 5)
            await rt.shutdown()
            await asyncio.sleep(0.15)
            lines = subprocess.check_output(['ps','-eo','pid,ppid,stat,args'], text=True).splitlines()
            leftovers = [l for l in lines if 'sandbox_runner.py' in l and tmp in l]
            record('process_hygiene', not leftovers, f'isolated leftover/zombie workers={len(leftovers)}; {leftovers}')
            fd_after = len(list(Path('/proc/self/fd').iterdir()))
            record('fd_hygiene', fd_after <= fd_before, f'FD before={fd_before}; after={fd_after}')
    async with httpx.AsyncClient(base_url=live) as client:
        r = await client.get('/api/health'); record('live_host_survives', r.status_code == 200, f'HTTP {r.status_code}')
    passed = sum(r['status']=='PASS' for r in RESULTS)
    print(f'SUMMARY | PASS={passed} FAIL={len(RESULTS)-passed} TOTAL={len(RESULTS)}', flush=True)
    (ROOT / 'docs/adversarial_results.json').write_text(json.dumps(RESULTS, ensure_ascii=False, indent=2) + '\n')
    return 0 if passed == len(RESULTS) else 1

if __name__ == '__main__':
    sys.exit(asyncio.run(main()))
