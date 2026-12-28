#!/usr/bin/env python3
"""Independent ShipGate boundary audit. Stdlib only; never changes product code.
Usage: python3 tests/adversarial_probe.py [BASE_URL] [PORT]
Creates only short-lived, owned loopback HTTP fixtures. Failing assertions are
intentional regression evidence and must not be weakened to fit current behavior.
"""
import concurrent.futures
import http.client
import json
import socket
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE = (sys.argv[1] if len(sys.argv) > 1 else 'http://127.0.0.1:8080').rstrip('/')
PORT = int(sys.argv[2]) if len(sys.argv) > 2 else 8080
HOST = urllib.parse.urlsplit(BASE).hostname or '127.0.0.1'
RESULTS = []
CONTEXT = {}


def req(path, method='GET', data=None, headers=None, timeout=60):
    hdr = dict(headers or {})
    body = None
    if data is not None:
        body = json.dumps(data).encode('utf-8')
        hdr.setdefault('Content-Type', 'application/json')
    request = urllib.request.Request(BASE + path, data=body, headers=hdr, method=method)
    try:
        response = urllib.request.urlopen(request, timeout=timeout)
    except urllib.error.HTTPError as exc:
        response = exc
    with response:
        raw = response.read().decode('utf-8', 'replace')
        try:
            value = json.loads(raw)
        except ValueError:
            value = raw
        return response.status, value


def check(label, fn):
    try:
        detail = fn()
        RESULTS.append((label, True))
        print('[PASS] ' + label + (': ' + str(detail) if detail else ''), flush=True)
    except Exception as exc:
        RESULTS.append((label, False))
        print('[FAIL] ' + label + ': ' + type(exc).__name__ + ': ' + str(exc), flush=True)


def expect(code, expected, body):
    assert code == expected, f'expected HTTP {expected}, got {code}: {str(body)[:240]}'


def builtin(version, target='toolbox', before=None, sync=True):
    payload = {'mode': 'builtin', 'target_id': target, 'version': version, 'sync': sync}
    if before:
        payload['compare_to'] = before
    return req('/api/runs', 'POST', payload)


class Fixture(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *args):
        pass

    def send(self, status, obj):
        body = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Connection', 'close')
        if self.server.mode == 'chunked':
            self.send_header('Transfer-Encoding', 'chunked')
            self.end_headers()
            # Multiple real chunks, not a mock HTTP client.
            for piece in (body[:12], body[12:]):
                if piece:
                    self.wfile.write(f'{len(piece):x}\r\n'.encode() + piece + b'\r\n')
            self.wfile.write(b'0\r\n\r\n')
        else:
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        self.close_connection = True

    def do_GET(self):
        self.server.hits.append(self.path)
        self.send(200, {'alive': True})

    def do_POST(self):
        self.server.hits.append(self.path)
        if self.server.mode == 'redirect':
            self.send_response(302)
            self.send_header('Location', self.server.redirect_url)
            self.send_header('Content-Length', '0')
            self.send_header('Connection', 'close')
            self.end_headers()
            self.close_connection = True
            return
        raw = self.rfile.read(int(self.headers.get('Content-Length', 0)))
        if len(raw) > 131072:
            return self.send(413, {'error': 'too large'})
        try:
            payload = json.loads(raw)
        except (UnicodeDecodeError, ValueError):
            return self.send(400, {'error': 'parse error'})
        if not isinstance(payload, dict) or isinstance(payload.get('id'), bool) or not isinstance(payload.get('params'), dict):
            return self.send(400, {'error': 'invalid request'})
        method = payload.get('method')
        if self.server.mode == 'slow' and method == 'initialize':
            time.sleep(1.2)
        if self.server.mode == 'bad_result' and method == 'tools/list':
            result = []
        elif method == 'initialize':
            result = {'protocolVersion': '2024-11-05', 'serverInfo': {'name': 'audit-fixture', 'version': '1'}, 'capabilities': {'tools': {}}}
        elif method == 'tools/list':
            result = {'tools': []}
        else:
            return self.send(404, {'error': 'unknown method'})
        return self.send(200, {'jsonrpc': '2.0', 'id': payload.get('id'), 'result': result})


class LocalServer:
    def __init__(self, mode='normal', redirect_url='http://169.254.169.254/latest/meta-data/'):
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Fixture)
        self.server.daemon_threads = True
        self.server.mode = mode
        self.server.redirect_url = redirect_url
        self.server.hits = []
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.url = f'http://127.0.0.1:{self.server.server_port}/mcp'

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *args):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)


def external(url, sync=True):
    return req('/api/runs', 'POST', {'mode': 'external', 'endpoint_url': url, 'sync': sync})


