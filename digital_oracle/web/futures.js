'use strict';
const $ = id => document.getElementById(id);
const esc = v => String(v??'').replace(/[&<>"']/g,x=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[x]));
const fmt = (v,n=3) => Number.isFinite(v)?v.toLocaleString('en-US',{maximumFractionDigits:n}):'—';
const date = v => new Date(v).toLocaleString('zh-CN',{hour12:false});
const clock = v => new Date(v).toLocaleTimeString('zh-CN',{hour12:false});
const item = (name,v) => `<div><small>${esc(name)}</small><b>${esc(v)}</b></div>`;
const direction = n => n>0?'多':n<0?'空':'等待';
const label = {trend:'趋势',breakout:'突破',revert:'均值回归',manual:'手动'};
const side = n => `<span class="${n>0?'long':n<0?'short':''}">${direction(n)}</span>`;
const table = (heads,rows) => '<div class="panel scroll"><table><thead><tr>'+heads.map(h=>'<th>'+h+'</th>').join('')+'</tr></thead><tbody>'+rows.map(row=>'<tr>'+row.map(cell=>'<td>'+cell+'</td>').join('')+'</tr>').join('')+'</tbody></table></div>';
let symbol='BTCUSDT',interval='5m',epoch=0,account,quote,bars=[],lines=[],socket,streamTime=0,markTime=0;
let force=[],pending=false,toastTimer,drawPending=false,visible=[],quoteError='',statsError='',accountError='';
let refreshTimer, reconnectTimer, socketStarted=0, lastFinal=0;
const params = () => ({symbol,interval,strategy:$('strategy').value});
function message(text){
  clearTimeout(toastTimer); $('toast').textContent=text; $('toast').hidden=false;
  toastTimer=setTimeout(()=>$('toast').hidden=true,5500);
}
async function api(path,data){
  const url='/api/paper/'+path;
  const res=await fetch(data?url:url+'?'+new URLSearchParams(params()),data?{
    method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)
  }:{});
  const value=await res.json();
  if(!res.ok)throw Error(value.error||'请求失败');
  return value;
}
const current=()=>account?.symbols.find(s=>s.symbol===symbol);
function health(){
  const ok=quote && Math.abs(Date.now()-quote.t)<15000;
  const stream=Date.now()-streamTime<12000;
  $('health').textContent=stream?'WebSocket 在线':ok?'REST 轮询':'行情未连接';
  $('health').className=ok?'':'bad';
  $('liquidations').title=stream?'实时强平快照':'WebSocket 离线，强平快照暂停';
  if(!force.length)$('liquidations').textContent=stream?'本次连接暂无推送':'等待 WebSocket 连接';
  else $('liquidations').className=stream?'muted':'muted bad';
  const warnings=[accountError,quoteError,statsError,...(account?.symbols||[]).filter(s=>s.error).map(s=>s.symbol+' · '+s.error)].filter(Boolean);
  if(!ok && quote) warnings.push('报价已过期');
  if(account?.losses>=3)warnings.push('连续亏损已暂停开仓，自动策略已停用');
  const text=warnings.join(' ｜ ');
  if($('warning').dataset.text!==text){
    $('warning').dataset.text=text;
    $('warning').innerHTML=esc(text)+(account?.losses>=3?'<button id="resume">复盘后解除暂停</button>':'');
  }
  const row=current();
  const blocked=!ok || pending || !row || accountError || row.position || row.plan || account.losses>=3;
  $('long').disabled=$('short').disabled=!!blocked;
  $('plan').disabled=!row||pending||(!row.plan&&(!ok||account.losses>=3));
  $('plan').textContent=row?.plan?'停用自动模拟':'启动自动模拟';
  $('planStatus').textContent=row?.plan?`${row.plan.interval} · ${label[row.plan.strategy]} · ${row.plan.config.margin} USDT × ${row.plan.config.leverage}`:'仅在服务运行时检查信号';
  $('tradeStatus').textContent=row?.position?'该合约已有仓位':row?.plan?'自动模拟已开启':!ok?'等待有效 REST 报价':`盘口时间 ${clock(quote.t)}`;
}
function mark(price,rate,t){
  if(t<markTime)return;
  markTime=t;
  $('mark').textContent=fmt(price);
  $('rate').textContent=fmt(rate*100,5)+'%';
}
function connect(id){
  const s=symbol.toLowerCase();
  socketStarted=Date.now();
  const ws=socket=new WebSocket('wss://fstream.binance.com/market/stream?streams='+s+'@kline_'+interval+'/'+s+'@markPrice@1s/'+s+'@forceOrder');
  ws.onmessage=event=>{
    if(id!==epoch)return;
    const d=JSON.parse(event.data).data;
    if(!d || Math.abs(Date.now()-d.E)>15000)return;
    streamTime=Date.now();
    if(d.e==='markPriceUpdate')mark(+d.p,+d.r,d.E);
    if(d.e==='forceOrder'){
      const o=d.o;
      force.unshift([clock(d.E),o.S==='SELL'?'多平':'空平',fmt(+o.ap*(+o.z),0)]);
      force=force.slice(0,6);
      $('liquidations').innerHTML=force.map(v=>'<div>'+v.map(x=>'<span>'+esc(x)+'</span>').join('')+'</div>').join('')+'金额单位 USDT';
    }
    if(d.e!=='kline'||!bars.length)return;
    const k=d.k, latest=bars.at(-1);
    if(k.t<latest.t)return;
    const row={t:k.t,o:+k.o,h:+k.h,l:+k.l,c:+k.c,v:+k.v};
    if(k.t===latest.t)bars[bars.length-1]=row;
    else bars.push(row);
    if((k.x || k.t!==latest.t) && lastFinal!==k.t){
      lastFinal=k.t;
      clearTimeout(refreshTimer);refreshTimer=setTimeout(()=>load('chart',id),4600);
    }
    scheduleDraw();
  };
  ws.onclose=()=>{
    if(id!==epoch)return;
    streamTime=0;force=[];reconnectTimer=setTimeout(()=>connect(id),12000);
  };
}
function scheduleDraw(){
  if(drawPending)return;
  drawPending=true;
  requestAnimationFrame(()=>{drawPending=false; draw()});
}
function legend(b){
  $('legend').textContent=b?`${date(b.t)}  开 ${fmt(b.o)}  高 ${fmt(b.h)}  低 ${fmt(b.l)}  收 ${fmt(b.c)}`:'成交价 K 线';
}
function draw(){
  const cv=$('chart'),w=cv.clientWidth,h=cv.clientHeight,pixel=window.devicePixelRatio||1;
  cv.width=w*pixel; cv.height=h*pixel;
  const ctx=cv.getContext('2d'); ctx.scale(pixel,pixel);
  visible=bars.slice(-Math.max(20,Math.floor((w-68)/8)));
  if(!visible.length){legend(null);return}
  const count=visible.length,dx=(w-70)/count;
  const max=Math.max(...visible.map(v=>v.h)),min=Math.min(...visible.map(v=>v.l));
  const vol=Math.max(1,...visible.map(v=>v.v));
  const y=v=>10+(max-v)/((max-min)||1)*(h-90);
  ctx.font='11px monospace';
  for(let i=0;i<5;i++){
    const v=max-(max-min)*i/4;
    ctx.fillStyle='#e9ebe8';ctx.fillRect(0,y(v),w-68,1);
    ctx.fillStyle='#5d6e67';ctx.fillText(fmt(v),w-65,y(v)+4);
  }
  visible.forEach((v,i)=>{
    const x=(i+.5)*dx;
    ctx.fillStyle=v.c>=v.o?'#07826a':'#cf573c';
    ctx.fillRect(x,y(v.h),1,Math.max(1,y(v.l)-y(v.h)));
    ctx.fillRect(x-dx*.31,y(Math.max(v.o,v.c)),dx*.64,Math.max(1,Math.abs(y(v.c)-y(v.o))));
    ctx.globalAlpha=.45;
    ctx.fillRect(x-dx*.31,h-24,dx*.64,-42*v.v/vol);
    ctx.globalAlpha=1;
    if(i%Math.ceil(count/(w>500?4:2))===0){
      ctx.fillStyle='#60736d';ctx.fillText(['1h','4h'].includes(interval)?new Date(v.t).toLocaleDateString('zh-CN'):clock(v.t).slice(0,5),x,h-5);
    }
  });
  ctx.save();ctx.beginPath();ctx.rect(0,0,w-68,h-70);ctx.clip();
  ['#2458b1','#e9981a'].forEach((color,j)=>{
    ctx.strokeStyle=color;ctx.lineWidth=1.3;ctx.beginPath();
    visible.forEach((v,i)=>{
      const value=lines[bars.length-count+i]?.[j];
      if(value!=null)ctx.lineTo((i+.5)*dx,y(value));
    });ctx.stroke();
  });ctx.restore();
  legend(visible.at(-1));
}
$('chart').onpointermove=e=>{
  const i=Math.floor(e.offsetX*visible.length/($('chart').clientWidth-70));
  if(visible[i])legend(visible[i]);
};
$('chart').onpointerleave=()=>legend(visible.at(-1));
new ResizeObserver(scheduleDraw).observe($('chart'));
const loading=new Set();
async function load(kind,id=epoch){
  const task=id+kind;
  if(id!==epoch||loading.has(task))return;
  loading.add(task);
  try{
    const d=await api(kind);
    if(id!==epoch)return;
    if(kind==='account'){
      account=d;accountError='';renderAccount();
    }else if(kind==='quote'){
      quote=d;quoteError='';mark(d.mark,d.rate,d.t);
      const level=cl=>v=>`<div><span class="${cl}">${fmt(v[0])}</span><span>${fmt(v[1],5)}</span></div>`;
      $('book').innerHTML='<div><span>价格</span><span>数量</span></div>'+[...d.asks].reverse().map(level('short')).join('')+
        '<div><span>价差</span><span>'+fmt(d.asks[0][0]-d.bids[0][0],5)+'</span></div>'+d.bids.map(level('long')).join('');
    }else if(kind==='sentiment'){
      statsError=Object.keys(d.errors).map(k=>k+'暂不可用').join(' · ');
      $('oi').textContent=fmt(d.oi,1);$('ratio').textContent=fmt(d.ratio);
      $('oi').title=d.oiTime?date(d.oiTime):'';$('ratio').title=d.ratioTime?date(d.ratioTime):'';
    }else{
      // A REST response may trail the latest live update.
      const last=bars.at(-1);
      bars=d.bars;lines=d.lines;
      if(last && Date.now()-streamTime<12000 && last.t===bars.at(-1).t)
        bars[bars.length-1]=last;
      scheduleDraw();
      const f=d.feature;
      $('barStatus').textContent='已收盘 K 线起点 '+date(d.closed)+' · 蓝 EMA12 / 橙 EMA26';
      $('metrics').innerHTML=[['EMA12',f.ema12],['EMA26',f.ema26],['RSI14',f.rsi],['MACD 柱',f.hist],
        ['ATR14',f.atr],['VWAP20',f.vwap],['布林带上 / 下',fmt(f.upper)+' / '+fmt(f.lower)],['主动净买量',f.flow]]
        .map(([k,v])=>item(k,typeof v==='string'?v:fmt(v))).join('');
      $('signals').innerHTML=Object.entries(f.signals).map(([k,v])=>`<div>${label[k]}　${side(v)}</div>`).join('');
    }
  }catch(e){
    if(id!==epoch)return;
    if(kind==='quote')quoteError=e.message;
    if(kind==='sentiment')statsError='持仓量与多空比未更新';
    if(kind==='account')accountError=e.message;
    if(kind==='chart'){
      $('barStatus').textContent='K 线未更新 · '+e.message;
      $('metrics').textContent=$('signals').textContent='';
    }
  }finally{loading.delete(task);health()}
}
function fills(list){
  return list.length?table(['合约','方向','来源','开仓时间','平仓时间','开仓价','平仓价','手续费','资金费净额','净收益','退出'],
    list.map(t=>[esc(t.symbol),side(t.side),label[t.source],date(t.opened),date(t.closed),fmt(t.entry),fmt(t.exit),fmt(t.fees,4),fmt(t.funding,4),fmt(t.net,4),esc(t.reason)])):
    '<div class="panel pad muted">暂无已平仓交易</div>';
}
function renderAccount(){
  const a=account;
  $('wallet').innerHTML=item('模拟权益 USDT',fmt(a.equity,2))+item('可用余额',fmt(a.available,2))+item('占用保证金',fmt(a.locked,2))+
    item('已实现损益',fmt(a.realized,2))+item('已平仓笔数',a.count)+item('已实现最大回撤',fmt(a.drawdown,2)+'%');
  const open=a.symbols.filter(s=>s.position);
  const html=open.length?table(['合约','方向','杠杆','数量','开仓价','上次标记价','浮盈含资金费','止损','止盈','估算强平价','估值时间','操作'],open.map(s=>{
    const p=s.position;
    return [esc(s.symbol),side(p.side),p.config.leverage+'×',fmt(p.qty,6),fmt(p.entry),fmt(s.last_mark),fmt(p.unrealized,4),fmt(p.stop),fmt(p.take),fmt(p.liq),
      (Date.now()-s.last_tick>20000?'过期 ':'')+date(s.last_tick),`<button data-close="${esc(s.symbol)}">模拟平仓</button>`];
  })):'<div class="panel pad muted">暂无模拟仓位</div>';
  const plans=a.symbols.filter(s=>s.plan).map(s=>`<div class="row panel pad">${s.symbol} · ${s.plan.interval} · ${label[s.plan.strategy]}<button data-pause="${s.symbol}">停用策略</button></div>`).join('');
  if($('positions').innerHTML!==html+plans)$('positions').innerHTML=html+plans;
  $('fills').innerHTML=fills(a.trades);
  $('report').disabled=!a.model||pending;
  $('aiStatus').textContent=a.model?'将发送当前指标及最近 10 笔该合约模拟成交至 '+a.model:'未配置模型。设置 ORACLE_AI_URL 和 ORACLE_AI_MODEL 后重启。';
  $('reviews').innerHTML=a.reports.filter(r=>r.symbol===symbol).map(r=>`<article class="panel pad"><small>${date(r.created)}</small>\n${esc(r.text)}</article>`).join('');
}
function select(){
  ++epoch;
  clearTimeout(reconnectTimer);clearTimeout(refreshTimer);socket?.close();
  quote=null;quoteError=statsError='';streamTime=markTime=lastFinal=0;bars=[];lines=[];force=[];
  for(const k of ['mark','rate','oi','ratio','book'])$(k).textContent='—';
  for(const k of ['metrics','signals','result','reviews'])$(k).textContent='';
  $('liquidations').textContent='本次连接暂无推送';$('barStatus').textContent='加载 K 线…';
  scheduleDraw(); health();describe();
  for(const k of ['account','chart','quote','sentiment'])load(k);
  connect(epoch);
}
function describe(){
  $('size').textContent=fmt(+$('config').elements.margin.value * +$('config').elements.leverage.value)+' USDT';
  $('testTitle').textContent=symbol+' · '+interval+' · '+label[$('strategy').value];
}
function results(d){
  const s=d.stats,hi=Math.max(...d.curve),lo=Math.min(...d.curve);
  const points=d.curve.map((v,i)=>[i*900/(d.curve.length-1),120-110*(v-lo)/(hi-lo||1)].join(',')).join(' ');
  $('result').innerHTML=`<div class="panel wallet">${item('净收益 USDT',fmt(s.profit))}${item('交易笔数',s.count)}${item('胜率',s.win===null?'—':fmt(s.win,2)+'%')}${item('最大回撤',fmt(s.drawdown,2)+'%')}${item('手续费',fmt(s.fees))}${item('资金费净额',fmt(s.funding))}</div>
    <div class="panel pad"><h3>${d.symbol} · ${d.interval} · ${label[d.strategy]} · 权益曲线</h3>
    <small>${date(d.start)} — ${date(d.end)} · ${fmt(lo)} 至 ${fmt(hi)} USDT</small>
    <svg viewBox="0 0 900 130" preserveAspectRatio="none" aria-label="回测权益曲线"><polyline fill="none" stroke="#087660" stroke-width="2" vector-effect="non-scaling-stroke" points="${points}"/></svg>
    <p class="muted">保证金 ${d.config.margin} · ${d.config.leverage}× · 止损 ${d.config.stop}% · 止盈 ${d.config.take}% · 手续费 ${d.config.fee} bp · 滑点 ${d.config.slip} bp · 持仓上限 ${d.config.hold} 分钟</p>
    ${d.halted?'<p class="bad">连续亏损三笔，后续停止开仓。</p>':''}</div>`+fills([...d.trades].reverse());
}
async function act(action,extra={}){
  if(pending)return;
  const config=['open','plan','backtest'].includes(action);
  if(config&&!$('config').reportValidity())return;
  const values=Object.fromEntries([...new FormData($('config'))].map(([k,v])=>[k,Number(v)]));
  const id=epoch;
  pending=true;health();
  $('run').disabled=$('report').disabled=true;
  if(action==='backtest')$('result').textContent='正在读取成交价、标记价与资金费记录…';
  try{
    const d=await api(action,{...params(),...(config?values:{}),...extra});
    if(action==='backtest'){if(id===epoch)results(d)}
    else {message(action==='report'?'复盘已保存':'模拟账户已更新');await load('account')}
  }catch(e){
    if(action==='backtest' && id===epoch)$('result').textContent=e.message;
    else message(e.message);
  }finally{
    pending=false;$('run').disabled=false;$('report').disabled=!account?.model;health();
  }
}
$('symbol').onchange=e=>{symbol=e.target.value;select()};
$('periods').onclick=e=>{
  if(e.target.tagName!=='BUTTON')return;
  for(const b of $('periods').children)b.classList.toggle('chosen',b===e.target);
  interval=e.target.textContent;select();
};
$('tabs').onclick=e=>{
  const tab=e.target.dataset.tab;
  if(!tab)return;
  for(const b of $('tabs').children){b.classList.toggle('current',b.dataset.tab===tab);$(b.dataset.tab).hidden=b.dataset.tab!==tab}
};
$('config').oninput=$('strategy').onchange=describe;
$('config').onsubmit=e=>e.preventDefault();
$('long').onclick=()=>act('open',{side:1});
$('short').onclick=()=>act('open',{side:-1});
$('plan').onclick=()=>act(current()?.plan?'pause':'plan');
$('positions').onclick=e=>{
  const d=e.target.dataset;
  if(d.close)act('close',{symbol:d.close});
  if(d.pause)act('pause',{symbol:d.pause});
};
$('warning').onclick=e=>{if(e.target.id==='resume')act('resume')};
$('report').onclick=()=>act('report');
$('through').max=new Date().toISOString().slice(0,10);
$('run').onclick=()=>{
  if($('countBars').reportValidity()&&$('through').reportValidity())
    act('backtest',{count:+$('countBars').value,through:$('through').value});
};
select();
setInterval(()=>{
  if(!document.hidden){load('account');load('quote')}
  // A half-open socket may stop delivering data without emitting a close.
  if(socket?.readyState===WebSocket.OPEN && Date.now()-Math.max(socketStarted,streamTime)>20000)
    socket.close();
  health();
},5000);
setInterval(()=>{if(!document.hidden)load('chart')},15000);
setInterval(()=>{if(!document.hidden)load('sentiment')},60000);
document.addEventListener('visibilitychange',()=>{if(!document.hidden)for(const k of ['account','quote','sentiment','chart'])load(k)});
