"""Reconcile ledgers and render a portable research report."""
import csv
from collections import defaultdict
from datetime import datetime,timezone
import json
from pathlib import Path
from statistics import median
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

ROOT=Path(__file__).resolve().parents[1]/"research"/"perp"/"trend"


def read(name):
    with (ROOT/(name+".csv")).open(encoding="utf8") as f:
        return list(csv.DictReader(f))


def key(r):
    return r["window"],r["pick"],r["capital"]


def check():
    tx=defaultdict(list)
    months=defaultdict(list)
    for t in read("trades"):
        tx[key(t)].append(t)
    for d in read("observations"):
        if int(d["month_end"]):
            months[key(d)].append(d)
    audits=read("audit")
    for r in audits:
        if r["case"]!="base":
            continue
        initial=int(r["capital"])
        balance=initial
        last=0
        dates=[]
        ready=tx[key(r)]
        assert len(ready)==int(r["trades"])
        ends=months[key(r)]
        cursor=0
        for m in ends:
            while cursor<len(ready):
                t=ready[cursor]
                date=datetime.fromtimestamp(int(t["closed"])/1000,timezone.utc).date().isoformat()
                if date>m["date"]:
                    break
                assert last<int(t["opened"])<int(t["closed"])
                last=int(t["closed"])
                assert abs(float(t["before"])-balance)<1e-5
                balance=float(t["after"])
                assert abs(balance-float(t["before"])-float(t["net"]))<1e-5
                while balance>=initial*(2**(1+len(dates))):
                    dates.append(date)
                assert len(dates)==int(t["rounds"])
                cursor+=1
            assert abs(balance-float(m["equity"]))<1e-5
        assert cursor==len(ready) and abs(balance-float(r["balance"]))<1e-5
        assert "|".join(dates)==r["times"]
    dated=defaultdict(list)
    for r in read("dated_trades"):
        dated[r["pick"],r["capital"]].append(r)
    for r in read("sensitivity"):
        if r["harvest"]=="0" and r["dated"]=="1" and r["case"]=="base" and r["capital"] in ("10","20"):
            balance=float(r["capital"])
            ledger=dated[r["pick"],r["capital"]]
            assert len(ledger)==int(r["trades"])
            for trade in ledger:
                assert abs(balance-float(trade["before"]))<1e-5
                balance=float(trade["after"])
            assert abs(balance-float(r["balance"]))<1e-5
    for r in read("cycles")+[x for x in read("sensitivity") if x["harvest"]=="1"]:
        assert abs(float(r["balance"])-float(r["reserve"])-float(r["wallet"]))<.00001
        assert float(r["reserve"])>=int(r["capital"])*int(r["cycles"])-.00001
        assert int(r["cycles"])==len([v for v in r["sweep_dates"].split("|") if v])
    print("Verified",sum(map(len,tx.values())),"base fills,",sum(map(len,dated.values())),"dated fills and",sum(map(len,months.values())),"month ends")


def render():
    check()
    summary=[]
    groups=defaultdict(list)
    for r in read("rolling"):
        groups[key(r)].append(r)
    for (win,pick,amount),rows in groups.items():
        values=[float(r["balance"]) for r in rows]
        summary.append(dict(window=win,pick=pick,capital=amount,n=len(rows),profit=sum(x>int(amount) for x in values),
                            double=sum(x>=2*int(amount) for x in values),four=sum(x>=4*int(amount) for x in values),
                            mid=median(values),lo=min(values),hi=max(values)))
    data=dict(a=read("audit"),cy=read("cycles"),s=read("sensitivity"),regimes=read("regimes"),rolling=summary,
              months=[r for r in read("observations") if r["month_end"]=="1"])
    packed=json.dumps(data,ensure_ascii=False,separators=(",",":")).replace("</","<\\/")
    (ROOT/"report.html").write_text(PAGE.replace("__DATA__",packed),encoding="utf-8")