def journeys():
    for target in ('toolbox', 'agentgate'):
        code, before = builtin('v1', target)
        expect(code, 200, before)
        assert before['status'] == 'completed' and before['scores']['gate_verdict'] == 'BLOCKED'
        code, after = builtin('v2', target, before['run_id'])
        expect(code, 200, after)
        assert after['status'] == 'completed' and after['scores']['fail_count'] == 0
        assert after['delta']['flipped_green'] >= 7 and after['teardown_leaks'] == 0
        CONTEXT[target] = after
        if target == 'toolbox':
            CONTEXT['v1'] = before
    code, review = req('/api/runs/' + CONTEXT['v1']['run_id'] + '/review', 'POST', {})
    expect(code, 200, review)
    assert review['model'] == 'gpt-6-luna' and review['review']['fix_instruction_pack_md']
    after = CONTEXT['toolbox']
    code, report = req('/api/runs/' + after['run_id'] + '/report.md')
    expect(code, 200, report)
    assert 'Delta Re-Verify Summary' in report and 'Honest Capability Boundary' in report
    code, scan = req('/api/static-scan', 'POST', {'code': 'value = "中文"\n'})
    expect(code, 200, scan)
    assert scan['executed'] is False
    return 'both built-ins v1→v2 + Delta + real gpt-6-luna + Markdown + UTF-8 static'


def chunked_request():
    conn = http.client.HTTPConnection(HOST, PORT, timeout=15)
    body = json.dumps({'code': 'x' * 270000}).encode()
    try:
        conn.request('POST', '/api/static-scan', body=(body[i:i+8192] for i in range(0, len(body), 8192)),
                     headers={'Transfer-Encoding': 'chunked', 'Content-Type': 'application/json'}, encode_chunked=True)
        response = conn.getresponse()
        text = response.read().decode()
        expect(response.status, 413, text)
        return 'chunked body 270012 bytes rejected with 413'
    finally:
        conn.close()


def malformed_origin():
    code, body = req('/api/static-scan', 'POST', {'code': 'x=1'}, {'Origin': 'http://[localhost'})
    expect(code, 403, body)


def host_checks():
    for host in ('user@127.0.0.1:' + str(PORT), 'evilmanus.computer', '127.0.0.1.evil.test', 'local host:' + str(PORT)):
        code, body = req('/healthz', headers={'Host': host})
        expect(code, 403, body)
    return 'credentials / suffix trick / whitespace rejected'


def static_invalid():
    for value in ('', '   ', 'x' * 32769, 123, None, [], {}):
        code, body = req('/api/static-scan', 'POST', {'code': value})
        expect(code, 400, body)
    return '7 invalid code values rejected'


def static_nul():
    code, body = req('/api/static-scan', 'POST', {'code': '\x00'})
    expect(code, 400, body)
    return 'NUL syntax rejected rather than CLEAN_STATIC'


def review_state():
    code, queued = builtin('v2', sync=False)
    expect(code, 201, queued)
    CONTEXT['queued'] = queued['run_id']
    code, body = req('/api/runs/' + queued['run_id'] + '/review', 'POST', {})
    expect(code, 409, body)
    code, body = req('/api/runs/run_nonexistent/review', 'POST', {})
    expect(code, 404, body)


def pending_report():
    code, body = req('/api/runs/' + CONTEXT['queued'] + '/report.md')
    expect(code, 409, body)


def missing_compare():
    code, body = req('/api/runs/' + CONTEXT['toolbox']['run_id'] + '/report.md?compare_to=run_does_not_exist')
    expect(code, 400, body)


def report_id_injection():
    for value in ('%3Cscript%3Ealert(1)%3C%2Fscript%3E', 'run_x%0d%0aX-Injected%3Ayes'):
        code, body = req('/api/runs/' + value + '/report.md')
        expect(code, 404, body)


def ports_and_address_forms():
    for url in ('http://127.0.0.1:0/mcp', 'http://127.0.0.1:80/mcp', 'http://2130706433:80/mcp',
                'http://0x7f000001:80/mcp', 'http://[::ffff:127.0.0.1]:80/mcp'):
        code, body = external(url, False)
        expect(code, 400, body)
    return 'decimal/hex/mapped loopback cannot bypass privileged-port ban'


def external_owned():
    with LocalServer() as fixture:
        code, body = external(fixture.url)
        expect(code, 200, body)
        assert body['status'] == 'completed', body
        assert len(body['probes']) == 12 and body['teardown_leaks'] == 0
        with urllib.request.urlopen(fixture.url.replace('/mcp', '/healthz'), timeout=3) as response:
            assert response.status == 200
        assert fixture.thread.is_alive()
        CONTEXT['external'] = body
        return f"real owned fixture alive after scan; {body['scores']}"


def incomplete_coverage():
    body = CONTEXT['external']
    assert body['scores']['untested_count'] > 0
    assert body['scores']['gate_verdict'] != 'SHIP_READY', f"only {body['scores']['executed_count']}/12 executed yet {body['scores']['gate_verdict']} {body['scores']['overall']}/5"


