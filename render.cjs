const {chromium}=require(process.env.NODE_PATH || 'playwright');
const {pathToFileURL}=require('url');
(async()=>{
 const browser=await chromium.launch({channel:'msedge'});
 const pages=['solik','stars','gifts','events','partner','panel','orders','prizes','services','avatar'];
 for(const page of pages){
  const p=await browser.newPage({viewport:{width:1440,height:page==='avatar'?1440:720}})
  await p.goto(pathToFileURL('brand.html').href+'#'+page);
  await p.evaluate(()=>Promise.all([...document.images].map(i=>i.decode())));
  await p.screenshot({path:page+'.png'});
  await p.close()
 }

 const sheet=await browser.newPage({viewport:{width:1140,height:570}})
 await sheet.goto(pathToFileURL('brand.html').href)
 await sheet.setContent('<body style="margin:0;display:grid;grid-template-columns:repeat(3,380px)">'+pages.slice(0,-1).map(n=>'<img width=380 src="'+n+'.png">').join(''))
 await sheet.evaluate(()=>Promise.all([...document.images].map(i=>i.decode())))
 await sheet.screenshot({path:'banners.png'})
 await browser.close()
})().catch(e=>{console.error(e);process.exit(1)})
