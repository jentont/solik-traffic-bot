const {chromium}=require(process.env.NODE_PATH || 'playwright');
const {pathToFileURL}=require('url');
(async()=>{
 const browser=await chromium.launch({channel:'msedge'});
 for(const page of ['solik','stars','gifts','events','partner','panel','avatar']){
  const p=await browser.newPage({viewport:{width:1440,height:page==='avatar'?1440:720}})
  await p.goto(pathToFileURL('brand.html').href+'#'+page);
  await p.evaluate(()=>Promise.all([...document.images].map(i=>i.decode())));
  await p.screenshot({path:page+'.png'});
  await p.close()
 }
 await browser.close()
})().catch(e=>{console.error(e);process.exit(1)})