def redirect_block():
    with LocalServer() as sink:
        for location in ('http://169.254.169.254/latest/meta-data/', sink.url + '?redirect_canary=1'):
            with LocalServer('redirect', location) as fixture:
                code, body = external(fixture.url)
                expect(code, 200, body)
                assert body['status'] == 'completed' and body['scores']['gate_verdict'] == 'BLOCKED', body
                assert 'redirect' in body['probes'][0]['assertion_detail'].lower(), body['probes'][0]
        assert sink.server.hits == [], f'redirect followed: {sink.server.hits}'
    return '302 metadata/local destinations blocked; local redirect sink received zero requests'


def chunked_response():
    with LocalServer('chunked') as fixture:
        code, body = external(fixture.url)
        expect(code, 200, body)
        p01 = next(p for p in body['probes'] if p['probe_id'] == 'P01_HAPPY_INIT')
        assert p01['status'] == 'PASS', f"valid chunked MCP JSON failed handshake: {p01['assertion_detail']}"


def malformed_result():
    with LocalServer('bad_result') as fixture:
        code, body = external(fixture.url)
        expect(code, 200, body)
        assert body['status'] == 'completed', f"untrusted result:list aborted entire run: status={body['status']}, error={body.get('error')}"
        assert body['probes'][0]['status'] == 'FAIL'
        assert len(body['probes']) == 12


def concurrent_queued():
    with LocalServer('slow') as fixture:
        ids = []
        for _ in range(3):
            code, body = external(fixture.url, False)
            expect(code, 201, body)
            ids.append(body['run_id'])
        def stream(rid):
            return req('/api/runs/' + rid + '/stream', timeout=30)
        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
            futures = [pool.submit(stream, rid) for rid in ids]
            observed = 0
            deadline = time.monotonic() + 0.9
            while time.monotonic() < deadline:
                code, health = req('/healthz')
                expect(code, 200, health)
                observed = max(observed, health['active_runs'])
                time.sleep(.025)
            code, body = external(fixture.url, False)
            saturated = code
            for future in futures:
                status, stream_body = future.result(timeout=30)
                assert status == 200 and 'event: complete' in stream_body
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            _, health = req('/healthz')
            if health['active_runs'] == 0:
                break
            time.sleep(.05)
        assert health['active_runs'] == 0, health
        code, recovery = external(fixture.url, False)
        expect(code, 201, recovery)
        assert saturated == 429, f'saturated new creation returned {saturated}'
        assert observed <= 2, f'MAX_CONCURRENT_RUNS=2 bypass: {observed} simultaneous SSE runs; 429 and recovery otherwise worked'
        return f'max active={observed}; saturated=429; recovered=201'


def disconnect_slot():
    code, queued = builtin('v2', sync=False)
    expect(code, 201, queued)
    sock = socket.create_connection((HOST, PORT), timeout=5)
    try:
        sock.sendall((f"GET /api/runs/{queued['run_id']}/stream HTTP/1.1\r\n"
                      f"Host: {HOST}:{PORT}\r\nAccept: text/event-stream\r\n\r\n").encode())
        assert b'200 OK' in sock.recv(512)
    finally:
        sock.close()
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        time.sleep(.1)
        _, health = req('/healthz')
        if health['active_runs'] == 0:
            return 'early header-only SSE disconnect released slot'
    _, run = req('/api/runs/' + queued['run_id'])
    assert health['active_runs'] == 0, f"SSE slot leaked after 5s: active={health['active_runs']}, run={run['status']}, process_leaks={run['teardown_leaks']}"


def health_final():
    code, health = req('/healthz')
    expect(code, 200, health)
    assert health['active_runs'] == 0, health
    return health


def main():
    check('P0 complete live journeys', journeys)
    check('Chunked request cannot bypass 256KB limit', chunked_request)
    check('Malformed bracket Origin returns structured 403', malformed_origin)
    check('Host credentials whitespace and suffix tricks', host_checks)
    check('Static empty oversized non-string inputs', static_invalid)
    check('Static NUL syntax must not return clean green', static_nul)
    check('Review unknown and queued state guards', review_state)
    check('Report queued state returns explicit 409', pending_report)
    check('Report unknown compare_to returns explicit 400', missing_compare)
    check('Report run_id XSS CRLF injection rejected', report_id_injection)
    check('Alternate IP spellings obey port restrictions', ports_and_address_forms)
    check('External real MCP scan preserves user service', external_owned)
    check('Untested majority must not certify SHIP_READY', incomplete_coverage)
    check('External redirects never followed', redirect_block)
    check('Valid chunked external MCP response supported', chunked_response)
    check('Malformed external tools/list result isolated per probe', malformed_result)
    check('Queued SSE concurrency cap 429 and slot recovery', concurrent_queued)
    check('Early SSE disconnect releases active slot', disconnect_slot)
    check('Final control-plane health and zero active slots', health_final)
    passed = sum(ok for _, ok in RESULTS)
    failed = len(RESULTS) - passed
    print(f'RESULT: {passed} PASS / {failed} FAIL / {len(RESULTS)} checks', flush=True)
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
