/* Isolated smoke test for the actual inline Studio script, no real webview. */
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');
const path = require('path');
const html = fs.readFileSync(path.join(__dirname, '..', 'nova_studio.html'), 'utf8');
const script = html.match(/<script>([\s\S]*?)<\/script>/)[1];
const ids = [...html.matchAll(/\bid="([^"]+)"/g)].map(m=>m[1]);
const nodes = Object.fromEntries(ids.map(id=>[id,{
  id, children:[], hidden:false, disabled:false, textContent:'', value:'',
  setAttribute(){}, addEventListener(){}, focus(){}, getContext(){return null;},
  append(...children){this.children.push(...children);},
}]));
const messages=[];
const window={webkit:{messageHandlers:{nova:{postMessage(m){messages.push(m.type);}}}}};
const document={
  hidden:false, getElementById:id=>nodes[id],
  addEventListener(){}, createElement(){return {textContent:'',append(){}};}
};
vm.runInNewContext(script,{window,document,matchMedia:()=>({matches:true,addEventListener(){}}),
  requestAnimationFrame:()=>1});
assert.deepStrictEqual(messages,['ready']);
nodes.input.value='неотправленный черновик';
nodes.log.children.push({textContent:'предыдущий диалог'});
window.novaReceive({type:'state',phase:'error',ready:false,busy:false,retry_visible:true,retry:false,
  notice:'Запуск не удался'});
assert.strictEqual(nodes.retry.hidden,false);
assert.strictEqual(nodes.retry.disabled,true);
nodes.retry.onclick();
assert.deepStrictEqual(messages,['ready']);
window.novaReceive({type:'state',phase:'error',ready:false,busy:false,retry_visible:true,retry:true});
assert.strictEqual(nodes.retry.disabled,false);
nodes.retry.onclick();
assert.deepStrictEqual(messages,['ready','retry']);
assert.strictEqual(nodes.retry.disabled,true);
window.novaReceive({type:'state',phase:'offline',ready:false,busy:false,retry_visible:false,retry:false});
assert.strictEqual(nodes.retry.hidden,true);
assert.strictEqual(nodes.input.value,'неотправленный черновик');
assert.strictEqual(nodes.log.children.length,1);
window.novaReceive({type:'state',phase:'idle',ready:true,busy:false});
assert.strictEqual(nodes.send.disabled,false);
console.log('PASS: retry blocked during stop, retry event, draft/history preserved, ready restores sending.');
