const mirror=new URLSearchParams(location.search).get('mirror')||''
const el=id=>document.getElementById(id)
const ton=v=>(v/1e9).toFixed(9).replace(/\.?0+$/,'')+' TON'
const line=(box,tag,text)=>{const a=document.createElement(tag);a.textContent=text;box.append(a);return a}
let offer=null,busy=false,version=0
async function api(action,data={}){
 const res=await fetch('/api/'+action,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)})
 if(res.status===429)throw Error('Слишком много запросов. Подожди минуту.')
 const result=await res.json()
 if(!res.ok)throw Error(result.error||'Запрос не выполнен')
 if(result.auth===false&&action!=='state'&&action!=='logout')throw Error('Войди заново')
 return result
}
function bind(id,fn){
 el(id).onclick=async()=>{
  if(busy)return
  busy=true;version++;el(id).disabled=true;el('notice').textContent=''
  try{await fn();await refresh()}catch(e){el('notice').textContent=e.message}
  finally{busy=false;el(id).disabled=false}
 }
}
function invalidate(){offer=null;el('confirm').hidden=true}
function draw(s){
 el('demo').hidden=!s.demo
 el('login').hidden=s.auth
 el('shop').hidden=!s.auth||!el('keybox').hidden
 if(!s.auth)return
 el('rentlink').hidden=!s.rent
 el('rocket').hidden=!s.rocket
 el('linked').textContent=s.linked?'Telegram ID · '+s.linked:'Связывай только свой аккаунт. В боте будет виден баланс сайта.'
 el('pairbox').hidden=!!s.linked;el('unpair').hidden=!s.linked
 el('balance').textContent=s.balance+' TON'
 const box=el('history'),pending=el('pending')
 box.replaceChildren();pending.replaceChildren()
 const labels={queued:'В очереди',sending:'Отправляем',submitted:s.demo?'Тест завершён':'Транзакция отправлена',review:'На сверке',refunded:'Средства возвращены'}
 for(const row of s.history){
  let a=line(box,'article',row.qty+' ⭐ → @'+row.recipient+' · '+ton(row.charge)+' · '+labels[row.state])
  line(a,'code','№ '+row.id)
  if(row.tx&&!s.demo)line(a,'small','Хеш отправки · '+row.tx)
 }
 for(const p of s.payments){
  const age=Date.now()/1000-p.created,expired=age>(p.kind==='ton'?604800:1800)
  line(box,'article',(p.proof?'Зачислено':expired?'Срок истёк':'Ожидает оплаты')+' · '+ton(p.amount)+' · '+p.id)
  if(p.proof||expired||pending.childElementCount)continue
  if(p.kind!=='ton'){
   let a=line(pending,'a','Оплатить '+ton(p.amount)+' в '+(p.kind==='rocket'?'xRocket':'@send'));a.href=p.url;a.target='_blank';a.rel='noopener'
  }else{
   line(pending,'p','Переведи ровно '+ton(p.amount)+' в основной сети TON. Комментарий обязателен. Используй реквизиты один раз.')
   line(pending,'small','Адрес');line(pending,'code',s.address)
   line(pending,'small','Комментарий');line(pending,'code',p.id)
   const a=line(pending,'a','Открыть Tonkeeper')
   a.href='https://app.tonkeeper.com/transfer/'+s.address+'?amount='+p.amount+'&text='+p.id
  }
  line(pending,'small','Баланс обновится после подтверждения. Не оплачивай повторно.')
 }
 if(!box.childElementCount)line(box,'p','Пока нет операций.')
}
async function refresh(){let v=++version;const s=await api('state');if(v===version)draw(s)}
bind('new',async()=>{el('key').textContent=(await api('new')).key;el('keybox').hidden=false})
bind('saved',async()=>{el('keybox').hidden=true;el('key').textContent=''})
bind('enter',async()=>{await api('login',{key:el('access').value});el('access').value=''})
bind('exit',async()=>{await api('logout');location.reload()})
bind('pair',async()=>{await api('pair',{pin:el('pin').value.trim()});el('pin').value=''})
bind('unpair',()=>api('unpair'))
for(const kind of ['ton','send','rocket'])bind(kind,()=>api('deposit',{kind,amount:el('amount').value.replace(',','.')}))
for(const n of [50,100,250,500,1000,2500]){
 const b=line(el('packages'),'button',n+' ★');b.className='soft';b.onclick=()=>{el('qty').value=n;invalidate()}
}
el('target').oninput=el('qty').oninput=invalidate
bind('quote',async()=>{
 invalidate()
 offer=await api('quote',{mirror,target:el('target').value,qty:el('qty').value})
 el('offer').textContent=offer.name+' (@'+offer.recipient+') · '+offer.qty+' ⭐ за '+ton(offer.charge)+'. Цена действует 2 минуты.'
 el('confirm').hidden=false
})
bind('buy',async()=>{if(!offer)return;const id=offer.id;invalidate();await api('buy',{id});el('notice').textContent='Заказ принят. Статус появится в истории.'})
function sync(){if(!busy&&!document.hidden)refresh().catch(()=>{el('notice').textContent='Нет связи. Проверь историю перед повтором.'})}
sync();setInterval(sync,6000)
