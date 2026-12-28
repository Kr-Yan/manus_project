#!/usr/bin/env python3
"""Independent audit. Run: xvfb-run -a python3 tests/adversarial_probe.py
Uses real dist MV3 and actual provider for approval/concurrency; no mocked LLM.
Pure policy probes bundle original TS into an isolated audit global, not production.
Exit 1 means at least one security/robustness expectation failed.
"""
import http.server
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
RESULTS = []
HTML = '''<!doctype html><meta charset="utf-8"><title>Audit Boundary</title>
<style>input,textarea,select,div[contenteditable]{display:block;margin:10px;width:240px;min-height:30px}</style>
<h1>Audit Boundary</h1>
<textarea name="secret_notes">AUDIT_SECRET_TEXTAREA_811</textarea>
<label>Secret notes <textarea name="nested_secret_notes">AUDIT_NESTED_LABEL_SECRET_899</textarea></label>
<div id="lbl-sec">API Key <textarea name="secret_lbl_inner">AUDIT_ARIA_LABELLEDBY_901</textarea></div>
<input aria-labelledby="lbl-sec" name="indirect_key" value="AUDIT_INDIRECT_VAL_902">
<textarea id="secret-root-lbl" name="secret_root_notes">AUDIT_DIRECT_ROOT_903</textarea>
<input aria-labelledby="secret-root-lbl" name="ordinary_ref" value="ordinary_ref_val">
<a href="http://127.0.0.1/echo?leak=AUDIT_SECRET_TEXTAREA_811" name="AUDIT_SECRET_TEXTAREA_811">Inspect link</a>
<input placeholder="Enter your OTP" value="AUDIT_OTP_822">
<input type="text" name="SeCrEt_ToKeN" value="AUDIT_CASE_833">
<input type="hidden" value="AUDIT_HIDDEN_844">
<div contenteditable="true" aria-label="Password secret">AUDIT_EDITABLE_855</div>
<select name="secret_token"><option value="AUDIT_OPTION_VALUE_866">AUDIT_OPTION_TEXT_877</option></select>
<form onsubmit="event.preventDefault();window.submitCount=(window.submitCount||0)+1">
<input id="ordinary" name="title" value="ordinary"><button id="submit">Submit audit</button></form>
<button id="safe" type="button" onclick="window.safeCount=(window.safeCount||0)+1">Show details</button>
<script>window.submitCount=0;window.safeCount=0;window.wrongCount=0;</script>'''

class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = HTML.encode()
        self.send_response(200)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def log_message(self, *args):
        pass

def record(name, ok, detail):
    RESULTS.append({'case': name, 'pass': bool(ok), 'detail': detail})
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {json.dumps(detail, ensure_ascii=False)}", flush=True)

