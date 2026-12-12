"""Validate simulation books before emitting the offline regime study report."""
import csv
import json
import sys
from collections import defaultdict
from datetime import datetime,timezone
from pathlib import Path
from statistics import median

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts.regime_study import DIR,GROUPS
from scripts.regime_signals import TITLES


def read(file):
    with (DIR/(file+".csv")).open(encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def key(r):
    return (r["group"],r["method"],r["policy"],r["capital"])


def verify(group):
    def rows(name):
        return read(group+"_"+name)
    summary={key(r):r for r in rows("summary") if r["period"]=="recent" and r["case"]=="base"}
    months=defaultdict(list)
    for r in rows("monthly"):
        if r["period"]=="recent":
            months[key(r)].append(r)
    assert len(summary)==len(months)==32
    for k,r in summary.items():
        assert len(months[k])==23 and abs(float(months[k][-1]["balance"])-float(r["balance"]))<.00001
    for r in rows("diagnostic"):
        ref=summary[key(r)]
        assert r["base"]==ref["balance"] and r["trades"]==ref["trades"]
        assert abs(float(r["combined"])-float(r["wallet"])-float(r["reserve"]))<.00001
    for r in rows("sizing"):
        if r["capital"] in ("10","20"):
            assert r["balance"]==summary[key(r)]["balance"]
    counts=0
    for file,methods in [("trades",("static","route","rotate","rotate_halt")),
                         ("diagnostic_fills",("static","halt","short","rotate_halt","long"))]:
        books=defaultdict(list)
        for fill in rows(file):
            books[key(fill)].append(fill)
        for k,r in summary.items():
            if k[1] not in methods:
                continue
            ledger=books[k]
            counts+=len(ledger)
            assert len(ledger)==int(r["trades"])
            cash=float(r["capital"])
            prev=cursor=0
            for m in months[k]:
                while cursor<len(ledger):
                    t=ledger[cursor]
                    day=datetime.fromtimestamp(int(t["opened"])/1000,timezone.utc)
                    if day.strftime("%Y-%m")>m["month"]:
                        break
                    assert prev<int(t["opened"])<int(t["closed"])
                    assert day.date()==datetime.fromtimestamp(int(t["closed"])/1000,timezone.utc).date()
                    assert abs(cash-float(t["before"]))<.00001
                    cash=float(t["after"])
                    assert abs(cash-float(t["before"])-float(t["net"]))<.00001
                    prev=int(t["closed"])
                    cursor+=1
                assert abs(cash-float(m["balance"]))<.00001
            assert cursor==len(ledger)
    for r in rows("thresholds"):
        if float(r["threshold"])==0:
            assert summary[(group,r["entry"],r["policy"],r["capital"])]["balance"]==r["balance"]
    print(group,len(summary),"paths",counts,"fill checks")


def render():
    data={"labels":TITLES}
    for group in GROUPS:
        verify(group)
        for name in ("summary","monthly","diagnostic","thresholds","regimes","states"):
            data.setdefault(name,[]).extend(r for r in read(group+"_"+name)
                                           if r.get("period","recent")=="recent")
        choices=read(group+"_choices")
        data.setdefault("choices",[]).extend(dict(group=group,**r) for r in choices if r["month"]>="2025-01")
        rolls=defaultdict(list)
        for r in read(group+"_rolling"):
            rolls[key(r)].append(r)
        for k,rows in rolls.items():
            assert len(rows)==12
            v=[float(r["balance"]) for r in rows]
            data.setdefault("rolling",[]).append(dict(group=k[0],method=k[1],policy=k[2],capital=k[3],
                profit=sum(x>int(k[3]) for x in v),doubles=sum(x>=2*int(k[3]) for x in v),median=median(v)))
    data["attribution"]=read("attribution")
    packed=json.dumps(data,ensure_ascii=False,separators=(",",":")).replace("</","<\\/")
    (DIR/"report.html").write_text(PAGE.replace("__RESULTS__",packed),encoding="utf-8")


PAGE="""<!doctype html><html lang="zh-CN">
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>按行情切换策略 · Digital Oracle</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f5f5ec;color:#16322e;font:15px/1.65 "PingFang SC","Microsoft YaHei",sans-serif}
header,.row{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:10px}
header{padding:15px max(16px,calc((100% - 1070px)/2));background:#14332f;color:white}
header b{font:600 22px Georgia}header span{color:#ffcd95;font:12px monospace;letter-spacing:1px}
main{max-width:1110px;margin:auto;padding:25px 20px 60px}h1{font-size:clamp(25px,4vw,39px);line-height:1.25;letter-spacing:-1px;margin:8px 0}
h2{font-size:19px;margin:25px 0 7px}p{margin:8px 0}small,.note{font-size:13px;color:#516560}
button,select{max-width:100%;padding:8px 11px;border:1px solid #b7c8bf;border-radius:5px;background:white;font:inherit;color:inherit;cursor:pointer}
button[aria-pressed=true]{color:white;background:#165a4b;border-color:#165a4b}button:hover{border-color:#12332f}
#controls{justify-content:start;margin:20px 0 14px;gap:8px}
.panel,.scroll{background:white;border:1px solid #d5dfd4;border-radius:9px;overflow:auto}
.panel{padding:18px}.scroll{margin:12px 0}
table{border-collapse:collapse;white-space:nowrap;width:100%;font:13px/1.65 monospace;text-align:right}
td,th{padding:10px 12px;border-bottom:1px solid #e4eae4}
th:first-child,td:first-child{text-align:left}th{background:#eef2ed}tr:last-child td{border:0}
.active{background:#fff0d7}tr:hover{background:#eff6ef}
#fig span:before{content:"";display:inline-block;margin-right:6px;width:18px;height:3px;background:currentColor;vertical-align:middle}
#fig{display:flex;flex-wrap:wrap;gap:12px;font-size:13px}
#stats{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:14px}
#stats b{display:block;font:600 25px/1.45 "SFMono-Regular",monospace}
svg{width:100%;display:block;margin-top:16px}svg text{font:11px monospace;fill:#54665e}
#callout{padding:10px 14px;border-left:3px solid #cb6c27;background:#fff0d7;margin-top:16px}
.neg{color:#ac4223}.pos,a{color:#006853}summary{cursor:pointer;font-weight:600}details{margin:18px 0}
@media(max-width:650px){main{padding:16px 12px}.panel{padding:12px}#stats{grid-template-columns:1fr 1fr}#stats b{font-size:21px}
button,select{padding:7px 9px}}
</style>
<header><b>Digital Oracle</b><span>2025.01 — 2026.11　/　历史模拟</span></header>
<main>
<h1>换行情，换策略，能保住本金吗？</h1>
<p>每组账户只在开始时投入一次资金，之后不补钱。三个币种共用一个钱包，金额单位为 USDT。</p>
<div class="row" id="controls"><button value="10">10 U</button><button value="20">20 U</button>
<select id="market" aria-label="币种组"><option value="original">BTC · ETH · SOL</option><option value="other">BNB · DOGE · XRP</option><option value="new">ADA · LINK · LTC</option></select>
<select id="risk" aria-label="风险预算"><option value="adaptive">动态降仓</option><option value="rapid">激进对照</option></select>
<select id="method" aria-label="策略"></select></div>
<div class="panel">
<div id="stats"></div><div id="plot"></div><div id="fig"></div><div id="callout"></div>
<p class="note">图中是月末余额。回撤使用持仓期间的标记价估算。只在平仓后确认翻倍，跌回原档再上涨不重复计算。</p>
</div>
<h2>同样的规则，换一组币种</h2><div class="scroll" id="transfer"></div>
<h2>逐项对照</h2>
<p class="note">主方案用此前 180 天筛选各行情下的规则，并暂停部分剧烈波动日的新开仓。90 天和 365 天用于检查结果对回看窗口有多敏感。</p>
<div class="scroll" id="compare"></div>
<h2>盈利能否经受扰动</h2><div id="fragile"></div>
<div class="scroll" id="cuts"></div>
<h2>大涨、大跌与实际持仓</h2>
<p class="note">以 BTC 当天开收盘涨跌作事后分组。只用已收盘信息决定交易。未交易的日子损益为零。</p>
<div class="scroll" id="regimes"></div>
<h2>三种行情各自贡献了多少</h2>
<div class="scroll" id="states"></div>
<details><summary>逐月查看选中的规则和余额</summary><p class="note">信号数为暂停过滤前的候选数，实际成交还受保证金、最小下单额和当前仓位影响。</p><div class="scroll" id="picks"></div></details>
<details open><summary>旧策略复盘 · BTC、ETH、SOL 固定激进对照</summary>
<p class="note">下表不跟随上方筛选。复投从 2020 年 3 月开始，重启只在当年年初入金。每笔均值按各笔名义金额等权计算，扣费前已含滑点，净值另计手续费和资金费。1 bp = 0.01%。</p>
<div class="scroll" id="attr"></div></details>
<p class="note">策略比较属于历史研究。极端波动、滑点和下单限制可能使结果明显偏离模拟值。<a href="README.md">规则与限制</a> · <a href="original_choices.csv">逐月选择</a> · <a href="attribution.csv">逐年归因</a></p>
</main><script>
const data=__RESULTS__, $=id=>document.getElementById(id);
const mkt={original:'BTC · ETH · SOL',other:'BNB · DOGE · XRP',new:'ADA · LINK · LTC'};
const rules={flat:'空仓',burst:'波动扩张',pullback:'缩量回撤',level:'前日突破',reclaim:'收复均价',sweep:'假突破',absorb:'成交吸收',band:'布林带回归'};
let capital=20;
const fmt=v=>v===''?'—':(+v).toFixed(2);
const paint=(v,base=capital)=>v===''?'—':'<span class="'+(+v>=base?'pos':'neg')+'">'+fmt(v)+'</span>';
function table(head,rows){return '<table><thead><tr>'+head.split('|').map(t=>'<th>'+t+'</th>').join('')+'</tr></thead><tbody>'+rows.map(r=>'<tr class="'+(r.focus?'active':'')+'">'+r.map(t=>'<td>'+t+'</td>').join('')+'</tr>').join('')+'</tbody></table>'}
function plot(series,months){
 const w=Math.max(260,$('plot').clientWidth),hi=Math.max(...series.flatMap(s=>s[2])),top=Math.ceil(hi/5)*5;
 const x=i=>42+(w-62)*i/months.length,y=v=>215-200*v/top;
 let svg='<svg viewBox="0 0 '+w+' 250" role="img" aria-label="月末账户余额">';
 for(let i=0;i<5;i++){let v=i*top/4;
 svg+='<text x="36" y="'+(y(v)+4)+'" text-anchor="end">'+v+'</text><path stroke="#e2e9e3" d="M42 '+y(v)+'H'+(w-18)+'"/>'}
 svg+='<path d="M42 '+y(capital)+'H'+(w-18)+'" stroke="#779187" stroke-dasharray="3 4"/>';
 const every=w>600?3:6;
 months.forEach((v,i)=>{if((months.length-1-i)%every===0)svg+='<text x="'+x(i+1)+'" y="237" text-anchor="middle">'+v.slice(2)+'</text>'});
 for(const [label,c,vs] of series){
  svg+='<polyline stroke="'+c+'" stroke-width="2.4" fill="none" points="'+vs.map((v,i)=>x(i)+','+y(v)).join(' ')+'"/>';
  vs.forEach((v,i)=>svg+='<circle cx="'+x(i)+'" cy="'+y(v)+'" r="3" fill="'+c+'"><title>'+label+' '+(months[i-1]||'初始')+' '+fmt(v)+' U</title></circle>');
 }
 $('plot').innerHTML=svg+'</svg>';
 $('fig').innerHTML=series.map(v=>'<span style="color:'+v[1]+'">'+v[0]+'</span>').join('');
}
function show(){
 const group=$('market').value,policy=$('risk').value,method=$('method').value;
 document.querySelectorAll('button').forEach(b=>b.setAttribute('aria-pressed',+b.value===capital));
 const account=r=>+r.capital===capital&&r.policy===policy;
 const pick=r=>account(r)&&r.group===group&&r.method===method;
 const wallet=(g,m,c='base')=>data.summary.find(r=>account(r)&&r.group===g&&r.method===m&&r.case===c);
 const cur=wallet(group,method);
 $('stats').innerHTML=[['期末余额',fmt(cur.balance)+' U'],['最大回撤',fmt(cur.dd)+'%'],['活跃月份',cur.active_months+' / 23'],['达到 / 保留轮数',cur.rounds+' / '+cur.retained]].map(r=>'<div><small>'+r[0]+'</small><b>'+r[1]+'</b></div>').join('');
 const path=m=>data.monthly.filter(r=>account(r)&&r.group===group&&r.method===m);
 const months=path(method).map(r=>r.month);
 const series=[...new Set(['static','rotate_halt',method])].map((m,i)=>[data.labels[m],['#b94b26','#08715f','#395bb3'][i],[capital,...path(m).map(v=>+v.balance)]]);
 plot(series,months);
 $('callout').textContent='成交 '+cur.trades+' 笔，手续费 '+fmt(cur.fees)+' U，最差单日 '+fmt(cur.worst_day)+'%。提高滑点并延后 5 分钟，期末剩 '+fmt(wallet(group,method,'stress').balance)+' U。';
 $('transfer').innerHTML=table('市场|期末 U|最高 U|最大回撤|活跃月|高滑点期末',Object.keys(mkt).map(g=>{const v=wallet(g,method);
 const r=[mkt[g],paint(v.balance),fmt(v.peak),fmt(v.dd)+'%',v.active_months,paint(wallet(g,method,'cost').balance)];r.focus=g===group;return r}));
 $('compare').innerHTML=table('规则|期末 U|最大回撤|成交数|跳过订单|最差日|月度翻倍',data.summary.filter(r=>account(r)&&r.group===group&&r.case==='base').map(r=>{
 const row=[data.labels[r.method],paint(r.balance),fmt(r.dd)+'%',r.trades,r.skipped,fmt(r.worst_day)+'%',r.doubled_months];row.focus=r.method===method;return row}));
 const diag=data.diagnostic.find(pick),roll=data.rolling.find(pick);
 $('fragile').innerHTML=diag?'<p>截至 2026 年 10 月末为 '+fmt(diag.pre_nov)+' U。最后一个月成交 '+diag.last_share+' 笔。</p><div class="scroll">'+table('情景|重放期末 U',[['去掉最赚一笔的入场信号',paint(diag.exclude_one)],['去掉最赚三笔的入场信号',paint(diag.exclude_three)],['每次翻倍后转出超额部分（含储备）',paint(diag.combined)]])+'</div><p class="note">12 个重叠的一年期窗口，盈利 '+roll.profit+' 个，期末至少翻倍 '+roll.doubles+' 个，余额中位数 '+fmt(roll.median)+' U。剔除信号属于事后诊断。</p>':'<p class="note">此对照组仅做基准、延迟交易与高滑点测试。</p>';
 const cuts=data.thresholds.filter(r=>r.entry===method&&r.group===group&&account(r));
 $('cuts').hidden=!cuts.length;
 $('cuts').innerHTML=table('淘汰阈值 bp|期末 U|活跃月|最大回撤',cuts.map(r=>[r.threshold,paint(r.balance),r.active_months,fmt(r.dd)+'%']));
 const regime={rally:'上涨至少 5%',selloff:'下跌至少 5%',ordinary:'涨跌不足 5%'};
 $('regimes').innerHTML=table('BTC 单日涨跌|有交易 / 总天数|盈利天数|净额 U|参与日均值 %',data.regimes.filter(r=>pick(r)&&regime[r.regime]).map(r=>[regime[r.regime],r.exposed+' / '+r.n,r.wins,paint(r.net,0),fmt(r.mean)]));
 const labels={bull:'上涨',bear:'下跌',range:'震荡或分歧'};
 $('states').innerHTML=table('入场前行情|成交数|手续费 U|净额 U|单笔均值 bp',data.states.filter(pick).map(r=>[labels[r.regime],r.n,fmt(r.fees),paint(r.net,0),paint(r.net_bp,0)]));
 const fixed=method==='static'||method==='halt', lookup={rotate_halt:'rotate',route_halt:'route'};
 const records=data.choices.filter(r=>r.group===group&&r.method===(lookup[method]||method));
 $('picks').innerHTML=table('月份|上涨|下跌|震荡|期末 U',path(method).map(v=>[v.month,...['1','-1','0'].map(state=>fixed?'波动扩张':rules[records.find(r=>r.month===v.month&&r.regime===state).rule]),paint(v.balance)]));
}
$('attr').innerHTML=table('起始方式|年份|年初资金 U|期末 U|成交笔数|每笔扣费前 bp|每笔净额 bp',data.attribution.filter(r=>r.start==='restart'||r.capital==='20').map(r=>[r.start==='restart'?'重启':'复投',r.year,fmt(r.before),paint(r.after,+r.before),r.n,fmt(r.pre_fee_bp),paint(r.net_bp,0)]));
$('method').innerHTML=Object.entries(data.labels).filter(([k])=>k!=='flat').map(([k,v])=>'<option value="'+k+'">'+v+'</option>').join('');
$('method').value='rotate_halt';
document.querySelectorAll('button').forEach(b=>b.onclick=()=>{capital=+b.value;show()});
document.querySelectorAll('select').forEach(s=>s.onchange=show);
window.addEventListener('resize',show);show();
</script></html>"""


if __name__=="__main__":
    render()
