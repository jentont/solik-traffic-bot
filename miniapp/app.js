const $=id=>document.getElementById(id),tg=window.Telegram?.WebApp,site=location.pathname.startsWith('/web-rent/')
const make=(tag,cls='',txt='')=>{let e=document.createElement(tag);e.className=cls;e.textContent=txt;return e}
const btn=(txt,fn,cls='')=>{let b=make('button',cls,txt);b.onclick=fn;return b}
const num=n=>Number(n).toLocaleString('ru-RU',{maximumFractionDigits:6})
const unit=site?' TON':' ★'
let group=0,tab=0,collection='',lots=[],selected,price=null,sort=0,gen=0,shown=24,preview=false,busy=false
const fav=new Set(JSON.parse(localStorage.getItem('favorites')||'[]'))
if(!site&&tg?.initData){tg?.ready();tg?.expand();tg?.setHeaderColor?.('#0c0d11')}
async function api(action,body={}){
 const r=await fetch('api/'+action,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({...body,bot:new URLSearchParams(location.search).get('bot'),auth:site?'':tg?.initData||''})})
 if(!r.ok)throw Error('Сервис недоступен. Попробуй позже.')
 const a=await r.json();if(a.error)throw Error(a.error);return a
}
function art(o){
 let el=make('div','art',o.type==='names'?'@':o.name[0]);el.style.setProperty('--h',String(185+o.name.charCodeAt(0)%100))
 if(o.slug){let img=new Image();img.loading='lazy';img.alt='';img.onerror=()=>img.remove();img.src='https://nft.fragment.com/gift/'+o.slug+'.medium.jpg';el.append(img)}
 return el
}
function draw(){
 const name=group?'names':'market',q=$('query').value.toLowerCase().trim(),box=$('cards')
 box.replaceChildren();$('empty').textContent='';$('more').hidden=true
 for(const id of ['chips'])$(id).style.display=tab===2?'none':'flex'
 document.querySelector('.filters').style.display=tab===2?'none':'flex'
 $('sortname').textContent=tab===2?'':['Сначала дешевле','Сначала дороже','По названию'][sort]
 if(tab===2)return
 let rows=lots.filter(x=>(tab?fav.has(x.id):x.type===name))
 const cats=[...new Set(rows.map(x=>x.collection))].filter(Boolean).sort()
 if(!cats.includes(collection))collection=''
 $('chips').replaceChildren(...(cats.length?['',...cats]:[]).map(c=>btn(c||'Все',()=>{collection=c;shown=24;draw()},collection===c?'on':'')))
 rows=rows.filter(x=>(!collection||x.collection===collection)&&x.name.toLowerCase().includes(q))
 rows.sort((a,b)=>sort===2?a.name.localeCompare(b.name):(a.daily-b.daily)*(sort?-1:1))
 $('summary').textContent=(tab?'Избранное':'Лоты')+' · '+rows.length
 if(!rows.length)$('empty').textContent=tab?'Нажми на сердечко в каталоге, чтобы сохранить лот.':'Нет подходящих лотов.'
 for(const o of rows.slice(0,shown)){
  const a=make('article'),b=btn('',()=>openLot(o),'card'),h=btn('',()=>{fav.has(o.id)?fav.delete(o.id):fav.add(o.id);localStorage.setItem('favorites',JSON.stringify([...fav]));draw()},fav.has(o.id)?'fav on':'fav')
  h.innerHTML='<svg><use href="#heart"/></svg>';h.setAttribute('aria-label','В избранное · '+o.name);h.setAttribute('aria-pressed',String(fav.has(o.id)))
  b.append(art(o),make('b','',o.collection||o.name),make('small','',(o.collection?o.name.slice(o.collection.length).trim()+' · ':'')+o.min+'–'+o.max+' дн.'),make('strong','',o.daily?'от '+num(o.daily)+unit+' / день':'Уточнить цену'))
  a.append(b,h);box.append(a)
 }
 $('more').hidden=shown>=rows.length
}
function openLot(o){
 selected=o;$('title').textContent=o.name;$('cover').replaceChildren(art(o));$('range').textContent='Срок от '+o.min+' до '+o.max+' дней'
 $('days').min=o.min;$('days').max=o.max;$('days').value=o.min;calc();$('sheet').showModal()
}
function calc(){
 price=null;let d=+$('days').value,o=selected
 $('quick').replaceChildren(...[...new Set([o.min,7,14,30,o.max])].filter(n=>n>=o.min&&n<=o.max).map(n=>btn(n+' д.',()=>{$('days').value=n;calc()},d===n?'on':'')))
 $('minus').disabled=d<=o.min;$('plus').disabled=d>=o.max
 const ok=Number.isInteger(d)&&d>=o.min&&d<=o.max
 $('buy').disabled=!ok||busy;$('buy').textContent='Проверить цену'
 $('total').textContent=ok&&o.daily?'≈ '+num(o.daily*d)+unit:'—'
 if(!preview&&o.type==='names'){$('detail').textContent='Автовыдача юзернеймов пока недоступна.';$('buy').disabled=true;$('buy').textContent='Только просмотр';return}
 $('detail').textContent=!ok?'Укажи целое число в пределах срока.':preview?'Демо · без оплаты.':'Перед оплатой проверим доступность и комиссии.'
}
$('days').oninput=calc
for(let [id,n] of [['plus',1],['minus',-1]])$(id).onclick=()=>{$('days').value=Math.min(selected.max,Math.max(selected.min,+$('days').value+n));calc()}
$('close').onclick=()=>$('sheet').close()
$('buy').onclick=async()=>{
 if(busy)return
 busy=true;$('buy').disabled=true
 const o=selected,d=+$('days').value
 try{
  if(price){
   const r=await api('buy',{ref:price.ref})
   price=null;$('sheet').close()
   if(r.invoice)tg.openInvoice(r.invoice,()=>navigate(3));else navigate(3)
   return
  }
  const v=await api('quote',{id:o.id,days:d})
  if(o!==selected||+$('days').value!==d)return
  if(v.link){
   const link=make('a','','Подтвердить Telegram')
   link.href=v.link;link.target='_blank';link.rel='noopener noreferrer';link.style.color='#84beff'
   $('detail').replaceChildren(link,' · Затем проверь привязку.')
   $('buy').textContent='Проверить привязку'
   return
  }
  $('total').textContent=num(v.total)+unit
  $('detail').textContent=preview?'Демонстрация · реальные платежи отключены.':'Все комиссии включены. Подарок появится в профиле автоматически. При невозможности выдачи — возврат.'
  if(!preview){price=v;$('buy').textContent='Оплатить '+num(v.total)+unit}
 }catch(e){price=null;$('detail').textContent=e.message;$('buy').textContent='Проверить снова'}
 finally{busy=false;$('buy').disabled=false}
}
function toggle(elements,i){elements.forEach((b,j)=>b.classList.toggle('on',j===i))}
const nav=document.querySelectorAll('nav button')
async function navigate(i){
 group=i===1?1:0;tab=Math.max(0,i-1);gen++;toggle(nav,i);scrollTo(0,0);document.querySelector('h1').textContent=['Аренда NFT','Юзернеймы','Избранное','Мои аренды'][i];$('query').placeholder=group?'Найти @username':'Название или номер';$('query').value='';collection='';shown=24;draw()
 if(tab!==2)return
 const g=gen;$('summary').textContent='Мои аренды'
 try{
  const a=await api('orders');if(g!==gen)return
  for(const row of a.orders)$('cards').append(make('article','order',row))
  if(!a.orders.length)$('empty').textContent='Здесь появятся твои заказы.'
 }catch(e){$('empty').textContent=e.message}
}