PAGE="""<!doctype html>
<html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>多轮翻倍实验 · Digital Oracle</title>
<style>
*{box-sizing:border-box}body{margin:0;color:#142f2b;background:#f7f6ef;font:15px/1.65 "PingFang SC","Microsoft Yahei",sans-serif}
main{max-width:1090px;margin:auto;padding:26px 20px 64px}
header,.bar{display:flex;gap:12px;flex-wrap:wrap;align-items:center;justify-content:space-between}
header{padding:14px max(18px,calc((100% - 1050px)/2));background:#142e29;color:white}
header b{font:600 22px Georgia}header span{font:12px monospace;color:#ffcf92;letter-spacing:1px}
h1{font-size:clamp(25px,4vw,40px);margin:6px 0;letter-spacing:-.8px;line-height:1.3}
h2{font-size:19px;margin:25px 0 6px}p{margin:7px 0}small,.note{font-size:13px;color:#586b66}
button,select{border:1px solid #c4cec6;color:inherit;background:white;padding:8px 12px;font:inherit;border-radius:5px;cursor:pointer;max-width:100%}
button[aria-pressed=true]{color:white;background:#164f45;border-color:#164f45}
.bar{justify-content:start;margin:19px 0 12px;gap:8px}
.panel,.scroll{border:1px solid #d5ded6;background:white;overflow:auto;border-radius:8px;padding:18px}
.scroll{padding:0;margin:10px 0}table{width:100%;border-collapse:collapse;font:13px/1.7 monospace;white-space:nowrap;text-align:right}
th,td{padding:10px 14px;border-bottom:1px solid #e5ebe5}th:first-child,td:first-child{text-align:left}
th{background:#eef2ed}tbody tr:last-child td{border:0}tbody tr:hover{background:#f6f7f4}
#numbers{display:grid;grid-template-columns:repeat(4,1fr);gap:14px}
#numbers b{display:block;font:600 25px/1.5 "SFMono-Regular",monospace}
#curve svg{display:block;width:100%;margin-top:14px}
#curve text{font:11px monospace;fill:#536c65}
#levels{display:flex;gap:8px;flex-wrap:wrap;margin:8px 0}
#levels div{padding:6px 10px;background:#e4f1e8;color:#065d51;border-left:3px solid;border-radius:2px;font:13px/1.7 monospace}
#levels .lost{background:#fbe9df;color:#ab4023}
#risk{border-left:3px solid #c96830;background:#ffefda;padding:11px 14px;margin:14px 0}
.neg{color:#ad4126}.pos,a{color:#06725e}
details{margin:16px 0}summary{cursor:pointer;font-weight:600}
@media(max-width:620px){main{padding:15px 12px}#numbers{grid-template-columns:1fr 1fr}#numbers b{font-size:21px}.panel{padding:12px}button,select{padding:6px 9px}}
</style>
<header><b>Digital Oracle</b><span>趋势与日内交易 / 历史模拟</span></header>
<main>
<h1>翻了几轮，最后保住了几轮？</h1>
<p>600 组规则均未通过全部筛选。以下四组用于比较风险，资金按 USDT 计，每个区间从选定的本金单独起步。</p>
<div class="bar"><button value="10">10 U</button><button value="20">20 U</button>
<select id="span" aria-label="市场与回测期">
<option value="primary">原三币 · 2025.01 至 2026.11</option>
<option value="full">原三币 · 2020.03 至 2026.11</option>
<option value="transfer">新增三币 · 2021 至 2024</option>
<option value="cross_recent">新增三币 · 2025.01 至 2026.11</option>
<option value="cross_full">新增三币 · 2021.01 至 2026.11</option>
</select>
<select id="pick" aria-label="方案"><option value="peak">通道内波动扩张 · 激进对照</option><option value="rounds">多周期动量 · 前日突破</option><option value="robust">月度通道 · 收复均价</option><option value="floor">多周期动量 · 波动扩张</option></select></div>
<div id="risk"></div>
<section class="panel"><div id="numbers"></div><div id="curve"></div>
<div class="note">月末余额采用对数刻度，纵向每一格代表两倍。档位和最高余额按逐笔平仓统计，回撤计入持仓期波动。</div>
<div id="levels"></div><small>绿色代表期末仍在该档以上，橙色代表曾经达到但期末跌回。每个档位只计一次。</small></section>
<h2>不补钱，比较两种资金处理方式</h2>
<p class="note">复投会用账户全部余额计算下一笔仓位。转出对照在余额翻倍后把超出初始本金的部分全部移出模拟账户，不再投入。转出轮次不能当作复利轮次。</p>
<div id="money" class="scroll"></div><p id="cashout" class="note"></p>
<h2>大涨和大跌时的实际表现</h2><p class="note">用 BTC 划分市场，涨跌按 UTC 日线计算。参与天数只计有成交的日子。以下区间可能重叠，未参与日的损益为零。</p>
<div id="stress" class="scroll"></div>
<h2>压力测试</h2><div id="cases" class="scroll"></div>
<div id="rolling"></div>
<h2>换一个起始本金会怎样？</h2>
<p class="note">此表固定为原三币 81 个月，采用当前选择的策略。对照自 2023 年 11 月 2 日起调整 BTC、ETH 最低名义额的影响。只变更这一项历史规则，未还原全部交易所限制。</p>
<div id="dated" class="scroll"></div><p class="note" id="when"></p>
<details><summary>展开 9 至 21 U 相邻本金对照</summary><div id="amounts" class="scroll"></div></details>
<details><summary>数据和口径</summary><p>原三币为 BTC、ETH、SOL。新增三币为 BNB、DOGE、XRP。原三币前 58 个月参与筛选。全期结果包含筛选期，不能当成样本外收益。所有方案均在同一钱包一次只持一仓，UTC 日末平仓。假设单边手续费 5 bp 和滑点 2 bp。1 bp 为万分之一。</p><p>档位只以日内已平仓余额计算，跌回再涨不重复记。收益没有年化。连续月份和滚动区间不能视为独立试验。<a href="README.md">研究说明</a> · <a href="trades.csv">逐笔账本</a> · <a href="sensitivity.csv">本金敏感性</a></p></details>
</main>
<script>
const d=__DATA__, $=id=>document.getElementById(id);
let capital=20;
const n=x=>Number(x).toLocaleString('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2});
const cell=(v,base=capital)=>'<span class="'+(+v>=base?'pos':'neg')+'">'+n(v)+'</span>';
function table(title,rows){return '<table><thead><tr>'+title.split('|').map(v=>'<th>'+v+'</th>').join('')+'</tr></thead><tbody>'+rows.map(r=>'<tr>'+r.map(x=>'<td>'+x+'</td>').join('')+'</tr>').join('')+'</tbody></table>'}
function chart(rows){
 const w=Math.max(258,$('curve').clientWidth),h=275,values=[capital,...rows.map(r=>+r.equity)];
 const log=v=>Math.log2(Math.max(.001,v)/capital);
 const top=Math.max(1,Math.ceil(log(Math.max(...values)))),bottom=Math.min(-1,Math.floor(log(Math.min(...values))));
 const x=i=>55+i*(w-77)/rows.length,y=v=>13+(top-log(v))*225/(top-bottom);
 let svg='<svg viewBox="0 0 '+w+' '+h+'" role="img" aria-label="复投账户月末余额">';
 for(let k=bottom;k<=top;k++){
 const a=capital*2**k;
 svg+='<path d="M51 '+y(a)+' H'+w+'" stroke="'+(k===0?'#bc642d':'#e1e9e2')+'"/><text text-anchor="end" x="46" y="'+(y(a)+4)+'">'+(+a.toFixed(2))+'</text>'}
 svg+='<polyline stroke="#006b59" fill="none" stroke-width="2.1" points="'+values.map((v,i)=>x(i)+','+y(v)).join(' ')+'"/>';
 const step=Math.ceil(rows.length/(w<480?3:7));
 rows.forEach((r,i)=>{
 const xx=x(i+1),t=r.date.slice(2,7);
 if((rows.length-i-1)%step===0)svg+='<text x="'+xx+'" y="263" text-anchor="middle">'+t+'</text>';
 svg+='<circle cx="'+xx+'" cy="'+y(r.equity)+'" r="2.5" fill="#146d5e"><title>'+r.date+' · '+n(r.equity)+' U</title></circle>'});
 $('curve').innerHTML=svg+'</svg>';
}
function render(){
 const group=$('span').value,pick=$('pick').value;
 document.querySelectorAll('button').forEach(b=>b.setAttribute('aria-pressed',+b.value===capital));
 const match=r=>r.window===group&&r.pick===pick&&+r.capital===capital;
 const cases=d.a.filter(match),base=cases.find(r=>r.case==='base'),cy=d.cy.find(r=>match(r)&&r.case==='base');
 const months=d.months.filter(match);
 $('risk').textContent=(group==='full'?'含选参期。':'')+'固定下单门槛。累计 '+base.trades+' 笔，手续费 '+n(base.fees)+' U，模拟强平 '+base.liquidations+' 次，最差单日 '+n(base.worst_day)+'%。';
 $('numbers').innerHTML=[['期末余额',n(base.balance)],['平仓最高余额',n(base.peak)],['达到 / 保留轮数',base.rounds+' / '+base.retained],['最大回撤',n(base.dd)+'%']].map(([k,v])=>'<div><small>'+k+'</small><b>'+v+'</b></div>').join('');
 chart(months);
 $('levels').innerHTML=base.times?base.times.split('|').map((v,i)=>'<div class="'+(i<+base.retained?'':'lost')+'">'+capital*2**(i+1)+' U<br>'+v+'</div>').join(''):'未达到首次翻倍';
 $('money').innerHTML=table('方案|期末交易余额|转出储备|合计|最大回撤',[
 ['持续复投',n(base.balance),'0',cell(base.balance),n(base.dd)+'%'],['翻倍转出',n(cy.wallet),n(cy.reserve),cell(cy.balance),n(cy.dd)+'%']]);
 $('cashout').textContent='翻倍转出完成 '+cy.cycles+' 轮。转出路径的回撤按储备与账户的合计权益计算。';
 const names={rally:'日涨 ≥ 5%',selloff:'日跌 ≥ 5%',ordinary:'日涨跌 < 5%',up30:'30 日涨 ≥ 20%',down30:'30 日跌 ≥ 20%',range30:'30 日涨跌 ≤ 5%'};
 $('stress').innerHTML=table('BTC 行情|参与 / 总天数|盈利天数|参与日均变化|最差日（含空仓）|日期|累计净额 U',d.regimes.filter(match).map(r=>[names[r.regime],r.exposed+' / '+r.n,r.wins,r.mean?n(r.mean)+'%':'—',+r.exposed?n(r.worst)+'%':'—',+r.exposed?r.worst_date:'—',cell(r.net,0)]));
 const tests={base:'基准',delay:'晚 5 分钟',cost:'单边滑点 7 bp',stress:'延迟 + 高滑点',minimum20:'下单门槛至少 20 U'};
 $('cases').innerHTML=table('情景|复投期末 U|复投最高 U|最大回撤|保留轮数|转出后合计 U',cases.map(r=>[tests[r.case],cell(r.balance),n(r.peak),n(r.dd)+'%',r.retained,cell(d.cy.find(v=>match(v)&&v.case===r.case).balance)]));
 const win=['full','primary'].includes(group)?'full':'cross_full';
 const roll=d.rolling.find(r=>r.window===win&&r.pick===pick&&+r.capital===capital);
 $('rolling').innerHTML='<p>同币组全期每月重新选起点，连续跑 12 个月，共 '+roll.n+' 个相互重叠的区间。盈利 '+roll.profit+' 个，期末至少两倍 '+roll.double+' 个，至少四倍 '+roll.four+' 个。期末余额中位数 '+n(roll.mid)+' U。</p>';
 const hist=d.s.filter(r=>r.pick===pick&&r.dated==='1'&&+r.capital===capital);
 const baseHistory=hist.find(r=>r.harvest==='1'&&r.case==='base');
 $('dated').innerHTML=table('历史门槛 · 81 个月|复投期末|复投最大回撤|转出轮数|交易余额|已转出|转出后合计',hist.filter(r=>r.harvest==='0').map(r=>{
  const c=hist.find(v=>v.harvest==='1'&&v.case===r.case);
  return [tests[r.case],cell(r.balance),n(r.dd)+'%',c.cycles,n(c.wallet),n(c.reserve),cell(c.balance)]}));
 $('when').textContent=baseHistory.sweep_dates?'历史门槛基准情景转出日　'+baseHistory.sweep_dates.split('|').join(' · '):'历史门槛基准情景没有完成转出。';
 const s=d.s.filter(r=>r.pick===pick&&r.harvest==='0');
 $('amounts').innerHTML=table('初始 U|固定门槛|按日期调整|按日期调整＋高滑点',s.filter(r=>r.dated==='0').map(r=>{
 const val=c=>s.find(v=>v.capital===r.capital&&v.dated==='1'&&v.case===c);
 return [r.capital,cell(r.balance,+r.capital),cell(val('base').balance,+r.capital),cell(val('cost').balance,+r.capital)]}));
}
document.querySelectorAll('button').forEach(b=>b.onclick=()=>{capital=+b.value;render()});
document.querySelectorAll('select').forEach(s=>s.onchange=render);
window.addEventListener('resize',render);render();
</script></html>"""


if __name__=="__main__":
    render()
