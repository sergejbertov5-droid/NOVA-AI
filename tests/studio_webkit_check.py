"""Isolated macOS WKWebView smoke check of the shipped HTML.
Does not start NOVA's real worker, open microphone, use provider APIs or change settings.
"""
import json
from pathlib import Path
from AppKit import (NSApplication, NSApplicationActivationPolicyRegular, NSWindow,
                    NSWindowStyleMaskTitled, NSBackingStoreBuffered, NSMenu, NSMenuItem,
                    NSEvent, NSEventTypeApplicationDefined)
from Foundation import NSObject, NSTimer, NSURL
from WebKit import WKWebView, WKWebViewConfiguration
from objc import python_method
from nova_studio import validate,is_studio_document,install_studio_menu,toggle_quick_access

root=Path(__file__).resolve().parents[1]
path=(root/"nova_studio.html").resolve()
app=NSApplication.sharedApplication()
app.setActivationPolicy_(NSApplicationActivationPolicyRegular)
install_studio_menu(app)
errors=[]; state={"ready":False,"dictation":False,"focus":False,"target":False,"send":False,"archive":False,"archive_open":False,"new_chat":False,"stop_speech":False,"dialogue_send":False,"dialogue_stop":False,"tasks":False,"memory_list":False,"memory_prepare":False,"memory_delete":False,"status_menu":False,"status_action":False,"diagnostics":False,"scoped_stop":False,"voice_resume":False,"attachment_choose":False,"attachment_submit":False,"preferences_get":False,"preferences_save":False,"settings_voice":False,"image_submit":False,"setup_get":False,"setup_model_test":False,"setup_complete":False,"local_prepare":False,"local_confirm":False,"transfer_export_preview":False,"transfer_export":False,"transfer_import_choose":False,"transfer_import_commit":False,"developer_project":False,"developer_copy":False,"developer_source":False,"developer_prepare":False,"developer_confirm":False,"developer_cancel":False}
def finish():
    win.orderOut_(None);app.stop_(None)
    e=NSEvent.otherEventWithType_location_modifierFlags_timestamp_windowNumber_context_subtype_data1_data2_(NSEventTypeApplicationDefined,(0,0),0,0,0,None,0,0,0)
    app.postEvent_atStart_(e,False)
