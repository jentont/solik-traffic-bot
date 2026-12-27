const { chromium } = require(process.env.NODE_PATH || 'playwright');
const { pathToFileURL } = require('url');
(async()=>{
 const browser=await chromium.launch({channel:'msedge'});
 try {
 for(const [name,width,height,out] of [['description',640,360,'description'],['avatar',1024,1024,'avatar-silver']]){
 const page=await browser.newPage({viewport:{width,height}})
 await page.goto(pathToFileURL('brand.html').href+'#'+name)
 await page.evaluate(()=>Promise.all([...document.images].map(i=>i.decode())))
 await page.screenshot({path:out+'.png'})
 await page.close()
 }
 }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exit(1)})