nav.forEach((b,i)=>b.onclick=()=>navigate(i))
$('more').onclick=()=>{shown+=24;draw()};$('query').oninput=()=>{shown=24;draw()};$('sorter').onclick=()=>{sort=(sort+1)%3;draw()}
$('empty').textContent='Загружаем коллекции…'
api('catalog',{lot:new URLSearchParams(location.search).get('lot')}).then(a=>{lots=a.items;preview=a.demo;$('mode').textContent=preview?'ДЕМО':site?'TON':'STARS';draw();const item=lots.find(o=>o.id===new URLSearchParams(location.search).get('lot'));if(item){if(item.type==='names')navigate(1);openLot(item)}}).catch(e=>$('empty').textContent=e.message)

function dragScroll(el) {
  if (el._drag) return; el._drag = true;
  let x0 = 0, s0 = 0, down = false, moved = false;
  el.addEventListener("pointerdown", (e) => { if (e.pointerType !== "mouse") return; down = true; moved = false; x0 = e.clientX; s0 = el.scrollLeft; });
  window.addEventListener("pointermove", (e) => {
    if (!down) return; const dx = e.clientX - x0;
    if (Math.abs(dx) > 4) { moved = true; el.classList.add("is-drag"); }
    el.scrollLeft = s0 - dx;
  });
  window.addEventListener("pointerup", () => { if (!down) return; down = false; setTimeout(() => el.classList.remove("is-drag"), 0); });
  el.addEventListener("click", (e) => { if (moved) { e.stopPropagation(); e.preventDefault(); moved = false; } }, true);
  el.addEventListener("wheel", (e) => { if (Math.abs(e.deltaY) > Math.abs(e.deltaX) && el.scrollWidth > el.clientWidth) { el.scrollLeft += e.deltaY; e.preventDefault(); } }, { passive: false });
}
dragScroll($('chips'))
document.addEventListener('click',e=>{
 if(e.target.closest('button')&&tg?.initData){try{tg.HapticFeedback.impactOccurred('light')}catch{}}
},true)