class Handler(NSObject):
    def userContentController_didReceiveScriptMessage_(self,controller,message):
        if not message.frameInfo().isMainFrame() or not is_studio_document(message.frameInfo().request().URL(),path):
            errors.append("untrusted page");finish();return
        req=validate(message.body())
        if not req: 
            errors.append("invalid request");finish();return
        if req["type"]=="ready":
            state["ready"]=True
            view.evaluateJavaScript_completionHandler_("window.novaReceive({type:'state',phase:'idle',ready:true,voice:false,dictation_mode:'system',notice:''});document.getElementById('wake').click();",None)
        elif req["type"]=="system_dictation":
            state["dictation"]=True
            # This verifies the actual native responder; never dispatch the action.
            view.evaluateJavaScript_completionHandler_("document.activeElement.id === 'input'",self.focused)
        elif req["type"]=="send":
            state["send"]=req["text"]=="Тест"
            view.evaluateJavaScript_completionHandler_("window.novaReceive({type:'state',phase:'idle',ready:true,busy:false});document.getElementById('archive').click();",None)
        elif req["type"]=="archive_list":
            state["archive"]=req.get("query")==""
            view.evaluateJavaScript_completionHandler_("window.novaReceive({type:'archive_list',available:true,items:[{id:'a'.repeat(32),title:'Тест',at:1,count:2}]});document.querySelector('.archive-row').click();",None)
        elif req["type"]=="archive_open":
            state["archive_open"]=req.get("id")=="a"*32
            view.evaluateJavaScript_completionHandler_("window.novaReceive({type:'archive_messages',id:'a'.repeat(32),messages:[{role:'user',text:'Тест'}]});document.getElementById('archive-new').click();",None)
        elif req["type"]=="archive_new":
            state["new_chat"]=True
            view.evaluateJavaScript_completionHandler_("window.novaReceive({type:'archive_new',notice:'Изолированный тест'});window.novaReceive({type:'playback',state:'speaking'});document.getElementById('stop-speech').click();",None)
        elif req["type"]=="stop_speech" and req.get("id"):
            state["scoped_stop"]=req["id"]=="c"*32
            view.evaluateJavaScript_completionHandler_("window.novaReceive({type:'playback',state:'idle',id:'c'.repeat(32),can_resume:true});document.getElementById('voice-resume').click();",None)
        elif req["type"]=="stop_speech":
            state["stop_speech"]=True
            view.evaluateJavaScript_completionHandler_("window.novaReceive({type:'playback',state:'idle'});let m=document.getElementById('dialogue-mode');m.value='dialogue';m.dispatchEvent(new Event('change'));let f=document.getElementById('input');f.value='Текстовый тест';f.dispatchEvent(new Event('input'));document.getElementById('form').requestSubmit();",None)
        elif req["type"]=="dialogue_send":
            state["dialogue_send"]=req.get("text")=="Текстовый тест" and bool(req.get("id"))
            mode_id=json.dumps(req['id'])
            view.evaluateJavaScript_completionHandler_("window.novaReceive({type:'stream_start',id:"+mode_id+"});window.novaReceive({type:'stream_delta',id:"+mode_id+",text:'Тест'});document.getElementById('stop-stream').click();",None)
        elif req["type"]=="dialogue_stop":
            state["dialogue_stop"]=bool(req.get("id"))
            view.evaluateJavaScript_completionHandler_("window.novaReceive({type:'stream_end',id:"+json.dumps(req['id'])+",ok:false,text:'Тест'});window.novaReceive({type:'state',ready:true,phase:'idle',busy:false});document.getElementById('tasks').click();",None)
        elif req["type"]=="tasks_snapshot":
            state["tasks"]=True
            view.evaluateJavaScript_completionHandler_("window.novaReceive({type:'tasks_snapshot',available:true,pending:true,active:[{id:'t1',title:'Тест',state:'running',counts:{total:2,done:1,percent:50},elapsed:1}],history:[]});document.getElementById('workspace-memory').click();",None)
        elif req["type"]=="memory_list":
            state["memory_list"]=True
            view.evaluateJavaScript_completionHandler_("window.novaReceive({type:'memory_list',available:true,items:[{id:'a'.repeat(64),fact:'Тест',category:'general'}]});document.querySelector('.workspace-row button:last-child').click();",None)
        elif req["type"]=="memory_prepare":
            state["memory_prepare"]=req['id']=='a'*64
            view.evaluateJavaScript_completionHandler_("window.novaReceive({type:'memory_prepare',ok:true,id:'a'.repeat(64),token:'b'.repeat(32)});document.getElementById('memory-confirm-yes').click();",None)
        elif req["type"]=="memory_delete":
            state["memory_delete"]=req['id']=='a'*64 and req['token']=='b'*32
            self.toggleQuickAccess_(None)
            state["status_menu"]=self.status_item is not None and self.status_item.button().title()=='NOVA'
            self.status_item.button().performClick_(None)
            self.toggleQuickAccess_(None)
            view.evaluateJavaScript_completionHandler_("document.getElementById('workspace-diagnostics').click();",None)
        elif req["type"]=="diagnostics":
            state["diagnostics"]=True
            view.evaluateJavaScript_completionHandler_("window.novaReceive({type:'diagnostics',providers:[{id:'test',model:'Example',cooldown:0}],voice:{state:'idle'},recovery:true});document.getElementById('workspace-close').click();window.novaReceive({type:'playback',state:'synthesizing',id:'c'.repeat(32)});document.getElementById('stop-speech').click();",None)
        elif req["type"]=="voice_resume":
            state["voice_resume"]=req.get("id")=="c"*32
            view.evaluateJavaScript_completionHandler_("document.getElementById('attach').click();",None)
        elif req["type"]=="attachment_choose":
            state["attachment_choose"]=True
            view.evaluateJavaScript_completionHandler_("window.novaReceive({type:'attachment_selected',name:'example.txt',size:10,token:'d'.repeat(32)});window.novaReceive({type:'provider',confirmed:false,choices:[{id:'test',model:'Example',cooldown:0}]});let p=document.getElementById('dialogue-provider');p.value='test';p.dispatchEvent(new Event('change'));let q=document.getElementById('input');q.value='Тест файла';q.dispatchEvent(new Event('input'));document.getElementById('form').requestSubmit();",None)
        elif req["type"]=="attachment_submit" and req["token"]=="d"*32:
            state["attachment_submit"]=req["provider"]=="test" and "content" not in req and "path" not in req
            view.evaluateJavaScript_completionHandler_("window.novaReceive({type:'attachment_cleared'});window.novaReceive({type:'stream_end',id:"+json.dumps(req['id'])+",ok:true,text:'Тест'});window.novaReceive({type:'state',ready:true,phase:'idle',busy:false});document.getElementById('preferences').click();",None)
        elif req["type"]=="preferences_get":
            state["preferences_get"]=True
            view.evaluateJavaScript_completionHandler_("window.novaReceive({type:'preferences',available:true,values:{style:'expert',tone:'warm',archive:false,context:false}});document.getElementById('prefs-save').click();",None)
        elif req["type"]=="preferences_save":
            state["preferences_save"]=req["values"]=={"style":"expert","tone":"warm","archive":False,"context":False}
            view.evaluateJavaScript_completionHandler_("document.getElementById('prefs-voice').click();",None)
        elif req["type"]=="settings_voice":
            state["settings_voice"]=True
            view.evaluateJavaScript_completionHandler_("document.getElementById('workspace-close').click();window.novaReceive({type:'attachment_selected',kind:'image',name:'test.png',size:10,width:100,height:100,token:'e'.repeat(32)});window.novaReceive({type:'provider',confirmed:false,choices:[{id:'gemini',model:'gemini-3.8-flash',vision:true,cooldown:0}]});let p2=document.getElementById('dialogue-provider');p2.value='gemini';p2.dispatchEvent(new Event('change'));let q2=document.getElementById('input');q2.value='Тест изображения';q2.dispatchEvent(new Event('input'));document.getElementById('form').requestSubmit();",None)
        elif req["type"]=="attachment_submit":
            state["image_submit"]=req["token"]=="e"*32 and req["provider"]=="gemini" and "encoded" not in req
            view.evaluateJavaScript_completionHandler_("window.novaReceive({type:'attachment_cleared'});window.novaReceive({type:'stream_end',id:"+json.dumps(req['id'])+",ok:true,text:'Тест'});window.novaReceive({type:'state',ready:true,phase:'idle',busy:false});window.novaReceive({type:'setup_status',available:true,completed:false,providers:[{id:'test',model:'Synthetic',cooldown:0}],voice:{state:'idle'}});",None)
        elif req["type"]=="setup_get":
            state["setup_get"]=True
            view.evaluateJavaScript_completionHandler_("window.novaReceive({type:'setup_status',available:true,completed:false,providers:[{id:'test',model:'Synthetic',cooldown:0}],voice:{state:'idle'}});let modelTestSel=document.getElementById('setup-provider');modelTestSel.value='test';modelTestSel.dispatchEvent(new Event('change'));document.getElementById('setup-model-test').click();",None)
        elif req["type"]=="setup_model_test":
            state["setup_model_test"]=req["provider"]=="test"
            view.evaluateJavaScript_completionHandler_("window.novaReceive({type:'setup_model_result',ok:true,notice:'Synthetic'});document.getElementById('setup-complete').click();",None)
        elif req["type"]=="setup_complete":
            state["setup_complete"]=True
            view.evaluateJavaScript_completionHandler_("document.getElementById('local-actions').click();document.getElementById('action-work').click();",None)
        elif req["type"]=="local_prepare":
            state["local_prepare"]=req["scenario"]=="work"
            view.evaluateJavaScript_completionHandler_("window.novaReceive({type:'local_preview',token:'f'.repeat(32),title:'Тест',steps:['Открыть Finder']});document.getElementById('local-confirm').click();",None)
        elif req["type"]=="local_confirm":
            state["local_confirm"]=req["token"]=="f"*32
            view.evaluateJavaScript_completionHandler_("window.novaReceive({type:'local_state',token:'f'.repeat(32),state:'complete'});document.getElementById('workspace-transfer').click();document.getElementById('transfer-export-preview').click();",None)
        elif req["type"]=="transfer_export_prepare":
            state["transfer_export_preview"]=req["groups"]==["preferences"]
            view.evaluateJavaScript_completionHandler_("window.novaReceive({type:'transfer_preview',mode:'export',token:'a'.repeat(32),groups:{preferences:1}});document.getElementById('transfer-confirm').click();",None)
        elif req["type"]=="transfer_export":
            state["transfer_export"]=req["token"]=="a"*32
            view.evaluateJavaScript_completionHandler_("window.novaReceive({type:'transfer_notice',notice:'Synthetic'});document.getElementById('transfer-import-choose').click();",None)
        elif req["type"]=="transfer_import_choose":
            state["transfer_import_choose"]=True
            view.evaluateJavaScript_completionHandler_("window.novaReceive({type:'transfer_preview',mode:'import',token:'b'.repeat(32),groups:{memory:1}});document.querySelector('#transfer-review-groups input').checked=true;document.getElementById('transfer-confirm').click();",None)
        elif req["type"]=="transfer_import_commit":
            state["transfer_import_commit"]=req["token"]=="b"*32 and req["groups"]==["memory"]
            view.evaluateJavaScript_completionHandler_("window.novaReceive({type:'transfer_result',results:{memory:'Synthetic'}});document.getElementById('workspace-developer').click();document.getElementById('developer-project').click();",None)
        elif req["type"]=="developer_project":
            state["developer_project"]=True
            view.evaluateJavaScript_completionHandler_("window.novaReceive({type:'developer_project',name:'Example',command:'cd example'});document.getElementById('developer-copy').click();",None)
        elif req["type"]=="developer_copy":
            state["developer_copy"]=True
            view.evaluateJavaScript_completionHandler_("document.getElementById('developer-source').click();",None)
        elif req["type"]=="developer_source":
            state["developer_source"]=True
            view.evaluateJavaScript_completionHandler_("window.novaReceive({type:'developer_source',name:'example.py',size:10});let devPrompt=document.getElementById('developer-prompt');devPrompt.value='Review';devPrompt.dispatchEvent(new Event('input'));document.getElementById('developer-prepare').click();",None)
        elif req["type"]=="developer_prepare":
            state["developer_prepare"]=req["prompt"]=="Review"
            view.evaluateJavaScript_completionHandler_("window.novaReceive({type:'developer_preview',token:'c'.repeat(32),name:'example.py',size:10});document.getElementById('developer-confirm').click();",None)
        elif req["type"]=="developer_confirm":
            state["developer_confirm"]=req["token"]=="c"*32
            view.evaluateJavaScript_completionHandler_("window.novaReceive({type:'developer_state',token:'c'.repeat(32),state:'running'});document.getElementById('developer-cancel').click();",None)
        elif req["type"]=="developer_cancel":
            state["developer_cancel"]=req["token"]=="c"*32
            finish()
    status_item=None
    def toggleQuickAccess_(self,sender):
        self.status_item=toggle_quick_access(self,self.status_item)
    def showNova_(self,sender):
        state["status_action"]=True
    @python_method
    def focused(self,result,error):
        state["focus"]=bool(result) and error is None
        state["target"]=app.targetForAction_("startDictation:") is not None
        view.evaluateJavaScript_completionHandler_(
             "window.novaReceive({type:'system_dictation_result',notice:'Изолированный тест: микрофон не запускался'});const field=document.getElementById('input');field.value='Тест';field.dispatchEvent(new Event('input'));document.getElementById('form').requestSubmit();",None)
    def timeout_(self,timer):
        errors.append("timeout");finish()
h=Handler.alloc().init()
install_studio_menu(app,h)
config=WKWebViewConfiguration.alloc().init()
config.userContentController().addScriptMessageHandler_name_(h,"nova")
view=WKWebView.alloc().initWithFrame_configuration_(((0,0),(985,690)),config)
win=NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(((0,0),(985,690)),NSWindowStyleMaskTitled,NSBackingStoreBuffered,False)
win.setTitle_("NOVA — изолированный тест WebKit");win.setContentView_(view)
url=NSURL.fileURLWithPath_(str(path))
view.loadFileURL_allowingReadAccessToURL_(url,url)
win.makeKeyAndOrderFront_(None);app.activateIgnoringOtherApps_(True)
timer=NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(10,h,"timeout:",None,False)
app.run();timer.invalidate()
assert all(state.values()) and not errors,(state,errors)
print("PASS: actual WKWebView ready, microphone event, text send, archive search/open/new chat, stop speech, dialogue stream/stop; no microphone opened",state,flush=True)
