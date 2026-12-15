// node scripts/shot.js <page.html> <out.png> [hash] [width]
const {chromium}=require('playwright');
const path=require('path');
(async()=>{
  const [,, page, out, hash='', width='1100']=process.argv;
  const b=await chromium.launch();
  const ctx=await b.newContext({viewport:{width:+width,height:900},deviceScaleFactor:2});
  const p=await ctx.newPage();
  await p.route('**/lightweight-charts.standalone.production.js',r=>r.fulfill({path:path.resolve(__dirname,'../.vendor/lwc.js'),contentType:'application/javascript'}));
  await p.route(/fonts\.(googleapis|gstatic)\.com/,r=>r.abort());
  const errs=[];p.on('pageerror',e=>errs.push(e.message));
  await p.goto('file://'+path.resolve(page)+(hash?'#'+hash:''));
  await p.waitForTimeout(1600);
  await p.screenshot({path:out,fullPage:true});
  if(errs.length)console.error('PAGE ERRORS',errs);
  await b.close();
})();
