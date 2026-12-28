#!/usr/bin/env python3
"""Independent adversarial audit. Requires project's ws and installed Python Playwright.
Run: python3 tests/adversarial_probe.py [base URL]. Safe assertions PASS; defects FAIL and exit 1.
No production modifications. All attacker sockets/browser contexts are closed.
"""
import json
import subprocess
import sys
from pathlib import Path
from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else 'http://127.0.0.1:3000'
ROOT = Path(__file__).resolve().parents[1]
RESULTS = []

def probe(name, fn):
    try:
        detail = fn()
        RESULTS.append((name, True, str(detail or '安全断言成立')))
    except Exception as e:
        RESULTS.append((name, False, str(e)))
    print(('PASS' if RESULTS[-1][1] else 'FAIL') + ' ' + name + ': ' + RESULTS[-1][2], flush=True)

NODE = r'''
import WebSocket from 'ws';
import {webcrypto} from 'node:crypto';
const base=process.argv[2], url=base.replace(/^http/,'ws')+'/api/ws';
const rows=[]; const sockets=[]; const sleep=ms=>new Promise(r=>setTimeout(r,ms));
async function test(name,fn){try{rows.push({name,ok:true,detail:await fn()})}catch(e){rows.push({name,ok:false,detail:e.message})}}
async function open(options={}){return await new Promise((resolve,reject)=>{const w=new WebSocket(url,options);sockets.push(w);w.frames=[];w.on('message',d=>{try{w.frames.push(JSON.parse(d.toString()))}catch{}});w.on('error',reject);w.on('unexpected-response',(_,r)=>{w.terminate();reject(new Error('HTTP '+r.statusCode))});w.on('open',()=>resolve(w));setTimeout(()=>reject(new Error('open timeout')),1500).unref()})}
async function key(){const k=await webcrypto.subtle.generateKey({name:'ECDH',namedCurve:'P-256'},false,['deriveBits']);return Buffer.from(await webcrypto.subtle.exportKey('raw',k.publicKey)).toString('base64')}
async function expectReject(options){try{const w=await open(options);w.close();throw new Error('非法 Origin 被接受')}catch(e){if(!e.message.includes('HTTP 403'))throw e;return e.message}}
await test('A01 32KB+ frame',async()=>{const w=await open();let code;w.on('close',c=>code=c);w.send('x'.repeat(40000));await sleep(350);if(code!==1009)throw new Error('expected close 1009, got '+code);return 'close 1009'});
await test('A02 binary JSON frame',async()=>{const w=await open();w.send(Buffer.from(JSON.stringify({type:'join',roomHash:'a'.repeat(64),pubKeyB64:await key()})));await sleep(200);if(w.frames.some(m=>m.type==='joined'))throw new Error('binary join 被接受（文档承诺 reject binary）');if(!w.frames.some(m=>m.type==='error') && w.readyState===1)throw new Error('未拒绝');return 'rejected'});
await test('A03 malformed burst 100 frames',async()=>{const w=await open();for(let i=0;i<100;i++)w.send('{');await sleep(350);const n=w.frames.filter(m=>m.type==='error').length;if(n!==100 && w.readyState===1)throw new Error('unhandled malformed burst '+n);return '100 frames handled; 此有限探针不证明有 rate limit'});
await test('A04 non-ASCII Origin',()=>expectReject({headers:{Origin:'http://\u00e9vil.example'}}));
await test('A05 forwarded-host Origin bypass',()=>expectReject({headers:{Origin:'https://evil.example','x-forwarded-host':'evil.example'}}));
await test('A06 same-room rejoin cap & cleanup',async()=>{const room='b'.repeat(64),p=await key();const a=await open(),b=await open();a.send(JSON.stringify({type:'join',roomHash:room,pubKeyB64:p}));b.send(JSON.stringify({type:'join',roomHash:room,pubKeyB64:await key()}));await sleep(150);a.send(JSON.stringify({type:'join',roomHash:room,pubKeyB64:p}));await sleep(150);if(a.frames.filter(m=>m.type==='joined').length!==2)throw new Error('same room rejected');a.close();b.close();await sleep(150);const c=await open();c.send(JSON.stringify({type:'join',roomHash:room,pubKeyB64:await key()}));await sleep(150);if(c.frames.find(m=>m.type==='joined')?.peerCount!==1)throw new Error('room membership leak');return 'rejoin=2 members; after close fresh peerCount=1'});
for(const w of sockets)w.terminate();
console.log(JSON.stringify(rows));
'''