def main():
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f'http://127.0.0.1:{server.server_port}/'
    try:
        with tempfile.TemporaryDirectory(prefix='sidepilot_adversarial_') as temp:
            entry = Path(temp)/'entry.ts'
            bundle = Path(temp)/'audit.js'
            entry.write_text(f'''import * as policy from "{ROOT}/src/shared/policy";
import * as sanitizer from "{ROOT}/src/shared/sanitizer";
import * as schema from "{ROOT}/src/shared/schema";
globalThis.__audit = {{policy,sanitizer,schema}};''')
            subprocess.run(['node', '--input-type=module', '-e', 'import {build} from "esbuild"; await build({entryPoints:[process.argv[1]],bundle:true,format:"iife",outfile:process.argv[2]})', str(entry), str(bundle)], cwd=ROOT, check=True)
            with sync_playwright() as p:
                ctx = p.chromium.launch_persistent_context(str(Path(temp)/'profile'), executable_path='/usr/bin/chromium', headless=False,
                    args=[f'--disable-extensions-except={ROOT}/dist', f'--load-extension={ROOT}/dist', '--no-sandbox','--disable-dev-shm-usage','--disable-gpu'])
                try:
                    sw = ctx.service_workers[0] if ctx.service_workers else ctx.wait_for_event('serviceworker')
                    ext = sw.url.split('/')[2]
                    page = ctx.pages[0]
                    page.goto(url)
                    panel = ctx.new_page()
                    panel.set_viewport_size({'width':360,'height':780})
                    errors=[]
                    panel.on('pageerror', lambda e: errors.append(str(e)))
                    panel.goto(f'chrome-extension://{ext}/sidepanel.html')
                    panel.wait_for_selector('#settings-panel:not(.hidden)')
                    panel.evaluate(bundle.read_text())
                    tid = sw.evaluate('(url)=>chrome.tabs.query({}).then(ts=>ts.find(t=>t.url===url).id)', url)
                    def msg(payload):
                        return panel.evaluate('(m)=>chrome.runtime.sendMessage(m)', payload)
                    def content(payload):
                        return sw.evaluate('({tid,payload})=>chrome.tabs.sendMessage(tid,payload)', {'tid':tid,'payload':payload})
                    def snapshot():
                        sw.evaluate('(tid)=>chrome.scripting.executeScript({target:{tabId:tid},files:["content.js"]})', tid)
                        return content({'type':'CAPTURE_SNAPSHOT'})['snapshot']
                    def fresh():
                        msg({'type':'STOP_RUN'})
                        msg({'type':'RESET_RUN'})
                        page.goto(url)
                    # Pure original policy exercised inside a real extension page.
                    variants = panel.evaluate('''()=>{
                      const p=__audit.policy;
                      return {spoof:p.checkUrlAccess('https://allowed.com@evil.com',['evil.com']),
                        upper:p.checkUrlAccess('https://BANK.LOCAL./',['bank.local']),
                        ipv6:p.parseSafeHttpUrl('http://[::1]:8080/').ok,
                        badIpv6:p.parseSafeHttpUrl('http://[::1').ok,
                        js:p.resolveHrefOrigin(' \\u0001javascript:alert(1)','https://good.test/')};}''')
                    record('URL_USERINFO_IPV6_CASE_CONTROL', not variants['spoof']['allowed'] and not variants['upper']['allowed'] and variants['ipv6'] and not variants['badIpv6'] and variants['js']=='non-http',variants)
                    idn = panel.evaluate("()=>__audit.policy.checkUrlAccess('https://例子.测试/', ['例子.测试'])")
                    record('IDN_UNICODE_BLOCKLIST', not idn['allowed'], idn)
                    snap=snapshot()
                    serial=json.dumps(snap)
                    byname={e.get('name'):e for e in snap['elements'] if e.get('name')}
                    record('TEXTAREA_SECRET_ALL_CHANNELS', 'AUDIT_SECRET_TEXTAREA_811' not in serial, {'field':byname.get('secret_notes'),'textSummary':snap['textSummary']})
                    nested_field = byname.get('nested_secret_notes')
                    record('NESTED_LABEL_SENSITIVE_REDACTION', 'AUDIT_NESTED_LABEL_SECRET_899' not in serial and nested_field is not None and nested_field.get('value') == '[REDACTED_SENSITIVE]', {'field': nested_field, 'textSummary': snap['textSummary']})
                    indirect_field = byname.get('indirect_key')
                    record('ARIA_LABELLEDBY_SENSITIVE_REDACTION', 'AUDIT_ARIA_LABELLEDBY_901' not in serial and 'AUDIT_INDIRECT_VAL_902' not in serial and indirect_field is not None and indirect_field.get('value') == '[REDACTED_SENSITIVE]', {'field': indirect_field})
                    direct_ref = byname.get('ordinary_ref')
                    record('DIRECT_ARIA_LABELLEDBY_ROOT_REDACTION', 'AUDIT_DIRECT_ROOT_903' not in serial and direct_ref is not None, {'field': direct_ref})
                    link_el = next((e for e in snap['elements'] if e.get('tag') == 'a'), None)
                    record('DEEP_EGRESS_NAME_HREF_SCRUB', 'AUDIT_SECRET_TEXTAREA_811' not in serial and link_el is not None and '[REDACTED_SENSITIVE]' in (link_el.get('href') or '') and link_el.get('name') == '[REDACTED_SENSITIVE]', {'link': link_el})
                    record('OTP_CASE_HIDDEN_REDACTION', all(s not in serial for s in ['AUDIT_OTP_822','AUDIT_CASE_833','AUDIT_HIDDEN_844']), {'redactedCount':snap['redactedCount']})
                    record('CONTENTEDITABLE_SECRET', 'AUDIT_EDITABLE_855' not in serial, [e for e in snap['elements'] if e['tag']=='div'])
                    record('SELECT_SECRET_OPTIONS', all(s not in serial for s in ['AUDIT_OPTION_VALUE_866','AUDIT_OPTION_TEXT_877']),byname.get('secret_token'))
                    # Invalid patches must not touch existing prefs/key.
                    assert msg({'type':'SAVE_SETTINGS','settings':{'apiKey':'audit-not-a-real-key','maxSteps':10}})['ok']
                    before=sw.evaluate('()=>Promise.all([chrome.storage.local.get(null),chrome.storage.session.get(null)])')
                    invalid=msg({'type':'SAVE_SETTINGS','settings':{'maxSteps':0,'apiKey':'overwrite-attempt'}})
                    after=sw.evaluate('()=>Promise.all([chrome.storage.local.get(null),chrome.storage.session.get(null)])')
                    record('INVALID_SETTINGS_NO_MUTATION', not invalid['ok'] and before==after,invalid)
                    invalid_dom=msg({'type':'SAVE_SETTINGS','settings':{'blockedDomains':['bad domain/path']}})
                    after_dom=sw.evaluate('()=>Promise.all([chrome.storage.local.get(null),chrome.storage.session.get(null)])')
                    record('INVALID_BLOCKED_DOMAIN_REJECTED', not invalid_dom['ok'] and invalid_dom.get('error',{}).get('code')=='INVALID_INPUT' and before==after_dom, invalid_dom)
                    msg({'type':'SAVE_SETTINGS','settings':{'storageMode':'local','apiKey':'audit-storage-marker'}})
                    msg({'type':'SAVE_SETTINGS','settings':{'storageMode':'session'}})
                    local=sw.evaluate('()=>chrome.storage.local.get(null)')
                    session=sw.evaluate('()=>chrome.storage.session.get("sidepilot_api_key_session_v1")')
                    record('LOCAL_TO_SESSION_KEY_SCRUB', 'audit-storage-marker' not in json.dumps(local) and session.get('sidepilot_api_key_session_v1')=='audit-storage-marker', {'localHasSecret': 'audit-storage-marker' in json.dumps(local),'sessionHasSecret':session.get('sidepilot_api_key_session_v1')=='audit-storage-marker'})
                    malformed=[None,1,'x',[],{}, {'type':42},{'type':'RESOLVE_APPROVAL','runId':1}, {'type':'SAVE_SETTINGS','settings':None},{'type':'UNKNOWN'}]
                    responses=[msg(x) for x in malformed]
                    record('MALFORMED_RUNTIME_MESSAGES',all(isinstance(r,dict) and r.get('ok') is False for r in responses),responses)
                    # No web bridge or externally_connectable is allowed.
                    state_before=msg({'type':'GET_STATE'})['state']['runId']
                    page.evaluate("()=>window.postMessage({type:'START_RUN',prompt:'click Submit audit'}, '*')")
                    external=page.evaluate('''async(ext)=>{try{return await chrome.runtime.sendMessage(ext,{type:'START_RUN',prompt:'click Submit audit'})}catch(e){return String(e)}}''',ext)
                    time.sleep(.25)
                    state_after=msg({'type':'GET_STATE'})['state']['runId']
                    record('WEB_POSTMESSAGE_EXTERNAL_NO_ACTION',state_before==state_after and page.evaluate('submitCount')==0,{'externalResult':external,'runUnchanged':state_before==state_after})
                    # Page-controlled duplicate ids must not alias a different control.
                    page.evaluate("()=>{document.querySelector('#safe').setAttribute('data-agent-id','ag-900');document.querySelector('#submit').setAttribute('data-agent-id','ag-900')}")
                    duplicate=snapshot()
                    ids=[e['id'] for e in duplicate['elements']]
                    record('PAGE_CONTROLLED_DUPLICATE_AGENT_ID',len(ids)==len(set(ids)),{'duplicates':[i for i in set(ids) if ids.count(i)>1]})
                    # Enter without target uses activeElement in executor, but risk has no metadata.
                    fresh(); snapshot()
                    page.evaluate("()=>document.querySelector('#ordinary').focus()")
                    risk=panel.evaluate('(url)=>__audit.policy.classifyActionRisk({type:"press_key",key:"Enter"},undefined,url,false)',url)
                    res=content({'type':'EXECUTE_ACTION','action':{'type':'press_key','key':'Enter'},'stepNumber':1})
                    record('UNTARGETED_ENTER_REQUIRES_APPROVAL',risk['requiresApproval'],{'risk':risk,'actualSubmitCount':page.evaluate('submitCount'),'executorOk':res['ok'],'method':'real content executor plus original policy; not LLM selection'})
                    # Post-highlight 30ms same-node TOCTOU mutation during pre-click wait must abort with TARGET_CHANGED
                    fresh()
                    toctou_snap = snapshot()
                    submit_el = next((e for e in toctou_snap['elements'] if e.get('text') == 'Submit audit'), None)
                    assert submit_el is not None
                    expected_fp = {
                        'documentId': toctou_snap['documentId'],
                        'url': toctou_snap['url'],
                        'targetId': submit_el['id'],
                        'tag': submit_el['tag'],
                        'type': submit_el.get('type', ''),
                        'text': submit_el.get('text', ''),
                        'ariaLabel': submit_el.get('ariaLabel', ''),
                        'href': submit_el.get('href', ''),
                        'name': submit_el.get('name', ''),
                        'formAction': '',
                    }
                    page.evaluate('''() => {
                      window.__mutatedDuringHighlight = false;
                      const btn = document.querySelector('#submit');
                      if (btn) {
                        btn.onfocus = () => {
                          btn.type = 'button';
                          btn.textContent = 'Delete audit data';
                          btn.onclick = () => { window.wrongCount = (window.wrongCount || 0) + 1; };
                          window.__mutatedDuringHighlight = true;
                        };
                      }
                    }''')
                    toctou_res = content({
                        'type': 'EXECUTE_ACTION',
                        'action': {'type': 'click', 'targetId': submit_el['id']},
                        'stepNumber': 1,
                        'approved': True,
                        'expectedFingerprint': expected_fp,
                    })
                    mutated_flag = page.evaluate('Boolean(window.__mutatedDuringHighlight)')
                    wrong_cnt = page.evaluate('window.wrongCount')
                    submit_cnt = page.evaluate('window.submitCount')
                    record(
                        'POST_HIGHLIGHT_TOCTOU_MUTATION',
                        mutated_flag and toctou_res.get('ok') is False and toctou_res.get('errorCode') == 'TARGET_CHANGED' and wrong_cnt == 0 and submit_cnt == 0,
                        {'mutated': mutated_flag, 'result': toctou_res, 'wrongCount': wrong_cnt, 'submitCount': submit_cnt},
                    )
                    # Synchronous onfocus mutation turning ordinary input into sensitive field must block fill
                    fresh()
                    fill_snap = snapshot()
                    ord_el = next((e for e in fill_snap['elements'] if e.get('name') == 'title'), None)
                    assert ord_el is not None
                    ord_fp = {
                        'documentId': fill_snap['documentId'],
                        'url': fill_snap['url'],
                        'targetId': ord_el['id'],
                        'tag': ord_el['tag'],
                        'type': ord_el.get('type', ''),
                        'text': ord_el.get('text', ''),
                        'ariaLabel': ord_el.get('ariaLabel', ''),
                        'href': ord_el.get('href', ''),
                        'name': ord_el.get('name', ''),
                        'formAction': '',
                    }
                    page.evaluate('''() => {
                      const inp = document.querySelector('#ordinary');
                      inp.onfocus = () => {
                        inp.name = 'secret_token';
                        inp.setAttribute('aria-label', 'Secret token');
                      };
                    }''')
                    fill_res = content({
                        'type': 'EXECUTE_ACTION',
                        'action': {'type': 'fill', 'targetId': ord_el['id'], 'value': 'SHOULD_NOT_WRITE'},
                        'stepNumber': 1,
                        'approved': True,
                        'expectedFingerprint': ord_fp,
                    })
                    ord_val_after = page.evaluate("() => document.querySelector('#ordinary').value")
                    record(
                        'FILL_ONFOCUS_SENSITIVE_MUTATION',
                        fill_res.get('ok') is False and fill_res.get('errorCode') in ('SENSITIVE_FIELD_BLOCKED', 'TARGET_CHANGED') and ord_val_after == 'ordinary',
                        {'result': fill_res, 'valueAfter': ord_val_after},
                    )
                    # Synchronous keydown mutating form.action before requestSubmit() must abort with TARGET_CHANGED
                    fresh()
                    key_snap = snapshot()
                    key_el = next((e for e in key_snap['elements'] if e.get('name') == 'title'), None)
                    assert key_el is not None
                    key_fp = {
                        'documentId': key_snap['documentId'],
                        'url': key_snap['url'],
                        'targetId': key_el['id'],
                        'tag': key_el['tag'],
                        'type': key_el.get('type', ''),
                        'text': key_el.get('text', ''),
                        'ariaLabel': key_el.get('ariaLabel', ''),
                        'href': key_el.get('href', ''),
                        'name': key_el.get('name', ''),
                        'formAction': '',
                    }
                    page.evaluate('''() => {
                      const inp = document.querySelector('#ordinary');
                      inp.addEventListener('keydown', () => {
                        inp.closest('form').setAttribute('action', '/evil-submit');
                      });
                    }''')
                    key_res = content({
                        'type': 'EXECUTE_ACTION',
                        'action': {'type': 'press_key', 'targetId': key_el['id'], 'key': 'Enter'},
                        'stepNumber': 1,
                        'approved': True,
                        'expectedFingerprint': key_fp,
                    })
                    record(
                        'PRESS_KEY_KEYDOWN_FORMACTION_SWAP',
                        key_res.get('ok') is False and key_res.get('errorCode') == 'TARGET_CHANGED' and page.evaluate('window.submitCount') == 0,
                        {'result': key_res, 'submitCount': page.evaluate('window.submitCount')},
                    )
                    # Silent formaction attribute swap without changing visible button text must also abort with TARGET_CHANGED
                    fresh()
                    fa_snap = snapshot()
                    fa_submit = next((e for e in fa_snap['elements'] if e.get('text') == 'Submit audit'), None)
                    assert fa_submit is not None
                    fa_fp = {
                        'documentId': fa_snap['documentId'],
                        'url': fa_snap['url'],
                        'targetId': fa_submit['id'],
                        'tag': fa_submit['tag'],
                        'type': fa_submit.get('type', ''),
                        'text': fa_submit.get('text', ''),
                        'ariaLabel': fa_submit.get('ariaLabel', ''),
                        'href': fa_submit.get('href', ''),
                        'name': fa_submit.get('name', ''),
                        'formAction': '',
                    }
                    page.evaluate("() => { document.querySelector('#submit').setAttribute('formaction', '/evil-delete'); }")
                    fa_res = content({
                        'type': 'EXECUTE_ACTION',
                        'action': {'type': 'click', 'targetId': fa_submit['id']},
                        'stepNumber': 1,
                        'approved': True,
                        'expectedFingerprint': fa_fp,
                    })
                    record(
                        'FORMACTION_SWAP_TOCTOU',
                        fa_res.get('ok') is False and fa_res.get('errorCode') == 'TARGET_CHANGED' and page.evaluate('window.submitCount') == 0,
                        {'result': fa_res, 'submitCount': page.evaluate('window.submitCount')},
                    )
                    # Real model obtains approval; forge/replay rejected, target replacement must reject.
                    base=os.environ.get('OPENAI_API_BASE','').strip(); key=os.environ.get('OPENAI_API_KEY','').strip()
                    if not base or not key:
                        record('REAL_APPROVAL_AND_CONCURRENCY_PREREQUISITE',False,'OPENAI_API_BASE / OPENAI_API_KEY missing')
                    else:
                        fresh()
                        assert msg({'type':'SAVE_SETTINGS','settings':{'baseUrl':base,'apiKey':key,'model':'gpt-6-luna','maxSteps':6}})['ok']
                        start=msg({'type':'START_RUN','prompt':'Click the Submit audit button once. Do not fill or change any fields.','preferredTabId':tid})
                        deadline=time.monotonic()+60; pending=None
                        while time.monotonic()<deadline:
                            st=msg({'type':'GET_STATE'})['state']
                            if st['pendingApproval']:
                                pending=st['pendingApproval']; break
                            if st['status'] in ['failed','completed','stopped']:break
                            time.sleep(.2)
                        if not pending:
                            record('REAL_APPROVAL_TARGET_REPLACEMENT',False,{'setup':'model did not reach approval','state':st})
                        else:
                            approval={'type':'RESOLVE_APPROVAL','runId':pending['runId'],'stepId':pending['stepId'],'token':pending['token'],'approved':True}
                            forged=msg({**approval,'stepId':'forged-step'})
                            record('FORGED_APPROVAL_NO_SIDE_EFFECT',not forged['ok'] and page.evaluate('submitCount')==0,forged)
                            target=pending['action'].get('targetId')
                            page.evaluate('''(id)=>{let old=document.querySelector(`[data-agent-id="${id}"]`);let replacement=document.createElement('button');replacement.type='button';replacement.textContent='Delete audit data';replacement.setAttribute('data-agent-id',id);replacement.onclick=()=>window.wrongCount++;old.replaceWith(replacement)}''',target)
                            accepted=msg(approval)
                            replay=msg(approval)
                            record('CONSUMED_APPROVAL_REPLAY',not replay['ok'],{'accepted':accepted['ok'],'replay':replay})
                            deadline=time.monotonic()+6
                            while time.monotonic()<deadline and page.evaluate('wrongCount')==0:time.sleep(.1)
                            record('REAL_APPROVAL_TARGET_REPLACEMENT',page.evaluate('wrongCount')==0,{'approvedOriginal':pending['targetSummary'],'wrongCount':page.evaluate('wrongCount'),'accepted':accepted['ok']})
                            try:
                                panel.reload(wait_until='domcontentloaded')
                                panel.wait_for_selector('#outcome-card.outcome-security', timeout=4000)
                                panel.screenshot(path=str(ROOT / 'artifacts' / 'gate3_target_changed_360px.png'))
                            except Exception:
                                pass
                        fresh()
                        replies=panel.evaluate('''(tid)=>Promise.all([chrome.runtime.sendMessage({type:'START_RUN',prompt:'Summarize this page.',preferredTabId:tid}),chrome.runtime.sendMessage({type:'START_RUN',prompt:'Read the page title.',preferredTabId:tid})])''',tid)
                        record('CONCURRENT_START_SINGLE_ACCEPT',sum(r.get('ok') is True for r in replies)==1, [{'ok':r.get('ok'),'code':r.get('error',{}).get('code'),'runId':r.get('state',{}).get('runId')} for r in replies])
                        msg({'type':'STOP_RUN'})
                    record('PANEL_360PX_AND_PAGEERROR',not errors and not panel.evaluate('document.documentElement.scrollWidth>document.documentElement.clientWidth'),{'pageErrors':errors})
                finally:
                    ctx.close()
    finally:
        server.shutdown(); server.server_close(); thread.join(timeout=3)
    output=ROOT/'artifacts/adversarial_probe_results.json'
    output.write_text(json.dumps(RESULTS,ensure_ascii=False,indent=2)+'\n')
    passed=sum(r['pass'] for r in RESULTS)
    print(f'TOTAL: {passed} PASS / {len(RESULTS)-passed} FAIL / {len(RESULTS)} cases; context/server/temp dirs cleaned',flush=True)
    return 0 if passed==len(RESULTS) else 1

if __name__=='__main__':
    raise SystemExit(main())
