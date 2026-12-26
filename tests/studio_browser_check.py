"""Optional actual-browser regression suite. Run with installed Playwright/Chromium.
No live provider, microphone, system authorization, or network.
"""
import io
import os
from pathlib import Path
from playwright.sync_api import sync_playwright
from PIL import Image

ROOT=Path(__file__).resolve().parents[1]
OUT=Path(os.environ.get("NOVA_TEST_ARTIFACTS","/tmp/nova-studio-tests"))
OUT.mkdir(parents=True,exist_ok=True)
CHROMIUM=os.environ.get("NOVA_TEST_CHROMIUM",str(Path.home()/"Library/Caches/ms-playwright/chromium-1117/chrome-mac/Chromium.app/Contents/MacOS/Chromium"))
count=0
def check(condition,label):
    global count
    assert condition,label
    count+=1
    print("PASS:",label,flush=True)

def setstate(page,**values):
    page.evaluate("(values)=>window.novaReceive(values)",values)

def last(page):
    return page.evaluate("window.__bridgeMessages.at(-1)")

with sync_playwright() as p:
    browser=p.chromium.launch(executable_path=CHROMIUM,headless=True,args=["--no-sandbox"])
    page=browser.new_page(viewport={"width":985,"height":690},device_scale_factor=1,reduced_motion="no-preference")
    page.route("http**/*",lambda route:route.abort())
    errors=[]
    page.on("pageerror",lambda e: errors.append(str(e)))
    page.add_init_script("window.__bridgeMessages=[];window.webkit={messageHandlers:{nova:{postMessage:(m)=>window.__bridgeMessages.push(m)}}};")
    page.goto((ROOT/"nova_studio.html").as_uri())
    mic=page.locator("#wake"); send=page.locator("#send"); field=page.locator("#input")
    check(last(page)["type"]=="ready" and mic.is_disabled(),"startup handshake and disabled microphone before ready")
    setstate(page,type="state",phase="idle",ready=True,voice=True,dictation_mode="native",busy=False,notice="")
    check(mic.is_enabled() and mic.locator(".mic-symbol").is_visible(),"microphone icon enabled in composer")
    field.fill("Черновик")
    mic.click()
    check(last(page)["type"]=="wake" and send.is_disabled() and page.locator("#recording-caption").is_visible(),"native start locks send and shows preparation")
    setstate(page,type="state",phase="listening",notice="Говорите")
    check(mic.locator(".stop-symbol").is_visible() and mic.get_attribute("aria-pressed")=="true","listening feedback and stop icon")
    mic.click()
    check(last(page)["type"]=="wake" and mic.is_disabled(),"native stop sends finish and avoids repeated requests")
    setstate(page,type="speech_end",text="добавленная речь",notice="Проверьте текст")
    check(field.input_value()=="Черновик добавленная речь" and send.is_enabled(),"transcription appends to editable draft")
    check(not any(m["type"]=="send" for m in page.evaluate("window.__bridgeMessages")),"transcription never auto-sends")
    send.click()
    check(last(page)=={"type":"send","text":"Черновик добавленная речь"},"explicit send dispatches correct text")
    setstate(page,type="state",phase="idle",busy=False,notice="")
    setstate(page,type="state",phase="idle",ready=True,voice=True,dictation_mode="helper",notice="")
    mic.click(); setstate(page,type="state",phase="listening")
    mic.click()
    check(last(page)["type"]=="cancel_voice","signed helper stop uses cancellation rather than falsely promising completion")
    setstate(page,type="speech_end",notice="Диктовка отменена")
    check(mic.is_enabled() and not page.locator("#recording-caption").is_visible(),"cancel returns to idle")
    setstate(page,type="state",phase="idle",ready=True,voice=False,dictation_mode="system",notice="")
    mic.click()
    check(last(page)["type"]=="system_dictation" and field.evaluate("(el)=>document.activeElement===el"),"system fallback dispatches focused text-field action")
    setstate(page,type="system_dictation_result",notice="Диктовка macOS не запустилась.")
    check(mic.is_enabled() and "не запустилась" in page.locator("#notice").inner_text(),"fallback failure is recoverable and honest")
    setstate(page,type="state",phase="idle",ready=True,voice=True,dictation_mode="native",notice="")
    mic.click();setstate(page,type="state",phase="error",ready=False,retry=True,retry_visible=True,notice="Ошибка")
    check(mic.is_disabled() and page.locator("#retry").is_enabled() and not page.locator("#recording-caption").is_visible(),"worker failure clears capture, enables retry")
    page.locator("#retry").click()
    check(last(page)["type"]=="retry","retry works after voice failure")
    setstate(page,type="state",phase="idle",ready=True,voice=False,dictation_mode="system",retry_visible=False,notice="")
    field.fill("")
    # Animation verified by actual pixels, not presence of an animation function.
    get=lambda:page.locator("#orb").evaluate("(el)=>el.toDataURL()")
    page.wait_for_timeout(150);a=get();page.wait_for_timeout(300);b=get()
    check(a!=b,"sphere pixels change over time")
    page.locator("#motion").click();page.wait_for_timeout(140);a=get();page.wait_for_timeout(260);b=get()
    check(a==b,"pause stops animation")
    page.locator("#motion").click();page.wait_for_timeout(180);a=get();page.wait_for_timeout(260);b=get()
    check(a!=b,"resume restarts sphere movement")
    # Render proof with same actual HTML.
    page.screenshot(path=str(OUT/"NOVA-Voice-Composer.png"))
    frames=[]
    for i in range(18):
        raw=page.locator(".orb-stage").screenshot()
        frames.append(Image.open(io.BytesIO(raw)).convert("RGB"))
        page.wait_for_timeout(85)
    frames[0].save(OUT/"NOVA-Sphere.gif",save_all=True,append_images=frames[1:],duration=110,loop=0)
    setstate(page,type="state",phase="idle",ready=True,voice=True,dictation_mode="native",notice="")
    mic.click();setstate(page,type="state",phase="listening",notice="Говорите")
    page.screenshot(path=str(OUT/"NOVA-Recording-State.png"))
    setstate(page,type="speech_end",notice="")
    for width,height in [(390,430),(860,570),(1280,800)]:
        page.set_viewport_size({"width":width,"height":height})
        check(page.evaluate("document.documentElement.scrollWidth <= innerWidth") and mic.is_visible() and send.is_visible() and field.is_visible(),f"composer and microphone fit {width}×{height}")
        for el in [mic,send]:
            box=el.bounding_box()
            assert box and 0<=box["x"] and box["x"]+box["width"]<=width and 0<=box["y"] and box["y"]+box["height"]<=height,box
    page.emulate_media(reduced_motion="reduce");page.wait_for_timeout(150);a=get();page.wait_for_timeout(260);b=get()
    check(a==b,"system reduced-motion preference respected")
    page.set_viewport_size({"width":985,"height":690})
    page.emulate_media(reduced_motion="no-preference")
    setstate(page,type="state",phase="idle",ready=True,voice=True,dictation_mode="native",busy=False,notice="")
    setstate(page,type="provider",confirmed=True,provider="groq",model="llama-test",label="Модель из ответа API",route=["gemini","groq"],choices=[{"id":"gemini","cooldown":91},{"id":"groq","cooldown":0}])
    check("groq · llama-test" in page.locator("#provider-status").inner_text(),"provider status displays only confirmed API metadata")
    page.locator(".model-route summary").click();check("gemini → groq" in page.locator("#provider-route").inner_text() and "пауза 2 мин" in page.locator("#provider-route").inner_text(),"provider route and cooldown reflect supplied runtime observation")
    page.screenshot(path=str(OUT/"NOVA-Model-Route-Test.png"))
    page.locator(".model-route summary").click()
    setstate(page,type="provider",confirmed=False,label="Модель не подтверждена")
    check("Модель не подтверждена" in page.locator("#provider-status").inner_text(),"unconfirmed provider state clears stale model")
    setstate(page,type="playback",state="speaking")
    check(page.locator("#stop-speech").is_visible(),"stop-speech control visible during playback")
    page.locator("#stop-speech").click();check(last(page)["type"]=="stop_speech","stop speech is a real bridge action")
    setstate(page,type="playback",state="idle")
    mic.click();setstate(page,type="state",phase="listening")
    setstate(page,type="mic_level",level=.6);check(page.locator("#orb").get_attribute("data-audio-level")=="0.6","measured native level feeds sphere")
    setstate(page,type="speech_end",notice="")
    check(page.locator("#orb").get_attribute("data-audio-level")=="0","speech end clears meter")
    setstate(page,type="state",phase="idle",ready=True,voice=False,dictation_mode="system",busy=False)
    setstate(page,type="mic_level",level=.99);check(page.locator("#orb").get_attribute("data-audio-level")=="0","system dictation does not invent an audio level")
    page.locator("#archive").click();check(last(page)=={"type":"archive_list","query":""},"history opens through bridge")
    aid="a"*32
    setstate(page,type="archive_list",available=True,items=[{"id":aid,"title":"Проект NOVA","at":1798280000,"count":2}])
    check(page.locator(".archive-row").count()==1,"archive list rendered")
    page.locator("#archive-query").fill("NOVA");page.locator("#archive-search").click();check(last(page)=={"type":"archive_list","query":"NOVA"},"history search requests actual archive")
    page.locator(".archive-row").click();check(last(page)=={"type":"archive_open","id":aid},"archive open dispatches exact id")
    setstate(page,type="archive_messages",id=aid,messages=[{"role":"user","text":"Как работает NOVA?"},{"role":"nova_ai","text":"<b>Тест</b>"}])
    check(page.locator("#archive-detail").is_visible() and "<b>Тест</b>" in page.locator("#archive-detail").inner_text(),"archived messages safely rendered as text")
    page.screenshot(path=str(OUT/"NOVA-Chat-Archive.png"))
    page.locator("#archive-back").click();page.screenshot(path=str(OUT/"NOVA-History-Search.png"))
    page.locator("#archive-close").click();field.fill("Черновик");page.locator("#new-chat").click();check(field.input_value()=="Черновик" and last(page)["type"]!="archive_new","new chat preserves unsent draft")
    field.fill("");setstate(page,type="message",role="user",text="Тестовая реплика");page.locator("#new-chat").click();check(last(page)["type"]=="archive_new" and page.locator("#log article").count()==1,"new chat waits for worker confirmation")
    setstate(page,type="archive_new",notice="Новый диалог");check(page.locator("#log article").count()==0,"confirmed new chat clears visible transcript")
    setstate(page,type="provider",confirmed=True,provider="groq",model="llama-test",choices=[{"id":"groq","cooldown":0},{"id":"gemini","cooldown":0}])
    page.locator("#dialogue-mode").select_option("dialogue");check(page.locator("#dialogue-provider").is_visible() and not page.locator("#starter").is_visible(),"text-only chat mode displays model selector, hides local quick commands")
    page.locator("#dialogue-provider").select_option("groq");field.fill("Проверка потока");send.click();req=last(page);sid=req["id"]
    check(req["type"]=="dialogue_send" and req["provider"]=="groq" and req["text"]=="Проверка потока","explicit text-only stream request through bridge")
    setstate(page,type="message",role="user",text="Проверка потока");setstate(page,type="stream_start",id=sid);setstate(page,type="stream_delta",id="stale",text="НЕ ПОКАЗЫВАТЬ")
    setstate(page,type="stream_delta",id=sid,text="Начало ");check("Начало " in page.locator("#log article").last.inner_text()+' ',"first real chunk immediately visible")
    setstate(page,type="stream_delta",id=sid,text="ответа");check("Начало ответа" in page.locator("#log").inner_text() and "НЕ ПОКАЗЫВАТЬ" not in page.locator("#log").inner_text(),"SSE chunks rendered, stale events ignored")
    page.screenshot(path=str(OUT/"NOVA-Streaming-Test.png"))
    page.locator("#stop-stream").click();check(last(page)=={"type":"dialogue_stop","id":sid} and page.locator("#stop-stream").is_disabled(),"stop sends scoped cancellation, prevents duplicates")
    setstate(page,type="stream_end",id=sid,ok=False,text="Начало ответа",notice="Ответ остановлен.");setstate(page,type="state",phase="idle",busy=False,ready=True)
    check(page.locator(".stream-status").is_visible() and not page.locator("#stop-stream").is_visible(),"cancelled stream marked incomplete")
    setstate(page,type="dialogue_last",provider="groq",retry=True);check(page.locator("#dialogue-repeat").is_disabled(),"repeat same provider prohibited")
    page.locator("#dialogue-provider").select_option("gemini");page.locator("#dialogue-repeat").click();req=last(page);check(req["type"]=="dialogue_retry" and req["provider"]=="gemini" and "text" not in req,"retry requests only prior text-only dialogue on alternate provider")
    setstate(page,type="stream_end",id=req["id"],ok=True,text="Альтернативный ответ");setstate(page,type="state",phase="idle",busy=False,ready=True)
    field.fill("Чувствительный черновик");send.click();setstate(page,type="error",text="Локальный запрос");check(field.input_value()=="Чувствительный черновик","rejected stream restores draft before API starts")
    check(not errors,"no JavaScript exceptions")
    browser.close()
print(f"{count} browser checks passed",flush=True)
