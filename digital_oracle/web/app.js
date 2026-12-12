'use strict';
const $ = id => document.getElementById(id);
const names = {
  china_macro:['中国宏观','CN'], recession:['美国衰退风险','US'], fed_rates:['美联储利率','FED'],
  gold:['黄金市场','XAU'], btc_crypto:['加密资产','BTC'], ai_bubble:['AI 与算力','GPU'],
  us_equities:['美股市场','SPX'], geopolitics:['地缘风险','GEO']
};
const labels = {ok:'正常', partial:'数据不完整', failed:'采集失败', pending:'采集中', idle:'未采集'};
const aiLabels = {idle:'未生成', queued:'排队中', running:'生成中', done:'已生成', error:'生成失败'};
const dirs = {rising:'↑ 上升', falling:'↓ 下降', flat:'持平', unknown:'—'};
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fmt = n => n == null ? '—' : Number(n).toLocaleString('zh-CN', {maximumSignificantDigits:9});
const delta = n => n == null ? '—' : (n>0?'+':'')+fmt(n);
const date = ts => ts ? new Date(ts*1000).toLocaleString('zh-CN',{hour12:false}) : '—';
const title = k => names[k]?.[0] || k.slice(6);
const button = (act,text,v='',cls='') => `<button data-act="${act}" data-v="${esc(v)}" class="${cls}">${esc(text)}</button>`;
const options = (pairs,selected) => pairs.map(([v,t])=>`<option value="${esc(v)}" ${v===selected?'selected':''}>${esc(t)}</option>`).join('');
const table = (heads,body) => `<div class="panel scroll"><table><thead><tr>${heads.map(h=>`<th class="${h.startsWith('#')?'num':''}">${esc(h.replace(/^#/,''))}</th>`).join('')}</tr></thead><tbody>${body}</tbody></table></div>`;
const status = j => j.queued || j.running ? 'pending' : (j.status || 'idle');
const tag = s => `<span class="${s}"><i class="dot"></i>${labels[s]}</span>`;
const operation = op => op==='gte'?'≥':'≤';
let state, key='china_macro', tab='live', metric='', runId=0, before=0, pages=[], selectedRun;
let page='desk', revision=0, pollId=0, fingerprint='', timer, pendingForm;
const current = () => state.jobs.find(j=>j.key===key);
const signals = r => [...r.payload.cards,...r.payload.derived_cards];
function toast(msg) {
  clearTimeout(timer); $('toast').textContent=msg; $('toast').hidden=false;
  timer=setTimeout(()=>$('toast').hidden=true,4000);
}
async function api(route, body) {
  const response = await fetch('/api/'+route,body===undefined?{}:{
    method:'POST', headers:{'Content-Type':'application/json'},body:JSON.stringify(body)
  });
  const result=await response.json();
  if(!response.ok) throw Error(result.error || '请求失败');
  return result;
}
function sidebar() {
  const item=j=>`<button class="side ${key===j.key&&page==='desk'?'selected':''}" data-act="pick" data-v="${esc(j.key)}">
    <small>${names[j.key]?.[1] || (/^stock:\d/.test(j.key)?'CN':'US')}</small>${esc(title(j.key))}
    <i class="dot ${status(j)}" title="${labels[status(j)]}"></i></button>`;
  const stocks=state.jobs.filter(j=>!names[j.key]);
  $('topics').innerHTML=state.jobs.filter(j=>names[j.key]).map(item).join('');
  $('watch').innerHTML=stocks.map(item).join('') || '<p class="muted">尚未添加自选股</p>';
  $('picker').innerHTML=options(state.jobs.map(j=>[j.key,title(j.key)]),key);
  $('count').textContent=state.rules.filter(r=>r.active).length||'';
  document.querySelectorAll('nav button').forEach(b=>b.classList.toggle('current',b.dataset.act===page));
}
function alertPage(){
  const rules=state.rules.map(r=>`<tr><td>${esc(title(r.job))}</td><td>${esc(r.title)}</td>
    <td>${operation(r.op)} ${fmt(r.threshold)} ${esc(r.unit)}</td>
    <td class="${r.active?'bad':''}">${!r.enabled?'已暂停':r.active?'上次命中':'监测中'}</td>
    <td>${button('edit','修改',r.id)} ${button('toggle',r.enabled?'暂停':'启用',r.id)}</td></tr>`).join('');
  const events=state.events.map(e=>`<tr><td>${date(e.ts)}</td><td>${esc(title(e.job))} · ${esc(e.title)}</td>
    <td class="${e.active?'bad':'ok'}">${e.active?'触发':'恢复'}</td><td>${fmt(e.value)} ${esc(e.unit)}</td>
    <td>${operation(e.op)} ${fmt(e.threshold)}</td></tr>`).join('');
  return `<div class="eyebrow">Alert desk</div><div class="row"><h1>预警中心</h1>${button('newRule','＋ 新建规则','','primary')}</div>
    <h2 class="section">指标阈值</h2><p class="muted">每次采集后检查有效数据，记录触发与恢复。暂停采集的任务仅在手动采集时检查。</p>
    ${rules?table(['对象','指标','条件','状态','操作'],rules):'<div class="panel pad">尚无规则，可在采集完成后为指标设置阈值。</div>'}
    <h2 class="section">近期事件</h2>${events?table(['采集时间','指标','事件','采集值','阈值'],events):'<div class="panel pad muted">暂无触发或恢复记录</div>'}`;
}
function heading(j){
  const busy=status(j)==='pending';
  const tabs=[['live','指标概览'],['history','采集历史'],['report','研究报告']];
  return `<div class="row"><div><div class="eyebrow">${esc(j.name)} / ${names[key]?'Macro signals':'Watchlist'}</div><h1>${esc(title(key))}</h1></div>
    <div class="tools">${names[key]?'':button('hide','移出自选')}${button('schedule',j.enabled?'每 '+j.minutes+' 分钟':'定时采集')}
    <button class="primary" data-act="collect" ${busy?'disabled':''}>${busy?(j.running?'采集中…':'排队中…'):'立即采集'}</button></div></div>
    <div class="strip">${tag(status(j))}<span>${j.ts?'最近采集 '+date(j.ts):''}</span>
    <span>${j.enabled?(busy?'定时已开启':'下次 '+date(j.due)):'定时已关闭'}</span></div>
    <div class="tabs">${tabs.map(([id,t])=>button('tab',t,id,id===tab?'current':'')).join('')}</div>`;
}
function empty(j){
  return `<section class="panel empty"><svg width="202" height="80" viewBox="0 0 202 80" aria-hidden="true">
    <path d="M16 40H186M101 3V77" stroke="#96aaa2" stroke-dasharray="3 4"/>
    <g fill="none" stroke="#427868"><ellipse cx="101" cy="40" rx="63" ry="28"/><ellipse cx="101" cy="40" rx="30" ry="28"/>
    <ellipse cx="101" cy="40" rx="63" ry="14" transform="rotate(-24 101 40)"/></g>
    <circle cx="101" cy="40" r="7" fill="#ff7044"/><circle cx="155" cy="13" r="4" fill="#202d2c"/></svg>
    <h2>${status(j)==='pending'?'正在获取市场数据':'还没有采集记录'}</h2>
    <p class="muted">${status(j)==='pending'?'完成后将自动更新页面。':'首次采集后可查看指标、设置预警并生成报告。'}</p>
    ${status(j)==='pending'?'':button('collect','采集'+title(key),'','primary')}</section>`;
}
function chart(points) {
  if(points.length<2) return '<div class="notice">累计两次有效采集后显示历史曲线。</div>';
  const width=Math.max(280,$('screen').clientWidth-48), height=186;
  const values=points.map(p=>p[1]), hi=Math.max(...values),lo=Math.min(...values);
  const line=points.map(([t,v],i)=>[12+(width-24)*i/(points.length-1),hi===lo?88:18+(hi-v)/(hi-lo)*132]);
  const path=line.map(p=>p.join(',')).join(' ');
  return `<div class="plot"><svg viewBox="0 0 ${width} ${height}" role="img" aria-label="按记录顺序的历史曲线">
    <defs><linearGradient id="fade" x1="0" y1="0" x2="0" y2="1"><stop stop-color="#12826a" stop-opacity=".20"/><stop offset="1" stop-color="#12826a" stop-opacity="0"/></linearGradient></defs>
    ${[18,62,106,150].map(y=>`<path d="M12 ${y}H${width-12}" stroke="#d4e0da" stroke-dasharray="4 4"/>`).join('')}
    <polygon points="12,156 ${path} ${width-12},156" fill="url(#fade)"/>
    <polyline points="${path}" stroke="#087660" stroke-width="2" fill="none"/>
    ${line.map(([x,y],i)=>`<circle cx="${x}" cy="${y}" r="${i===line.length-1?4:2.5}"><title>${esc(points[i][0])} · ${fmt(values[i])}</title></circle>`).join('')}
    <text x="10" y="178">${esc(points[0][0])}</text><text text-anchor="end" x="${width-10}" y="178">${esc(points.at(-1)[0])}</text>
    </svg><div class="row muted"><span>最低 ${fmt(lo)}</span><span>最高 ${fmt(hi)}</span></div></div>`;
}
function diagnostics(r){
  const d=r.payload, errors=Object.entries(d.errors), notes=d.notes.filter(n=>!Object.values(d.errors).includes(n));
  const old=signals(r).filter(c=>c.stale).length;
  return `<div class="strip"><span>${signals(r).length} 项指标</span><span>${d.elapsed_seconds} 秒</span><span>${old} 项过期</span><span>${errors.length} 项异常</span></div>
    ${errors.length?`<details class="notice" ${r.status==='failed'?'open':''}><summary>采集异常 · ${errors.length}</summary>${errors.map(([k,v])=>`<p>${esc(k)} · ${esc(v)}</p>`).join('')}</details>`:''}
    ${notes.length?`<details><summary>数据源说明 · ${notes.length}</summary>${notes.map(n=>`<p>${esc(n)}</p>`).join('')}</details>`:''}`;
}
async function overview(r){
  const list=signals(r), c=list.find(c=>c.id===metric)||list[0];
  if(!c)return diagnostics(r);
  metric=c.id;
  const prices=metric==='price' && r.payload.prices;
  const points=prices || (await api(`samples?key=${encodeURIComponent(r.job)}&metric=${encodeURIComponent(metric)}&until=${r.id}`))
    .filter(v=>!v.stale).map(v=>[date(v.ts),v.value]);
  const rows=list.map(v=>`<tr class="${v.id===c.id?'focus':''}">
    <td>${button('metric',v.title,v.id,'metric link')}<br><small>${esc(v.source)}</small></td>
    <td class="num">${fmt(v.latest)} ${esc(v.unit)}</td><td class="num">${delta(v.delta_7d)}</td>
    <td class="num">${delta(v.delta_30d)}</td><td class="${esc(v.direction)}">${dirs[v.direction]}</td>
    <td class="${v.stale?'bad':''}">${esc(v.as_of)}${v.stale?' · 过期':''}</td>
    <td>${!runId && v.latest!=null?button('rule','预警',v.id):''}</td></tr>`).join('');
  return diagnostics(r)+`<section class="panel pad">
    <div class="row"><select id="metric" class="pick" aria-label="选择指标">${options(list.map(v=>[v.id,v.title]),c.id)}</select>
    <span class="muted">${prices?'日线价格':'有效采集记录'} · ${points.length} 个点</span></div>
    <div class="value">${fmt(c.latest)}<small>${esc(c.unit)}</small></div>
    <div class="chartInfo muted"><span class="${c.stale?'bad':''}">${esc(c.as_of)} ${c.stale?'过期':''}</span><span>7 日变化 ${delta(c.delta_7d)}</span><span>30 日变化 ${delta(c.delta_30d)}</span></div>
    ${chart(points)}<details><summary>指标说明</summary><p>${esc(c.context || c.summary_line)}</p></details></section>
    <div class="row section"><h2>全部指标</h2><small>变化量按原单位显示</small></div>
    ${table(['指标 / 来源','#最新值','#7 日变化','#30 日变化','方向','数据日',''],rows)}`;
}
async function history(j){
  const list=await api('history?key='+encodeURIComponent(j.key)+(before?'&before='+before:''));
  const rows=list.map(v=>`<tr><td>${date(v.ts)}</td><td>${tag(v.status)}</td><td>${aiLabels[v.ai_state]}</td>
    <td>${button('open','查看',v.id)} ${button('read','报告',v.id)}</td></tr>`).join('');
  return (rows?table(['采集完成时间','状态','AI 解读','操作'],rows):'<p>没有更早的记录</p>')+
    `<div class="tools">${pages.length?button('back','上一页'):''}${list.length===50?button('next','下一页',list.at(-1).id):''}</div>`;
}
function report(r){
  const busy=['queued','running'].includes(r.ai_state);
  const action=state.ai && !busy && !r.analysis && r.status!=='failed';
  return `<section class="panel pad"><div class="row"><h2>AI 解读</h2>
    ${action?button('analyze',r.ai_error?'重试':'生成解读',r.id,'primary'):''}</div>
    <div class="muted">${esc(r.model||state.ai)} · ${aiLabels[r.ai_state]}${state.auto?' · 自动生成':''}</div>
    ${r.ai_error?`<div class="notice">${esc(r.ai_error)}</div>`:''}
    ${r.analysis?`<div class="report">${esc(r.analysis)}</div>`:!state.ai?'<p class="notice">未配置模型。设置 ORACLE_AI_URL 和 ORACLE_AI_MODEL 后重启服务。</p>':''}
    </section><section class="panel pad"><div class="row"><h2>采集摘要</h2>${button('export','下载报告')}</div>
    <div class="report">${esc(r.summary)}</div></section>`;
}
async function render(){
  const generation=++revision;
  sidebar();
  const j=current();
  let html, run;
  if(page==='alerts') html=alertPage();
  else {
    html=heading(j);
    if(!j.last_run)html+=empty(j);
    else if(tab==='history')html+=await history(j);
    else {
      run=await api('run?id='+(runId||j.last_run));
      if(generation!==revision)return;
      if(runId)html+=`<div class="notice row">历史快照 · ${date(run.ts)} · ${labels[run.status]}${button('latest','返回最新')}</div>`;
      html+=tab==='report'?report(run):await overview(run);
    }
  }
  if(generation===revision){
    selectedRun=run;
    $('screen').innerHTML=html;
  }
}
async function sync(force=false){
  const request=++pollId;
  try{
    const next=await api('state');
    if(request!==pollId)return;
    const bad=Object.keys(next.errors);
    $('health').textContent=bad.length?'后台异常 · '+bad.join(', '):'服务在线';
    $('health').className=bad.length?'bad':'';
    const stamp=JSON.stringify(next);
    if(!force && stamp===fingerprint && !['queued','running'].includes(selectedRun?.ai_state))return;
    if(state?.events.length!==undefined && next.events[0]?.id>(state.events[0]?.id||0)){
      const e=next.events[0];
      toast((e.active?'预警触发 · ':'预警恢复 · ')+e.title+' '+fmt(e.value));
    }
    state=next;
    if(!current())select('china_macro');
    await render();
    if(request===pollId)fingerprint=stamp;
  }catch(e){
    $('health').textContent='连接异常';$('health').className='bad';
    if(force)toast(e.message);
  }
}
function select(k){
  key=k;page='desk';tab='live';metric='';runId=before=0;pages=[];
}
function form(action,label,fields,extra={},submit='保存'){
  pendingForm={action,key,extra};
  $('modalTitle').textContent=label;
  $('fields').innerHTML=fields;
  $('formError').textContent='';
  $('submit').textContent=submit;
  $('modal').showModal();
}
async function ruleForm(k,mid,rule){
  const job=state.jobs.find(j=>j.key===k);
  if(!job?.last_run)throw Error('请先完成一次采集');
  const list=signals(await api('run?id='+job.last_run)).filter(c=>c.latest!=null);
  const c=list.find(v=>v.id===mid);
  if(!c)throw Error('最新采集没有该指标');
  form('rule',title(k)+' · 预警',`
    <p>${esc(c.title)} · ${fmt(c.latest)} ${esc(c.unit)} ${c.stale?'(过期)':''}</p>
    <label for="op">触发条件</label><select name="op" id="op" ${rule?'disabled':''}>
    ${options([['gte','大于或等于 ≥'],['lte','小于或等于 ≤']],rule?.op)}</select>
    <label for="limit">阈值（${esc(c.unit)}）</label><input name="threshold" id="limit" type="number" step="any" required value="${esc(rule?.threshold??'')}">
    <p class="muted">同一指标、同一方向只保留一个阈值。保存后从下次采集开始检查。</p>`,
    {key:k,metric:mid,...(rule?{op:rule.op}:{})});
}
async function chooseJob(){
  const eligible=state.jobs.filter(j=>j.last_run && j.status!=='failed');
  if(!eligible.length)throw Error('请先在监测台完成一次采集');
  form('choose','新建预警','<label for="job">监测对象</label><select id="job" name="job">'+
    options(eligible.map(j=>[j.key,title(j.key)]),key)+'</select><label for="target">指标</label><select id="target" name="target" required></select>',{},'下一步');
  $('job').onchange=()=>loadTarget().catch(e=>$('formError').textContent=e.message);
  await loadTarget();
}
async function loadTarget(){
  const k=$('job').value;
  $('target').innerHTML='';
  const r=await api('run?id='+state.jobs.find(j=>j.key===k).last_run);
  if($('job')?.value===k)$('target').innerHTML=options(signals(r).filter(c=>c.latest!=null).map(c=>[c.id,c.title]),metric);
}
$('form').onsubmit=async e=>{
  e.preventDefault();
  const {action,key:k,extra}=pendingForm;
  const data={key:k,...Object.fromEntries(new FormData(e.target)),...extra};
  $('submit').disabled=true;
  try{
    if(action==='choose'){
      $('modal').close();
      await ruleForm(data.job,data.target);
      return;
    }
    if(action==='schedule'){data.enabled=data.enabled==='yes';data.minutes=Number(data.minutes)}
    if(action==='rule')data.threshold=Number(data.threshold);
    const result=await api(action,data);
    $('modal').close();
    if(action==='watch')select(result.key);
    if(action==='hide')select('china_macro');
    toast(action==='watch'?'已加入自选并排队采集':'已保存');
    await sync(true);
  }catch(err){
    if($('modal').open)$('formError').textContent=err.message;else toast(err.message);
  }finally{$('submit').disabled=false}
};
function download(){
  const r=selectedRun;
  const text=(r.analysis?'AI 解读 · '+r.model+'\n\n'+r.analysis+'\n\n':'')+'采集摘要\n\n'+r.summary;
  const a=document.createElement('a');
  a.href=URL.createObjectURL(new Blob([text],{type:'text/plain;charset=utf-8'}));
  a.download=key.replace(':','-')+'-'+r.id+'.txt';a.click();
  setTimeout(()=>URL.revokeObjectURL(a.href),2000);
}
async function dispatch(act,v){
  if(act==='close')return $('modal').close();
  if(act==='add')return form('watch','添加自选股','<label for="symbol">股票代码</label><input id="symbol" name="symbol" maxlength="12" placeholder="600519 或 NVDA" required autocomplete="off"><p class="muted">支持六位 A 股代码、美股与美股 ETF 代码。</p>',{},'添加并采集');
  if(!state)return;
  const j=current();
  if(act==='schedule')return form('schedule',title(key)+' · 定时采集',`
    <label for="enabled">运行状态</label><select id="enabled" name="enabled">${options([['yes','开启'],['no','关闭']],j.enabled?'yes':'no')}</select>
    <label for="minutes">间隔（分钟）</label><input id="minutes" name="minutes" type="number" min="5" max="10080" value="${j.minutes}" required>
    <p class="muted">开启并保存后立即采集，后续从上次完成时间计时。服务停止时暂停。</p>`);
  if(act==='hide')return form('hide','移出 '+title(key)+'？','<p>保留历史记录，并暂停定时采集与预警。</p>',{},'移出自选');
  if(act==='newRule')return chooseJob();
  if(act==='rule')return ruleForm(key,v);
  if(act==='export')return download();
  if(act==='edit'||act==='toggle'){
    const rule=state.rules.find(r=>r.id===Number(v));
    if(act==='edit')return ruleForm(rule.job,rule.metric,rule);
    await api('toggle',{key:rule.job,id:rule.id,enabled:!rule.enabled});
    return sync(true);
  }
  if(act==='collect'||act==='analyze'){
    await api(act,{key,run:Number(v)});
    if(act==='collect') {tab='live';runId=0}
    return sync(true);
  }
  if(act==='pick')select(v);
  if(act==='alerts'||act==='desk')page=act;
  if(act==='tab'){tab=v;if(v==='history'){pages=[];before=runId=0}}
  if(act==='latest')runId=0;
  if(act==='next'){pages.push(before);before=Number(v)}
  if(act==='back')before=pages.pop()||0;
  if(act==='metric')metric=v;
  if(act==='open'||act==='read'){runId=Number(v);tab=act==='open'?'live':'report'}
  await render();
  if(act==='metric')$('metric')?.scrollIntoView({block:'center'});
}
document.addEventListener('click',e=>{
  const b=e.target.closest('button[data-act]');
  if(b)dispatch(b.dataset.act,b.dataset.v).catch(err=>toast(err.message));
});
document.addEventListener('change',e=>{
  if(['picker','metric'].includes(e.target.id))
    dispatch(e.target.id==='picker'?'pick':'metric',e.target.value).catch(err=>toast(err.message));
});
async function poll(){
  await sync(!state);
  setTimeout(poll,document.hidden?10000:2500);
}
poll();
