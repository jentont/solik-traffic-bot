const { chromium } = require(process.env.NODE_PATH || 'playwright');
const { pathToFileURL } = require('url');
(async () => {
  const browser = await chromium.launch({channel:'msedge'});
  try {
    const page = await browser.newPage({viewport:{width:640,height:360}});
    await page.goto(pathToFileURL('brand.html').href+'#solik');
    await page.addStyleTag({content:`
      .cat{width:36%;left:9%;top:10%}
      h1{left:-.5%;top:68%;font-size:13.4vw}
      section{inset:0 4% 0 51%;gap:3.4vw}
      section div{display:flex;align-items:end;gap:1.4vw}
      section div img{width:9vw;margin-bottom:1vw;transform:rotate(-12deg)}
      section div img:last-child{transform:rotate(12deg)}
      section div img:nth-child(2){width:19vw;transform:none;margin-bottom:4vw}
      h2{font-size:5vw;line-height:1.14;letter-spacing:-.03em}
    `});
    await page.locator('section').evaluate(e=>e.innerHTML='<div><img src="icons/gift.png"><img src="telegram-star.png"><img src="icons/trophy.png"></div><h2>Звёзды, подарки<br>и раздачи</h2>');
    await page.evaluate(()=>Promise.all([...document.images].map(i=>i.decode())));
    await page.screenshot({path:'description.png'});
    await page.setViewportSize({width:320,height:220});
    await page.setContent('<body style="margin:0;background:#1b2028;display:flex;align-items:center;justify-content:space-evenly"><img src="avatar.png" style="width:190px;border-radius:50%"><img src="avatar.png" style="width:48px;border-radius:50%">');
    await page.screenshot({path:'../Solik-avatar-preview.png'});
  } finally {await browser.close()}
})().catch(e=>{console.error(e);process.exit(1)})
