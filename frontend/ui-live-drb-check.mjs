import { chromium } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';
const id=Number(process.argv[2]);
const root=path.resolve('..');
const out=path.join(root,'local-storage/runs/stable-ui-drb-20261214',String(id));
fs.mkdirSync(out,{recursive:true});
const query=fs.readFileSync(path.join(root,'query.jsonl'),'utf8').split('\n').filter(Boolean).map(JSON.parse).find(x=>x.id===id);
if(!query)throw Error('unknown id');
const browser=await chromium.launch({headless:true});
const ctx=await browser.newContext({storageState:path.join(root,'backend/.deer-flow/ui-test-auth/browser-state.json'),viewport:{width:1440,height:900},acceptDownloads:true});
const page=await ctx.newPage();
const errors=[];page.on('pageerror',e=>errors.push(e.message));
const events=[];page.on('response',r=>{if(r.url().includes('/report-dialogue')||r.status()>=400)events.push({status:r.status(),url:r.url().split('?')[0]});});
const base='http://127.0.0.1:2131';
await page.goto(base+'/workspace/chats/new');
await page.getByPlaceholder(/how can i assist you/i).waitFor({timeout:30000});
const first='请生成一份完整的调研报告，约一万字：'+query.prompt;
await page.getByPlaceholder(/how can i assist you/i).fill(first);
await page.getByRole('button',{name:'Submit'}).click();
await page.waitForTimeout(4000);
let url=page.url();fs.writeFileSync(path.join(out,'first-query.txt'),first+'\n');
console.log(JSON.stringify({stage:'submitted',id,url}));
await page.screenshot({path:path.join(out,'first-running.png'),fullPage:true});
let control=false,firstElapsed=0;const start=Date.now();
while(Date.now()-start<1200000){
 await page.waitForTimeout(10000);firstElapsed=Math.round((Date.now()-start)/1000);
 control=await page.getByTestId('report-dialogue-control').isVisible().catch(()=>false);
 if(control)break;
 if(firstElapsed%60<10)console.log(JSON.stringify({stage:'first-wait',id,elapsed:firstElapsed,body:(await page.locator('body').innerText()).slice(-350)}));
}
const firstBody=(await page.locator('body').innerText());
await page.screenshot({path:path.join(out,'first-finished.png'),fullPage:true});
const firstResult={id,url:page.url(),query:first,firstElapsed,control,bodyTail:firstBody.slice(-2200),errors,events};
fs.writeFileSync(path.join(out,'first-result.json'),JSON.stringify(firstResult,null,2));
console.log(JSON.stringify({stage:'first-finished',id,url:page.url(),firstElapsed,control,bodyTail:firstBody.slice(-500)}));
if(control){
 const checkbox=page.getByTestId('report-dialogue-control').locator('input[type=checkbox]');await checkbox.check();
 const edit='只修改报告的第一个正文小节：在该节末尾增加一个“阅读提示”自然段，用两句话区分资料事实与报告建议。保留该节原文和其他章节，不新增检索。';
 await page.getByPlaceholder(/how can i assist you/i).fill(edit);await page.getByRole('button',{name:'Submit'}).click();
 console.log(JSON.stringify({stage:'edit-submitted',id}));
 await page.screenshot({path:path.join(out,'edit-running.png'),fullPage:true});
 const editStart=Date.now();let delivered=false,editElapsed=0;
 while(Date.now()-editStart<600000){
  await page.waitForTimeout(5000);editElapsed=Math.round((Date.now()-editStart)/1000);
  const body=await page.locator('body').innerText();
  delivered=body.includes('New version delivered')||body.includes('新版本已交付');
  if(delivered)break;
  if(editElapsed%60<5)console.log(JSON.stringify({stage:'edit-wait',id,elapsed:editElapsed,body:body.slice(-350)}));
 }
 await page.screenshot({path:path.join(out,'edit-finished.png'),fullPage:true});
 await page.reload();await page.waitForTimeout(1500);
 const refreshBody=await page.locator('body').innerText();
 await page.screenshot({path:path.join(out,'edit-refresh.png'),fullPage:true});
 const diffButtons=await page.getByRole('button',{name:/View report changes|查看正文改动/}).count();
 if(diffButtons>0){await page.getByRole('button',{name:/View report changes|查看正文改动/}).last().click();await page.waitForTimeout(500);await page.screenshot({path:path.join(out,'edit-diff.png'),fullPage:true});}
 const result={id,url:page.url(),edit,editElapsed,delivered,diffButtons,refreshBodyTail:refreshBody.slice(-2200),errors,events};
 fs.writeFileSync(path.join(out,'edit-result.json'),JSON.stringify(result,null,2));
 console.log(JSON.stringify({stage:'edit-finished',id,url:page.url(),editElapsed,delivered,diffButtons,bodyTail:refreshBody.slice(-500)}));
}
await browser.close();
