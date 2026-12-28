#!/usr/bin/env python3
"""Independent Gate-3 probes. No mocks, no :99, no use of preview port 8765.
Exit 1 on ANY violated safe-behavior assertion; always clean owned processes.
"""
from __future__ import annotations
import http.client
import io
import json
import os
from pathlib import Path
import re
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import time
import wave

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from voxtype.audio import AudioError, compute_wav_metrics
from voxtype.os_adapter import classify_window
from voxtype.proc_guard import ProcessRegistry, read_proc_starttime

RESULTS = []


def check(name, fn):
    try:
        detail = fn()
        RESULTS.append((name, True, str(detail or 'ok')))
        print(f'[PASS] {name}: {detail or "ok"}', flush=True)
    except Exception as exc:
        RESULTS.append((name, False, f'{type(exc).__name__}: {exc}'))
        print(f'[FAIL] {name}: {type(exc).__name__}: {exc}', flush=True)


def require(condition, detail):
    assert condition, detail


def free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


def wav(channels=1, width=2, frames=8000):
    b = io.BytesIO()
    with wave.open(b, 'wb') as w:
        w.setnchannels(channels)
        w.setsampwidth(width)
        w.setframerate(16000)
        w.writeframes((struct.pack('<h', 4000) if width == 2 else b'\x90') * frames * channels)
    return b.getvalue()


def rejected_audio(data):
    try:
        result = compute_wav_metrics(data)
    except AudioError as exc:
        return exc.code
    raise AssertionError(f'invalid WAV accepted: metrics={result}, bytes={len(data)}')


