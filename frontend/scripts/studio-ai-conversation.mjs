// Reuse the isolated Studio fixture/transport setup; never start a backend.
import {readFileSync, writeFileSync} from 'node:fs';
import {spawnSync} from 'node:child_process';
let code=readFileSync('frontend/scripts/studio-ai-platform.mjs','utf8');
code=code.slice(0,code.indexOf('    const timerBefore='));
code=code.replace('frontend/.local/studio-ai-platform-build','frontend/.local/studio-ai-conversation-build')
  .replace('docs/frontend-features/studio-ai/platform-correction/browser','docs/frontend-features/studio-ai/conversation-preservation/browser')
  .replace("for (const [kind,available] of [['commercial',true],['apprenticeship',false]]) {",
    "for (const [kind,size,width,height] of ['commercial','apprenticeship'].flatMap(kind=>[['desktop',1440,1000],['tablet',820,1180],['mobile',390,844]].map(v=>[kind,...v]))) { const available=true;")
  .replace('viewport:{width:1440,height:1000}','viewport:{width,height}')
  .replace("if(path.endsWith('/ai/')) { results.aiRequests++; return route.fulfill({status:503,json:{error:'AI forbidden in platform verification'}}); }", `if(path.endsWith('/ai/')) {
        if(req.method()==='GET') return route.fulfill({json:{csrfToken:'synthetic-only'}});
        const body=req.postDataJSON(); results.aiRequests++; results.turns.push({kind,size,messages:body.messages});
        const action={kind:'activity',componentId:'reading-two',moduleId:week.moduleId,weekId:week.id,label:'Open assigned reading'};
        const source={id:'S1',title:'Synthetic verified reading',pointId:'P2',pointTitle:'Planning with purpose',pointNumber:2,
          reference:'Reading',moduleId:week.moduleId,weekId:week.id,physicalWeekId:week.weekId,componentId:'reading-two',action};
        return route.fulfill({contentType:'application/x-ndjson',body:[
          {type:'delta',text:'A clear objective helps a team plan its work [S1].'},
          {type:'done',actions:[action],sources:[source]},
        ].map(row=>JSON.stringify(row)).join('\\n')+'\\n'});
      }`);
code += `
    const initialUrl=page.url(), beforeReads=homeReads;
    const ask=()=>page.getByRole('button',{name:'Ask Studio AI',exact:true}).click();
    const send=async text=>{await page.getByRole('textbox',{name:'Message Studio AI'}).fill(text);await page.getByRole('button',{name:'Send message'}).click();};
    const answer=page.getByRole('article',{name:'Studio AI response'});
    const expectConversation=async()=>{
      assert.equal(await answer.count(),1);
      assert((await answer.innerText()).includes('A clear objective helps a team plan its work [S1].'));
      assert.equal(await page.getByRole('button',{name:'Open assigned reading',exact:true}).count(),1);
      assert.equal(await page.getByRole('button',{name:'Open Resource: Synthetic verified reading',exact:true}).count(),1);
      assert.equal(page.url(),initialUrl);
    };
    await ask(); await send('Explain clear objectives.');
    await page.getByRole('button',{name:'Open Resource: Synthetic verified reading'}).waitFor();
    const requests=results.aiRequests;
    for(let cycle=0;cycle<3;cycle++) for(const control of ['Close Studio AI','Minimize Studio AI']) {
      await page.getByRole('button',{name:control,exact:true}).click();
      assert.equal(await page.getByRole('dialog',{name:'Studio AI conversation'}).count(),0);
      await ask(); await expectConversation();
      assert.equal(results.aiRequests,requests);
      assert((await page.getByLabel('Page time',{exact:true}).innerText()).includes('Running'));
    }
    const box=await page.getByRole('dialog',{name:'Studio AI conversation'}).boundingBox();
    assert(box.x>=0&&box.y>=0&&box.x+box.width<=width&&box.y+box.height<=height);
    await page.screenshot({path:resolve(output,kind+'-'+size+'-reopened.png')});
    await send('Give me a practical example.');
    await page.waitForFunction(()=>document.querySelectorAll('[aria-label="Studio AI response"]').length===2
      &&document.querySelector('#studio-ai-message')?.disabled===false);
    assert.deepEqual(results.turns.at(-1).messages,[
      {role:'user',content:'Explain clear objectives.'},
      {role:'assistant',content:'A clear objective helps a team plan its work [S1].'},
      {role:'user',content:'Give me a practical example.'},
    ]);
    await page.getByRole('button',{name:'Clear conversation',exact:true}).click();
    assert.equal(await answer.count(),0);await page.getByText('Try asking',{exact:true}).waitFor();
    assert.equal(await page.getByLabel('Sources',{exact:true}).count(),0);
    await page.getByRole('button',{name:'Close Studio AI',exact:true}).click();await ask();
    await page.getByText('Try asking',{exact:true}).waitFor();
    await send('Explain clear objectives.');
    await page.getByRole('button',{name:'Open assigned reading',exact:true}).waitFor();
    assert.equal(results.turns.at(-1).messages.length,1);
    await page.getByRole('button',{name:'Open assigned reading',exact:true}).click();
    await page.waitForURL(/activity=reading-two/);
    await page.getByRole('button',{name:'Back to Week',exact:true}).first().waitFor();
    await ask();await page.getByText('Try asking',{exact:true}).waitFor();
    assert.equal(await answer.count(),0);
    results.navigation.push({kind,size,width,height,closeReopenCycles:3,minimizeReopenCycles:3,
      restoredSources:true,restoredActions:true,clearOnlyResets:true,contextChangeResets:true,pageTimeRunning:true,
      extraWeekReadsDuringChat:homeReads-beforeReads});
    assert.equal(homeReads,beforeReads);
    await context.close();
 }
 assert.equal(results.aiRequests,18);assert.deepEqual(results.unknown,[]);assert.deepEqual(results.errors,[]);
 assert(!results.interceptedWrites.some(r=>/booking|certificate|submission|complete/.test(r.path)));
 results.status='PASS';
} catch(error){results.status='FAIL';results.failure=error.message;throw error;}
finally {writeFileSync(resolve(output,'browser-results.json'),JSON.stringify(results,null,2));await browser.close();}
console.log(JSON.stringify({status:results.status,scenarios:results.navigation.length,cycles:36,providerCalls:0}));
`;
const path='frontend/.local/studio-ai-conversation-browser.mjs';
writeFileSync(path,code);
const result=spawnSync(process.execPath,[path],{stdio:'inherit',timeout:180000});
process.exit(result.status??1);