ATTACK_JOIN = r'''async ({code,invalid}) => {
 const c=await import('/src/lib/crypto.ts');
 const kp=await c.generateEphemeralKeyPair();
 const hash=await c.deriveRoomHash(code);
 const w=new WebSocket(location.origin.replace(/^http/,'ws')+'/api/ws');
 window.attacker={w,c,kp,frames:[]};
 const joined=await new Promise((resolve,reject)=>{
  const timer=setTimeout(()=>reject(Error('attacker join timeout')),3000);
  w.onmessage=e=>{const m=JSON.parse(e.data);window.attacker.frames.push(m);if(m.type==='joined'||m.type==='error'){clearTimeout(timer);resolve(m)}};
  w.onopen=()=>w.send(JSON.stringify({type:'join',roomHash:hash,pubKeyB64:invalid?'BA'+ 'A'.repeat(85)+'=':kp.publicKeyB64}));
 });
 window.attacker.joined=joined;window.attacker.hash=hash;
 if(!invalid && joined.type==='joined')window.attacker.keys=await c.deriveSessionKeys({localPrivateKey:kp.keyPair.privateKey,localPublicKeyRaw:kp.publicKeyRaw,remotePublicKeyB64:joined.remotePeer.pubKeyB64,roomCode:code,roomHash:hash,epoch:1});
 return joined;
}'''


