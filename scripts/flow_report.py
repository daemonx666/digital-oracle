"""Validate simulation ledgers and build a self-contained Chinese research brief."""
from __future__ import annotations

import csv
from datetime import datetime,timezone
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts.flow_study import DIR,GROUPS,FUNDS,CASES,INTEREST,LABELS,DATES


def read(name):
    with (DIR/(name+".csv")).open() as f:
        return list(csv.DictReader(f))


def check(ok,detail):
    if not ok:
        raise ValueError(detail)


def reconcile(row,months,trades):
    key=row['group'],row['pick'],row['capital']
    check([m['month'] for m in months]==DATES[-12:],key)
    check(len(trades)==int(row['trades']),key)
    running=float(row['capital'])
    i=closed=0
    for month in months:
        while i<len(trades):
            t=trades[i]
            end=int(t["closed"])
            if datetime.fromtimestamp(end/1000,timezone.utc).strftime('%Y-%m')!=month['month']:
                break
            check(closed<int(t["opened"])<=end,key)
            check(abs(float(t['before'])-running)<.000003,key)
            check(abs(running+float(t['net'])-float(t['after']))<.000003,key)
            running=float(t['after'])
            closed=end
            i+=1
        check(abs(float(month['cash'])-running)<.000003,key)
    check(i==len(trades) and abs(running-float(row['balance']))<.000003,key)


def collect():
    reports={}
    for g in [*GROUPS,'oi']:
        rows,months,trades,rolling,edges=[read(g+'_'+s) for s in ('audit','months','trades','rolling','edges')]
        check(len(rows)==(12 if g=='oi' else 7)*len(FUNDS)*len(CASES),g)
        for r in rows:
            check(abs(float(r['wealth'])-float(r['wallet'])-float(r['withdrawn']))<.000003,g)
        accounts=[]
        regimes=read(g+'_regimes')
        for r in rows:
            if r['case']!='base':
                continue
            def match(table):
                return [t for t in table if t['pick']==r['pick'] and t['capital']==r['capital']]
            m,tx,starts=match(months),match(trades),match(rolling)
            reconcile(r,m,tx)
            cases={t['case']:t['balance'] for t in match(rows)}
            check(len(starts)==7 and set(cases)==set(CASES),g)
            reg={x['regime']:x for x in match(regimes)}
            check(int(reg['rally']['exposed'])==int(r['up_days']) and
                  int(reg['selloff']['exposed'])==int(r['down_days']),g)
            accounts.append(dict(**r,scenarios=cases,up=reg['rally']['net'],down=reg['selloff']['net'],path=[x['cash'] for x in m],
                profitable=sum(float(x['cash'])>float(r['capital']) for x in starts),
                top=sum(sorted([float(t['net']) for t in tx],reverse=True)[:3])))
        reports[g]=dict(accounts=accounts,edges=edges)
    reports['history']=[r for r in read('history') if r['mode']=='carry']
    timing=read('timing')
    check(len(timing)==378,'timing')
    reports['timing']=[{k:r[k] for k in ('period','capital','case','cut','delay_minutes','balance',
                        'trades','dd','doubled_months','retained')} for r in timing if r['case']!='cost']
    reports['names']={**INTEREST,**LABELS}
    return reports


