// Reuse the established offline browser harnesses against the final local build.
// All HTTP remains intercepted; no application server, DB or provider is used.
import {readFileSync, writeFileSync} from 'node:fs';
import {spawnSync} from 'node:child_process';
for (const name of ['platform','intelligence']) {
  let code=readFileSync(`frontend/scripts/studio-ai-${name}.mjs`,'utf8');
  code=code.replace(`frontend/.local/studio-ai-${name}-build`,'frontend/.local/studio-ai-final-build');
  code=code.replace(`docs/frontend-features/studio-ai/${name==='platform'?'platform-correction':'learner-intelligence'}/browser`,
    `docs/frontend-features/studio-ai/final-acceptance/${name}-browser`);
  if(name==='platform') {
    code=code.replace('        let json;', `        if(req.method()==='GET' && (path==='/learner_api/calendar/'+f.kind+'/'+f.pk+'/' || path==='/learner_api/review-sessions/'+f.kind+'/'+f.pk+'/')) {
          return route.fulfill({json:{learner:{kind:f.kind,id:f.pk},currentCoach:{name:'Synthetic Coach',email:'coach@example.invalid'},
            events:path.includes('/review-sessions/')?[]:[{id:'MCM1',eventKey:'mcr:1',title:'Synthetic December coaching',source:'mcr',type:'coaching',sequence:1,
              status:'scheduled',date:'2026-12-31',targetDate:'2026-12-31',scheduledDate:'2026-12-31',scheduledTime:'11:00',durationMinutes:60,
              coachName:'Synthetic Coach',coachEmail:'coach@example.invalid',meetingProvider:'teams',meetingLink:'',notes:''}]}});
        }
        let json;`);
    code=code.replace("        assert(!results.interceptedWrites.some(r=>/booking|certificate/.test(r.path)));",
    `        await page.waitForFunction(() => {
          const target=document.querySelector('.studio-ai-target'); if(!target) return false;
          const box=target.getBoundingClientRect(); return box.top>=0 && box.bottom<=innerHeight;
        });
        assert(!results.interceptedWrites.some(r=>/booking|certificate/.test(r.path)));`);
    code=code.replace("        await page.screenshot({path:resolve(output,kind+'-highlight.png')});", `        await page.screenshot({path:resolve(output,kind+'-highlight.png')});
        assert.equal(await page.getByRole('dialog',{name:'Synthetic December coaching'}).count(),0);
        await page.getByRole('button',{name:'Book MCM',exact:true}).click();
        await page.getByRole('dialog',{name:'Synthetic December coaching'}).waitFor();
        await page.screenshot({path:resolve(output,kind+'-mcm-dialog.png')});
        results.navigation.push({kind,mcmDialogOpenedAfterClick:true});
        await page.getByRole('button',{name:'Close event details',exact:true}).click();
        assert(!results.interceptedWrites.some(r=>/booking|certificate/.test(r.path)));`);
  }
  const path=`frontend/.local/acceptance-${name}.mjs`;
  writeFileSync(path,code);
  const result=spawnSync(process.execPath,[path],{stdio:'inherit',timeout:180000});
  if(result.status!==0) process.exit(result.status??1);
}
