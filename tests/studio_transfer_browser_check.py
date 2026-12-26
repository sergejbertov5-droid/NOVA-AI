"""Actual HTML Chromium using synthetic private bridge. No file IO, API, clipboard."""
import os
from pathlib import Path
from playwright.sync_api import sync_playwright
ROOT=Path(__file__).resolve().parents[1]
OUT=Path(os.environ['NOVA_TEST_ARTIFACTS']);OUT.mkdir(parents=True,exist_ok=True)
with sync_playwright() as p:
    browser=p.chromium.launch(executable_path=str(Path.home()/"Library/Caches/ms-playwright/chromium-1117/chrome-mac/Chromium.app/Contents/MacOS/Chromium"),headless=True,args=["--no-sandbox"])
    page=browser.new_page(viewport={"width":985,"height":690},device_scale_factor=1)
    page.route("http**/*",lambda route:route.abort())
    errors=[];page.on("pageerror",lambda e: errors.append(str(e)))
    page.add_init_script("window.messages=[];window.webkit={messageHandlers:{nova:{postMessage:m=>messages.push(m)}}}")
    page.goto((ROOT/"nova_studio.html").as_uri())
    def send(m):page.evaluate("(m)=>novaReceive(m)",m)
    def last():return page.evaluate("messages.at(-1)")
    send({'type':'state','ready':True,'phase':'idle'})
    page.locator('#transfer').click()
    assert page.locator('#transfer-prefs').is_checked()
    assert not page.locator('#transfer-history').is_checked() and not page.locator('#transfer-memory').is_checked()
    page.locator('#transfer-history').check();page.locator('#transfer-export-preview').click()
    assert last()=={'type':'transfer_export_prepare','groups':['preferences','history']}
    send({'type':'transfer_preview','mode':'export','token':'a'*32,'groups':{'preferences':1,'history':3}})
    assert page.locator('#transfer-preview').is_visible()
    page.screenshot(path=str(OUT/'NOVA-Transfer.png'))
    page.locator('#transfer-confirm').click();assert last()=={'type':'transfer_export','token':'a'*32}
    send({'type':'transfer_notice','notice':'Синтетический файл готов.'})
    page.locator('#transfer-import-choose').click();assert last()['type']=='transfer_import_choose'
    send({'type':'transfer_preview','mode':'import','token':'b'*32,'groups':{'preferences':1,'memory':2}})
    assert page.locator('#transfer-review-groups input:checked').count()==0
    page.locator('#transfer-review-groups input[value="memory"]').check()
    page.locator('#transfer-confirm').click();assert last()=={'type':'transfer_import_commit','token':'b'*32,'groups':['memory']}
    send({'type':'transfer_result','results':{'memory':'Добавлено фактов: 2.'}})
    assert 'Добавлено' in page.locator('#transfer-result').inner_text()
    page.locator('#workspace-developer').click();page.locator('#developer-project').click();assert last()['type']=='developer_project'
    send({'type':'developer_project','name':'Example Project','command':"cd -- '/synthetic/Example Project' && claude --permission-mode default"})
    page.locator('#developer-copy').click();assert last()['type']=='developer_copy'
    page.locator('#developer-source').click();assert last()['type']=='developer_source'
    send({'type':'developer_source','name':'sample.py','size':768})
    page.locator('#developer-prompt').fill('Review the example for readability')
    page.locator('#developer-prepare').click();assert last()=={'type':'developer_prepare','prompt':'Review the example for readability'}
    send({'type':'developer_preview','token':'c'*32,'name':'sample.py','size':768})
    assert page.locator('#developer-preview').is_visible()
    page.locator('#developer-confirm').scroll_into_view_if_needed()
    page.screenshot(path=str(OUT/'NOVA-Claude-Review.png'))
    page.locator('#developer-confirm').click();assert last()=={'type':'developer_confirm','token':'c'*32}
    send({'type':'developer_state','token':'c'*32,'state':'running'})
    page.locator('#developer-cancel').click();assert last()=={'type':'developer_cancel','token':'c'*32}
    send({'type':'developer_result','token':'c'*32,'ok':False,'text':'Синтетическая отмена.'})
    assert 'отмена' in page.locator('#developer-result').inner_text()
    page.locator('#workspace-close').click()
    page.set_viewport_size({'width':390,'height':430});page.locator('#workspace-mobile').click();page.locator('#workspace-transfer').click()
    assert page.locator('#transfer-panel').is_visible()
    assert not errors,errors
    browser.close();print('PASS transfer/developer browser: groups opt-in, previews, export/import exact token, manual command, explicit review/cancel, mobile, no JS exceptions')