PAGE="""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>资金流与 BTC 偏离 · 日内研究</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f6f5ee;color:#152c29;font:15px/1.6 'PingFang SC','Microsoft YaHei',sans-serif}
main{max-width:1112px;margin:auto;padding:28px 4vw 50px}header,nav,.row{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap}
header{border-top:5px solid;padding:13px 0;font:600 12px monospace;letter-spacing:.08em}
h1,h2{font-family:'Songti SC','STSong',serif;letter-spacing:-.03em;margin:0;line-height:1.3}
h1{font-size:clamp(30px,5vw,56px);margin:24px 0 12px}h2{font-size:24px}
p{max-width:850px;margin:10px 0 20px}nav,section{margin-top:26px;padding-top:18px;border-top:1px solid #85948c}
select,button{font:inherit;color:inherit;background:transparent;border:1px solid #81948d;border-radius:3px;min-height:39px;padding:6px 11px;cursor:pointer}
button[aria-pressed=true]{color:white;background:#173f37}button+button{margin-left:4px}
.panel{background:#123b35;color:#f6f5ee;padding:22px 24px;margin:18px 0 10px}.panel select{border-color:#89aca0;max-width:100%}option{color:#163b34;background:#fff}
#amount{font:500 40px Georgia;color:#dafb84}.chart{display:flex;gap:1%;height:145px;align-items:end;margin:30px 0;position:relative}
.bar{position:relative;flex:1;background:#93b9ad;min-height:1px}.win{background:#d2ed8e}
.bar span,.bar small{position:absolute;left:50%;transform:translateX(-50%);font:12px monospace}.bar span{top:-19px}.bar small{top:100%;padding-top:6px;color:#c9ded6}
#details{border-top:1px solid #567771;padding-top:14px;font-size:14px}
.wrap{overflow-x:auto;margin:14px 0}table{border-collapse:collapse;width:100%;font:14px/1.5 Menlo,monospace;font-variant-numeric:tabular-nums;white-space:nowrap}
td,th{border-bottom:1px solid #d7dcd2;padding:9px 10px;text-align:right}td:first-child,th:first-child{position:sticky;left:0;background:#f6f5ee;text-align:left;padding-left:2px;font-family:'PingFang SC',sans-serif}
th{font:13px sans-serif;color:#486058}tr.on td{background:#e1ebd8}
.bad{color:#a53c25}.good{color:#056b56}footer,.note{font-size:13px;color:#486058}footer{margin:34px 0 0;border-top:1px solid;padding-top:16px}
@media(max-width:620px){main{padding:16px}.panel{padding:16px}.bar span{font-size:10px}.bar:nth-child(even) span{display:none}h2{font-size:21px}.chart{height:125px}td,th{padding:8px}header{font-size:10px}table{font-size:13px}}
</style><main>
<header><b>DIGITAL ORACLE　/　资金流研究</b><span>2025.12 — 2026.11　UTC</span></header>
<h1>偏离 BTC 后，利润能留下吗？</h1>
<p>96 组训练方案中，没有一组通过全部条件。两档锁定方案在三个币组都亏损。相对 BTC 回归在两组盈利，第三组亏损。下方可查看这一对照策略的长期表现。</p>
<nav><select aria-label="币组" id="group"><option value="original">BTC · ETH · SOL</option><option value="other">BNB · DOGE · XRP</option><option value="new">ADA · LINK · LTC</option></select>
<div><button data-n="10" aria-pressed="false">10 U</button><button data-n="20" aria-pressed="true">20 U</button></div></nav>
<div class="panel"><div class="row"><div>月末余额　/　连续复投</div><select aria-label="查看策略" id="pick"></select></div>
<div class="row"><b id="amount"></b><span id="stats"></span></div>
<div class="chart" id="chart" role="img"></div><div id="details"></div></div>
<div class="note">浅黄柱为达到或超过初始本金的月份。盈利窗口按每月重新起步、连续回放六个月计算，七个窗口部分重叠。</div>
<div id="cases"></div>
<p class="note">各列为期末 U。单边滑点从 2 提至 7 bp，延迟为 5 分钟，联合压力同时施加两项。门槛列将最低名义金额提高到至少 20 U。转出列单独模拟每次翻倍后只留本金继续交易，列出账户与转出额之和。</p>
<section><h2>相对 BTC 回归 · 长期连续账户</h2><p id="period"></p><div id="history"></div>
<p class="note">事后扩展。比较一小时涨跌幅相差 2、2.5、3 个百分点，且本币 15 分钟成交量超过此前一天中位数两倍。只交易偏离币，BTC 是参照。趋势来自前一日已完成的日线。</p></section>
<section><div class="row"><h2>单个信号的方向收益</h2><select aria-label="固定持有时间" id="hours"><option value="1">1 小时</option><option selected value="4">4 小时</option><option value="12">12 小时</option></select></div>
<p class="note">单位为 bp，100 bp = 1%。固定持有可跨日，不加杠杆，不止盈止损。事件可重叠。区间按周联合重采样，未校正多重比较。去前五指去掉收益最高的五次后再取平均。</p><div id="edges"></div></section>
<section><h2>持仓量对照 · 仅 BTC / ETH / SOL</h2>
<p class="note">固定为原三币，随上方本金和持有时间切换。用滞后 15 或 75 分钟可见的持仓量计算一小时变化，按 ±1% 分组。两种延迟各自使用同一批价格冲击作基线。最后两列为执行止盈止损的独立账户。</p><div id="oi"></div></section>
<section><div class="row"><h2>减仓延续 · 改变观察时间</h2><select id="cut" aria-label="持仓量降幅"><option value="0.0075">减仓 ≥ 0.75%</option><option value="0.01" selected>减仓 ≥ 1%</option><option value="0.0125">减仓 ≥ 1.25%</option></select></div>
<p class="note">仅原三币。前一年从 2024-12 开始，最近一年从 2025-12 开始，各自从本金起步。两年连续账户中途不重置。观察滞后改变了入选事件，交易执行延迟另算。表中回撤、翻倍月数为两年基础账户数据。</p>
<div id="timing"></div></section>
<footer>历史模拟　/　无真实订单　/　结果不保证未来收益<br>手续费单边 5 bp，另计滑点与历史资金费。5 分钟 K 线近似成交，无法还原订单簿、撮合排队与精确强平路径。日内账户按 UTC 当天平仓，不补钱。</footer></main>
<script>
const data=DATA_JSON, $=id=>document.getElementById(id), f=x=>x===''?'—':Number(x).toFixed(2)
const names={defense:'锁定 · 自适应',rounds:'锁定 · 激进',price:'放量延续',spot:'现货确认',spread:'基差回归',relative:'相对 BTC 回归',funding:'资金费反转'}
$('pick').innerHTML=Object.entries(names).map(([k,v])=>'<option value="'+k+'">'+v+'</option>').join('')
$('pick').value='relative'
let n=20
function table(id,titles,rows){
 $(id).innerHTML='<div class="wrap"><table><thead><tr>'+titles.split(' ').map(t=>'<th>'+t+'</th>').join('')+'</tr></thead><tbody>'+rows.map(([active,...r])=>'<tr class="'+(active?'on':'')+'">'+r.map(v=>'<td>'+v+'</td>').join('')+'</tr>').join('')+'</tbody></table></div>'
}
const money=v=>'<b class="'+(v>=n?'good':'bad')+'">'+f(v)+'</b>'
function render(){
 const series=data.timing.filter(t=>t.capital==n&&t.cut===$('cut').value)
 table('timing','滞后 前一年U 最近一年U 两年连续U 联合压力U 回撤 笔数 翻倍月数',series.filter(t=>t.case==='base'&&t.period==='carry').map(t=>{
 const get=(p,c='base')=>money(series.find(x=>x.period===p&&x.case===c&&x.delay_minutes===t.delay_minutes).balance)
 return [t.delay_minutes==='75',t.delay_minutes+'m',get('prior'),get('recent'),get('carry'),get('carry','stress'),f(t.dd)+'%',t.trades,t.doubled_months]}))
 const g=$('group').value,p=$('pick').value,h=$('hours').value
 const accounts=data[g].accounts.filter(a=>a.capital==n),a=accounts.find(r=>r.pick===p)
 $('amount').textContent=f(a.balance)+' U'
 $('stats').textContent='最大回撤 '+f(a.dd)+'%　·　'+a.trades+' 笔　·　翻倍月份 '+a.doubled_months+' / 12'
 $('details').textContent='平仓峰值 '+f(a.peak)+' U　/　盈利窗口 '+a.profitable+' ÷ 7　/　盈利最高三笔合计 '+f(a.top)+' U　/　BTC 大涨日 '+a.up_days+' 天，净额 '+f(a.up)+' U　/　暴跌日 '+a.down_days+' 天，净额 '+f(a.down)+' U'
 const max=Math.max(n,...a.path)
 $('chart').innerHTML=a.path.map((v,i)=>'<div class="bar '+(v>=n?'win':'')+'" style="height:'+v/max*100+'%" title="'+f(v)+' U"><span>'+f(v)+'</span><small>'+String(i||12).padStart(2,'0')+'</small></div>').join('')
 $('chart').setAttribute('aria-label','12 月至次年 11 月，月末余额 '+a.path.map(f).join('、'))
 table('cases','策略 基础 高滑点 延迟 联合压力 门槛 转出合计 回撤',accounts.map(r=>[r.pick===p,names[r.pick],...['base','cost','delay','stress','minimum20'].map(k=>money(r.scenarios[k])),money(r.wealth),f(r.dd)+'%']))
 const history=data.history.filter(r=>r.group===g&&r.capital==n)
 $('period').textContent=history[0].first+' 至 2026-11，不补钱。大涨与暴跌按 BTC 当日涨跌幅达到 ±5% 统计，表中只计有交易的天数。'
 table('history','偏离 趋势 期末U 联合压力U 回撤 最高轮数 保住轮数 涨/跌日 强平/缺口',history.filter(r=>r.case==='base').map(r=>{
 const s=history.find(x=>x.case==='stress'&&x.trend===r.trend&&x.threshold===r.threshold)
 return [r.threshold==.025&&r.trend==='all',r.threshold*100+'%',{all:'不限',aligned:'顺势',counter:'逆势'}[r.trend],money(r.balance),money(s.balance),f(r.dd)+'%',r.rounds,r.retained,r.up_days+' / '+r.down_days,r.liquidations+' / '+r.gaps]}))
 table('edges','信号 事件数 毛均值 净均值 高滑点 中位数 去前五 95%区间',data[g].edges.filter(e=>e.hours===h).map(e=>[e.rule==='pair',data.names[e.rule]+(e.gate==='counter'?' · 逆势':''),e.n,...[e.gross_bp,e.net_bp,e.cost_bp,e.median_bp,e.trimmed_bp].map(f),f(e.lo)+' ～ '+f(e.hi)]))
 table('oi','条件 延迟 事件数 净均值 高滑点 去前五 期末U 回撤',data.oi.edges.filter(e=>e.hours===h).map(e=>{
 const r=data.oi.accounts.find(r=>r.capital==n&&r.pick===e.rule+'_'+e.gate)
 return [e.rule==='trend'||e.rule==='reverse',data.names[e.rule],e.gate.slice(2)+'m',e.n,f(e.net_bp),f(e.cost_bp),f(e.trimmed_bp),money(r.balance),f(r.dd)+'%']}))
}
document.querySelectorAll('button').forEach(b=>b.onclick=()=>{n=+b.dataset.n;document.querySelectorAll('button').forEach(x=>x.setAttribute('aria-pressed',x===b));render()})
document.querySelectorAll('select').forEach(s=>s.onchange=render)
render()
</script></html>
"""


if __name__=="__main__":
    data=collect()
    (DIR/'report.html').write_text(PAGE.replace('DATA_JSON',json.dumps(data,ensure_ascii=False).replace('<',r'\u003c')))
    print("Reconciled",sum(len(data[g]['accounts']) for g in [*GROUPS,'oi']),"account paths")