def exited_parent_descendant():
    """Reproduce leader exits BEFORE cleanup; do not leave the exposed orphan."""
    registry = ProcessRegistry()
    child = None
    child_start = None
    parent = registry.spawn(
        [sys.executable, '-c', 'import subprocess; p=subprocess.Popen(["sleep","60"]); print(p.pid,flush=True)'],
        role='audit_exited_leader', stdout=subprocess.PIPE)
    try:
        child = int(parent.popen.stdout.readline())
        child_start = read_proc_starttime(child)
        parent.popen.wait(timeout=3)
        registry.terminate_all()
        time.sleep(.15)
        same = read_proc_starttime(child) == child_start
        state = Path(f'/proc/{child}/stat').read_text().split(')')[-1].strip().split()[0] if same else None
        require(not same or state == 'Z', f'live descendant PID={child} state={state} survives exited leader cleanup')
        return 'descendant terminated'
    finally:
        # ONLY kill the group owned by this probe, and verify child identity.
        if child and read_proc_starttime(child) == child_start:
            try:
                os.killpg(parent.pgid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        registry.terminate_all()


def main():
    port = free_port()
    host = f'127.0.0.1:{port}'
    with tempfile.TemporaryDirectory(prefix='voxtype_independent_audit_') as tmp:
        token_path = Path(tmp) / 'token'
        log_path = Path(tmp) / 'daemon.log'
        with log_path.open('w') as log:
            daemon = subprocess.Popen(
                [sys.executable, '-m', 'voxtype', '--host', '127.0.0.1', '--port', str(port),
                 '--display', ':19876', '--no-hud', '--token-file', str(token_path)],
                cwd=ROOT, env={**os.environ, 'PYTHONPATH': str(ROOT / 'src')},
                stdout=log, stderr=log, start_new_session=True)
            token = ''

            def request(method, path, payload=None, headers=None, body=None):
                h = {'Host': host, 'Authorization': 'Bearer ' + token}
                h.update(headers or {})
                if payload is not None:
                    body = json.dumps(payload, ensure_ascii=True).encode()
                    h['Content-Type'] = 'application/json'
                conn = http.client.HTTPConnection('127.0.0.1', port, timeout=8)
                try:
                    conn.request(method, path, body=body, headers=h)
                    r = conn.getresponse()
                    return r.status, {k.lower(): v for k,v in r.getheaders()}, r.read()
                finally:
                    conn.close()

            def state():
                code, _, data = request('GET', '/api/state')
                require(code == 200, f'state HTTP {code}: {data!r}')
                return json.loads(data)

            def config_invalid(patch):
                before = state()['config']
                code, _, body = request('PUT', '/api/config', patch)
                after = state()['config']
                require(400 <= code < 500, f'expected 4xx, got {code}: {body!r}')
                require(before == after, 'invalid config caused a side effect')
                return f'HTTP {code}; unchanged'

            def config_valid(patch):
                code, _, body = request('PUT', '/api/config', patch)
                require(code == 200, f'expected 200, got {code}: {body!r}')
                return state()['config']

            def status(expected, method, path, **kw):
                code, headers, body = request(method, path, **kw)
                require(code in expected, f'expected {expected}, got {code}: {body[:250]!r}')
                require(headers.get('access-control-allow-origin') != '*', 'wildcard CORS')
                return f'HTTP {code}'

            try:
                deadline = time.monotonic() + 15
                while time.monotonic() < deadline:
                    require(daemon.poll() is None, f'daemon died: {log_path.read_text()}')
                    if token_path.exists():
                        token = token_path.read_text().strip()
                        try:
                            if request('GET', '/api/health')[0] == 200:
                                break
                        except (OSError, http.client.HTTPException):
                            pass
                    time.sleep(.08)
                else:
                    raise RuntimeError('isolated daemon readiness timeout')

                for field, value in [('gui_restore_delay_ms', -1), ('gui_restore_delay_ms', 999999),
                                     ('terminal_restore_delay_ms', 0), ('max_recording_sec', 0),
                                     ('max_recording_sec', -1), ('max_recording_sec', 121),
                                     ('max_recording_sec', 5.5), ('max_recording_sec', 'banana'),
                                     ('gui_restore_delay_ms', True)]:
                    check(f'config {field}={value!r}', lambda f=field,v=value: config_invalid({f:v}))
                # Pydantic intentionally permits coercion of integral floats/numeric strings.
                check('integral float config documented coercion', lambda: require(config_valid({'gui_restore_delay_ms':350.0})['gui_restore_delay_ms'] == 350, 'bad float coercion'))
                check('numeric string config documented coercion', lambda: require(config_valid({'max_recording_sec':'60'})['max_recording_sec'] == 60, 'bad string coercion'))
                for term in ['a', '中', '🚀', '界'*64]:
                    check(f'dictionary valid {term[:8]!r}', lambda t=term: require(config_valid({'custom_dictionary':[t]})['custom_dictionary'] == [t], 'UTF-8 round trip changed'))
                for name, items in [('markup', ['<script>alert(1)</script>']), ('nul', ['a\x00b']),
                                    ('65 chars', ['界'*65]), ('51 items', [f't{i}' for i in range(51)]),
                                    ('wrong item type', [123]), ('newline', ['a\nb'])]:
                    check(f'dictionary invalid {name}', lambda x=items: config_invalid({'custom_dictionary':x}))
                check('dictionary dedup/trim', lambda: require(config_valid({'custom_dictionary':[' A ', 'a', '', '中']})['custom_dictionary'] == ['A','中'], 'dedup wrong'))
                check('unsupported push_to_talk must reject', lambda: config_invalid({'trigger_mode':'push_to_talk'}))
                for ident, expected in [('notanint',{422}),('-1',{404}),('999999',{404})]:
                    check(f'repolish id {ident}', lambda i=ident,e=expected: status(e,'POST',f'/api/records/{i}/repolish',payload={'style':'tech_doc'}))
                check('empty repolish body', lambda: status({422},'POST','/api/records/1/repolish',body=b''))
                check('empty upload body', lambda: status({400},'POST','/api/dictation/upload',body=b''))
                check('empty cancel body legal no-op', lambda: status({200},'POST','/api/dictation/cancel',body=b''))
                check('empty config body legal no-op', lambda: status({200},'PUT','/api/config',body=b''))
                for method in ['DELETE','PATCH','OPTIONS','POST']:
                    check(f'wrong method {method}', lambda m=method: status({405},m,'/api/state'))
                for index, auth in enumerate([token, 'Basic '+token, 'Bearer', 'Bearer ', 'bearer '+token, 'Bearer café', 'Bearer \x80']):
                    check(f'auth malformed case {index}', lambda a=auth: status({401},'GET','/api/state',headers={'Authorization':a}))
                for origin, expected in [('null',{403}), ('http://'+host+'/path',{403}),
                                         ('https://'+host,{403}), (f'http://localhost:{port}',{403}),
                                         ('http://'+host,{200})]:
                    check(f'origin {origin}', lambda o=origin,e=expected: status(e,'GET','/api/state',headers={'Origin':o}))

                def malformed_length(value):
                    with socket.create_connection(('127.0.0.1',port),timeout=3) as s:
                        s.settimeout(3)
                        s.sendall((f'PUT /api/config HTTP/1.1\r\nHost: {host}\r\nAuthorization: Bearer {token}\r\nContent-Length: {value}\r\nConnection: close\r\n\r\n').encode())
                        s.shutdown(socket.SHUT_WR)
                        response = s.recv(8192)
                    require(b' 400 ' in response.split(b'\r\n')[0], f'bad response: {response[:150]!r}')
                    return response.split(b'\r\n')[0].decode()
                for cl in ['-5','abc']:
                    check(f'Content-Length {cl}', lambda v=cl: malformed_length(v))

                def html_contract():
                    code, headers, data = request('GET','/')
                    text = data.decode()
                    require(code == 200, f'HTML HTTP {code}')
                    m = re.search(r'const SESSION_TOKEN = (.+?);',text)
                    require(m and json.loads(m.group(1)) == token, 'token not clean JSON inline')
                    require('__VOXTYPE_SESSION_TOKEN__' not in text, 'unreplaced token placeholder')
                    require('innerHTML' not in text, 'innerHTML requires sink audit')
                    for style in ['formal_doc','tech_doc','conversational']:
                        require(f'data-style="{style}"' in text and style in state()['styles'], f'missing template {style}')
                    require(headers.get('cache-control') == 'no-store', 'token page cacheable')
                    return 'clean token; all 3 templates; textContent only'
                check('HTML and backend contract', html_contract)
                check('zero-frame WAV', lambda: rejected_audio(wav(frames=0)))
                check('8-bit WAV', lambda: rejected_audio(wav(width=1)))
                check('6-channel WAV', lambda: rejected_audio(wav(channels=6)))
                check('truncated WAV data must reject', lambda: rejected_audio(wav()[:46]))
                check('RIFF header with missing chunks', lambda: rejected_audio(b'RIFF'+struct.pack('<I',64)+b'WAVE'+b'\x00'*32))
                check('classify empty', lambda: require(classify_window(0,'','').app_label == '桌面应用', 'empty classification'))
                check('classify uppercase 1PASSWORD', lambda: require(classify_window(1,'Unlock','1PASSWORD').is_sensitive, 'uppercase sensitive missed'))
                check('classify sudo terminal', lambda: require(classify_window(1,'sudo password','XTerm').is_sensitive and classify_window(1,'sudo password','XTerm').is_terminal, 'sudo classification missed'))
                check('exited process leader descendant cleanup', exited_parent_descendant)
                check('daemon alive after malformed requests', lambda: require(state()['state'] == 'IDLE', 'daemon not IDLE'))
            finally:
                daemon.terminate()
                try:
                    daemon.wait(timeout=6)
                except subprocess.TimeoutExpired:
                    os.killpg(daemon.pid,signal.SIGKILL)
                    daemon.wait(timeout=3)
                # Save useful server diagnostics, never the ephemeral token.
                (ROOT/'artifacts'/'adversarial_daemon.log').write_text(log_path.read_text().replace(token,'[REDACTED]') if token else log_path.read_text())

    failed = sum(not passed for _,passed,_ in RESULTS)
    summary = {'total':len(RESULTS),'passed':len(RESULTS)-failed,'failed':failed,
               'cases':[{'name':n,'passed':p,'detail':d} for n,p,d in RESULTS]}
    (ROOT/'artifacts'/'adversarial_results.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n')
    print(f'ADVERSARIAL RESULT: {len(RESULTS)-failed}/{len(RESULTS)} passed; {failed} FAILED',flush=True)
    return 1 if failed else 0


if __name__ == '__main__':
    raise SystemExit(main())