def main():
    cp = subprocess.run(['node', '--input-type=module', '-', BASE], input=NODE, text=True, capture_output=True, cwd=ROOT, timeout=25)
    if cp.returncode:
        probe('raw WS harness', lambda: (_ for _ in ()).throw(AssertionError(cp.stderr)))
    else:
        for row in json.loads(cp.stdout.strip().splitlines()[-1]):
            def check(row=row):
                assert row['ok'], row['detail']
                return row['detail']
            probe(row['name'], check)
    with sync_playwright() as p:
        browser=p.chromium.launch(headless=True,executable_path='/usr/bin/chromium')
        contexts=[]
        def page_new(width=1360):
            ctx=browser.new_context(viewport={'width':width,'height':844});contexts.append(ctx)
            pg=ctx.new_page();pg.set_default_timeout(4000)
            pg.goto(BASE,wait_until='networkidle')
            return pg
        def pair(code):
            pg=page_new();errors=[];pg.on('pageerror',lambda e:errors.append(str(e)))
            pg.get_by_test_id('room-code-input').fill(code)
            pg.get_by_test_id('lobby-force-relay-switch').click()
            pg.get_by_test_id('join-room-btn').click()
            pg.get_by_test_id('waiting-peer-card').wait_for()
            return pg,errors
        def invalid_join():
            pg,errors=pair('AUDIT-INVALID-POINT')
            joined=pg.evaluate(ATTACK_JOIN,{'code':'AUDIT-INVALID-POINT','invalid':True})
            pg.wait_for_timeout(400)
            assert joined['type']=='error' and not errors, f"server={joined['type']}; browser pageerrors={errors}; waiting_card={pg.get_by_test_id('waiting-peer-card').count()}"
        probe('B01 off-curve (0,0) join -> real browser',invalid_join)
        def rekey_bad():
            pg,errors=pair('AUDIT-BAD-REKEY')
            pg.evaluate(ATTACK_JOIN,{'code':'AUDIT-BAD-REKEY','invalid':False})
            pg.get_by_test_id('message-input').wait_for()
            pg.get_by_test_id('audit-tab-verify').click()
            pg.get_by_test_id('rekey-btn').click()
            pg.evaluate("() => attacker.w.send(JSON.stringify({type:'signal',kind:'rekey_ack',payload:{targetEpoch:2,nextPubKeyB64:'BA'+'A'.repeat(85)+'='}}))")
            pg.wait_for_timeout(800)
            btn=pg.get_by_test_id('rekey-btn')
            assert not errors and not btn.is_disabled(),f'pageerrors={errors}; rekey_button={btn.inner_text()}; disabled={btn.is_disabled()}'
        probe('B02 invalid rekey ACK recovery',rekey_bad)
        def replay_burst():
            pg,errors=pair('AUDIT-REPLAY-BURST')
            pg.evaluate(ATTACK_JOIN,{'code':'AUDIT-REPLAY-BURST','invalid':False})
            pg.get_by_test_id('message-input').wait_for()
            pg.evaluate(r'''async()=>{const a=attacker;const e=await a.c.encryptEnvelope({sendKey:a.keys.sendKey,sendDir:a.keys.sendDir,roomHash:a.hash,epoch:1,seq:1,plaintext:'DUPLICATE_BURST_MARKER'});const f=JSON.stringify({type:'relay_envelope',envelope:e});for(let i=0;i<20;i++)a.w.send(f)}''')
            pg.wait_for_timeout(1000)
            n=pg.get_by_test_id('msg-peer').count()
            assert n==1 and not errors,f'20 identical authenticated frames rendered {n} times; errors={errors}'
            return 'only 1 plaintext rendered'
        probe('B03 concurrent replay burst',replay_burst)
        def delayed_replay():
            pg,errors=pair('AUDIT-DELAYED-REPLAY')
            pg.evaluate(ATTACK_JOIN,{'code':'AUDIT-DELAYED-REPLAY','invalid':False})
            pg.get_by_test_id('message-input').wait_for()
            pg.evaluate(r'''async()=>{const real=crypto.subtle.decrypt.bind(crypto.subtle);crypto.subtle.decrypt=async(...args)=>{await new Promise(r=>setTimeout(r,100));return real(...args)};const a=attacker;const e=await a.c.encryptEnvelope({sendKey:a.keys.sendKey,sendDir:a.keys.sendDir,roomHash:a.hash,epoch:1,seq:1,plaintext:'REAL_CRYPTO_DELAY_REPLAY'});const f=JSON.stringify({type:'relay_envelope',envelope:e});for(let i=0;i<20;i++)a.w.send(f)}''')
            pg.wait_for_timeout(800)
            n=pg.get_by_test_id('msg-peer').count()
            assert n==1 and not errors,f'100ms scheduling delay, real WebCrypto decrypt: identical frame rendered {n} times; errors={errors}'
            return 'serialized correctly under decrypt latency'
        probe('B10 concurrent replay with real decrypt scheduling delay',delayed_replay)
        def future_epoch():
            pg,errors=pair('AUDIT-FUTURE-EPOCH')
            pg.evaluate(ATTACK_JOIN,{'code':'AUDIT-FUTURE-EPOCH','invalid':False})
            pg.get_by_test_id('audit-tab-verify').click()
            before=pg.get_by_test_id('safety-number-readout').inner_text()
            pg.evaluate("()=>{for(const epoch of [99,1])attacker.w.send(JSON.stringify({type:'signal',kind:'rekey_propose',payload:{targetEpoch:epoch,nextPubKeyB64:attacker.kp.publicKeyB64}}))}")
            pg.wait_for_timeout(350)
            assert before==pg.get_by_test_id('safety-number-readout').inner_text() and not errors
            return '99 ignored by client; 1 rejected by server; key unchanged'
        probe('B04 spoofed epoch 99/1',future_epoch)
        def fragment(fragment):
            ctx=browser.new_context(viewport={'width':390,'height':844});contexts.append(ctx)
            pg=ctx.new_page();errors=[];pg.on('pageerror',lambda e:errors.append(str(e)))
            pg.goto(BASE+'/#room='+fragment,wait_until='networkidle')
            assert not errors and '#room=' not in pg.url, f'errors={errors}; fragment retained={"#room=" in pg.url}'
            return 'no crash; URL scrubbed; input chars='+str(len(pg.get_by_test_id('room-code-input').input_value()))
        probe('B05 malformed percent fragment',lambda:fragment('%E0%A4%A'))
        probe('B06 100KB fragment',lambda:fragment('A'*100000))
        def mobile():
            pg=page_new(390)
            pg.get_by_test_id('generate-room-code-btn').click();pg.get_by_test_id('join-room-btn').click()
            pg.get_by_test_id('waiting-peer-card').wait_for()
            overflow=pg.evaluate('()=>document.documentElement.scrollWidth>document.documentElement.clientWidth')
            pg.get_by_role('button',name='安全验证与抓包').click()
            pg.get_by_test_id('audit-tab-boundaries').click()
            assert not overflow and pg.get_by_test_id('boundaries-panel').is_visible()
            return '390px waiting/chat/audit navigation works; no root overflow'
        probe('B07 narrow workspace interaction',mobile)
        def headers():
            pg=page_new();r=pg.request.get(BASE+'/')
            missing=[h for h in ['x-content-type-options','referrer-policy','content-security-policy'] if h not in r.headers]
            assert not missing,'missing='+','.join(missing)+'; HTML meta no-referrer exists but not HTTP-wide policy'
        probe('B08 HTTP security headers',headers)
        def routes():
            pg=page_new();a=pg.request.get(BASE+'/api/trpc/auth.me');b=pg.request.get(BASE+'/api/oauth/callback')
            assert a.status==404 and b.status==404,f'auth.me={a.status} body={a.text()[:150]}; oauth.callback={b.status} body={b.text()[:100]}'
        probe('B09 unused OAuth/tRPC surface',routes)
        def oversized_receiver():
            pg,errors=pair('AUDIT-RECV-SIZE')
            pg.evaluate(ATTACK_JOIN,{'code':'AUDIT-RECV-SIZE','invalid':False})
            pg.get_by_test_id('message-input').wait_for()
            pg.evaluate(r'''async()=>{const a=attacker;const iv=crypto.getRandomValues(new Uint8Array(12));const aad=a.c.buildCanonicalAad({version:1,roomHash:a.hash,dir:a.keys.sendDir,epoch:1,seq:1,msgType:'chat'});const ct=await crypto.subtle.encrypt({name:'AES-GCM',iv,additionalData:aad,tagLength:128},a.keys.sendKey,new TextEncoder().encode('Z'.repeat(5000)));a.w.send(JSON.stringify({type:'relay_envelope',envelope:{v:1,roomHash:a.hash,dir:a.keys.sendDir,epoch:1,seq:1,msgType:'chat',iv:a.c.bytesToBase64(iv),ct:a.c.bytesToBase64(new Uint8Array(ct)),aadDigest:'abcdef0123456789'}}))}''')
            pg.wait_for_timeout(500)
            n=pg.get_by_test_id('msg-peer').count()
            assert n==0 and not errors,f'5000B authenticated plaintext displayed={n}; receiver does not enforce 4096B limit'
        probe('B11 receiver 5000B plaintext bound',oversized_receiver)
        def weak_room():
            pg=page_new()
            result=pg.evaluate(r'''async()=>{const c=await import('/src/lib/crypto.ts');const target=await c.deriveRoomHash('0042');for(let i=0;i<100;i++){const guess=String(i).padStart(4,'0');if(await c.deriveRoomHash(guess)===target)return {recovered:guess,attempts:i+1}}return {recovered:null}}''')
            pg.get_by_test_id('room-code-input').fill('0042')
            allowed=pg.get_by_test_id('join-room-btn').is_enabled()
            assert not allowed or not result['recovered'],f'4-digit code accepted={allowed}; offline roomHash dictionary recovered={result}'
        probe('B12 low entropy roomCode offline dictionary',weak_room)
        for ctx in contexts:ctx.close()
        browser.close()
    print('\nSUMMARY: %d PASS / %d FAIL'%(sum(x[1] for x in RESULTS),sum(not x[1] for x in RESULTS)),flush=True)
    return 1 if any(not x[1] for x in RESULTS) else 0

if __name__=='__main__':
    try:sys.exit(main())
    except Exception as e:
        print('FAIL harness: '+str(e),flush=True);sys.exit(2)
