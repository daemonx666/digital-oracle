"""Reconcile saved ledgers and build the offline event research report."""
import csv
import json
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]/"research"/"perp"/"extreme"


def read(name):
    with (ROOT/(name+".csv")).open(encoding="utf-8") as f:
        return list(csv.DictReader(f))


def key(r):
    return tuple(r[k] for k in ("window","rule","capital","case"))


def validate(audit,months,fills):
    accounts={key(r):r for r in audit}
    groups=defaultdict(list)
    tx=defaultdict(list)
    for r in fills:
        tx[key(r),r["month"]].append(r)
    for r in months:
        groups[key(r)].append(r)
    assert len(accounts)==len(audit) and accounts.keys()==groups.keys()
    for k,rows in groups.items():
        summary=accounts[k]
        balance=float(summary["capital"])
        reserve=0.
        assert len(rows)==int(summary["n"])
        assert sum(float(r["reset"])>=2*float(summary["capital"]) for r in rows)==int(summary["reset2"])
        for r in rows:
            if k[-1] in ("base","withdraw"):
                part=tx.pop((k,r["month"]),[])
                assert len(part)==int(r["count"])
                last=-1
                for t in part:
                    assert last<int(t["opened"])<int(t["closed"])
                    last=int(t["closed"])
                    assert abs(balance-float(t["before"]))<.00001
                    balance=float(t["after"])
                    assert abs(balance-float(t["before"])-float(t["net"]))<.00001
                if r["reason"]=="cashout":
                    assert reserve==0 and balance>=2*float(summary["capital"])
                    reserve=float(summary["capital"])
                    balance-=reserve
                assert abs(balance-float(r["balance"]))<.00001
                assert abs(balance+reserve-float(r["wealth"]))<.00001
        assert abs(float(rows[-1]["wealth"])-float(summary["wealth"]))<.00001
    assert not tx


def build():
    accounts=read("audit")+read("basis_wallet")
    months=read("months")+read("basis_months")
    fills=read("fills")+read("basis_fills")
    validate(accounts,months,fills)
    for r in accounts:
        if r["case"]!="base":
            continue
        by_coin=defaultdict(float)
        for t in fills:
            if key(t)==key(r):
                by_coin[t["symbol"]]+=float(t["net"])
        assert abs(sum(by_coin.values())+float(r["capital"])-float(r["wallet"]))<.001
        r["coins"]=dict(by_coin)
    data=dict(a=accounts,m=[r for r in months if r["window"] in ("original","other")
                           and r["case"] in ("base","withdraw")],e=read("edges"))
    payload=json.dumps(data,ensure_ascii=False,separators=(",",":")).replace("</","<\\/")
    (ROOT/"report.html").write_text(PAGE.replace("__PAYLOAD__",payload),encoding="utf-8")
    print(len(accounts),"cases",len(months),"months",len(fills),"fills")


PAGE="""<!doctype html>
<html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>极端行情研究 · Digital Oracle</title>
<style>
*{box-sizing:border-box}body{background:#f5f4ed;color:#142e2a;font:15px/1.65 "PingFang SC","Microsoft YaHei",sans-serif;margin:0}
main{max-width:1080px;margin:auto;padding:26px 20px 72px}
header,.row,.tools{display:flex;align-items:center;flex-wrap:wrap;gap:10px;justify-content:space-between}
header{background:#132f2b;padding:14px max(18px,calc((100% - 1040px)/2));color:#fff}header b{font:600 21px Georgia}header span{font:13px monospace;color:#ffd196}
h1{font-size:clamp(25px,4vw,38px);line-height:1.3;letter-spacing:-.7px;margin:6px 0}
h2{font-size:20px;margin:25px 0 8px}p{margin:8px 0}
.small,small{color:#576b64;font-size:13px}
.tools{justify-content:start;margin:20px 0 14px}
button,select{font:inherit;color:inherit;padding:8px 12px;border-radius:5px;background:white;border:1px solid #becac2;cursor:pointer;max-width:100%}
button[aria-pressed=true]{background:#194e46;color:white;border-color:#194e46}
.pane,.scroll{background:white;border:1px solid #d6ded4;border-radius:8px}
.scroll{overflow:auto;margin:12px 0}.pane{padding:20px}
#numbers{display:grid;grid-template-columns:repeat(4,1fr);gap:10px}
#numbers b{display:block;font:600 25px/1.55 "SFMono-Regular",monospace}
svg{display:block;width:100%;margin:14px 0 8px}svg text{font:12px monospace;fill:#546c65}
.legend{font-size:13px;display:flex;flex-wrap:wrap;gap:16px}.legend span:before{content:"";display:inline-block;width:16px;height:3px;vertical-align:middle;background:currentColor;margin-right:6px}
#summary{margin-top:16px;padding:12px 16px;background:#fff2dd;border-left:3px solid #bc5e22}
table{width:100%;font:13px/1.6 monospace;white-space:nowrap;text-align:right;border-collapse:collapse}
td,th{padding:10px 12px;border-bottom:1px solid #e1e7e2}th{background:#ebf0e9}td:first-child,th:first-child{text-align:left}
tr:last-child td{border:0}tr:hover{background:#f2f6f4}
.pos,a{color:#006d59}.neg{color:#ad4323}summary{cursor:pointer;font-weight:bold}
details{margin-top:17px}#coins{display:flex;flex-wrap:wrap;gap:18px;font:14px monospace;margin:16px 0}
@media(max-width:620px){main{padding:16px 13px 50px}#numbers{grid-template-columns:1fr 1fr}#numbers b{font-size:21px}.pane{padding:14px}.legend{gap:9px}.row h2{margin-bottom:0}}
</style>
<header><b>Digital Oracle</b><span>2025.12 — 2026.11 / USDT</span></header>
<main>
<h1>极端行情之后，资金还剩多少？</h1>
<p>72 组规则没有一组通过全部筛选。下表比较两个预先锁定的方案和一个事后发现的信号。所有结果均为历史模拟。</p>
<div class="tools"><button value="10">10 U</button><button value="20">20 U</button>
<select id="group" aria-label="币种组合"><option value="original">BTC · ETH · SOL</option><option value="other">BNB · DOGE · XRP</option></select>
<select id="rule" aria-label="策略"><option value="jump">急涨跌延续</option><option value="wave">连续成交冲击延续</option><option value="basis">偏离标记价反转 · 事后</option></select></div>
<section class="pane">
<div id="numbers"></div><div id="plot"></div><div class="legend" id="legend"></div>
<div id="summary"></div>
<p class="small">折线为每月末余额。最大回撤按持仓期间的标记价估算，可能比月末折线上的回撤大。按月重置只用于统计，其他路径均不补钱。</p>
</section>
<h2>收益来自哪些币种？</h2>
<div id="coins"></div><p class="small">按连续账户每笔净盈亏归属币种。三个合约共用一个钱包，不能据此推算只交易其中一个币种的收益。</p>
<div class="scroll" id="stress"></div>
<details><summary>查看逐月余额和交易次数</summary><div id="ledger" class="scroll"></div></details>
<h2>换一段行情，反转还有效吗？</h2>
<p>成交价明显偏离标记价后的反向信号是事后发现的。早期四段模拟都以 BTC、ETH、SOL 为对象，各段独立起步，期间不追加资金。</p>
<div id="past" class="scroll"></div>
<div class="row"><h2>单次信号方向检验</h2><select id="horizon" aria-label="持有时长"><option value="1">1 小时</option><option value="4">4 小时</option><option value="12" selected>12 小时</option></select></div>
<p class="small">假设每个信号都可以独立成交，在固定时间退出。允许信号重叠，未加杠杆或止损，未限制下单金额。单位为基点，100 bp = 1%。结果不能直接相加当作账户收益。</p>
<div class="scroll" id="edges"></div>
<p class="small">三根连续主动成交冲击只用价量数据识别，未取得逐笔强平记录。跨市场复核使用不同币种、相同月份。费用和最小下单额按模型假设计算，未接入交易账户。<a href="README.md">研究方法</a> · <a href="audit.csv">复核明细</a> · <a href="fills.csv">逐笔账本</a></p>
</main>
<script>
const d=__PAYLOAD__, $=id=>document.getElementById(id);
const f=v=>(+v).toFixed(2),paint=(v,k=0)=>'<span class="'+(+v<k?'neg':'pos')+'">'+f(v)+'</span>';
let capital=10;
const table=(heads,rows)=>'<table><thead><tr>'+heads.split('|').map(v=>'<th>'+v+'</th>').join('')+'</tr></thead><tbody>'+rows.map(r=>'<tr>'+r.map(v=>'<td>'+v+'</td>').join('')+'</tr>').join('')+'</tbody></table>';
function chart(series,months){
 const w=Math.max(258,$('plot').clientWidth),max=Math.ceil(Math.max(...series.flatMap(s=>s[2]))/5)*5;
 const x=i=>37+(w-49)*i/12,y=v=>215-v*200/max;
 let svg='<svg role="img" aria-label="十二个月余额变化" viewBox="0 0 '+w+' 246">';
 for(let i=0;i<5;i++){
 const v=max*i/4;
 svg+='<path d="M35 '+y(v)+' H'+w+'" stroke="#dbe4dd"/><text x="1" y="'+(y(v)+4)+'">'+Number(v.toFixed(1))+'</text>'}
 svg+='<path d="M35 '+y(capital)+' H'+w+'" stroke="#84948f" stroke-dasharray="3 4"/>';
 months.forEach((r,i)=>{if(w>440||i%2)svg+='<text x="'+x(i+1)+'" text-anchor="middle" y="237">'+r.month.slice(5)+'</text>'});
 for(const [title,color,values] of series){
 svg+='<polyline stroke="'+color+'" fill="none" stroke-width="2.4" points="'+values.map((v,i)=>x(i)+','+y(v)).join(' ')+'"/>';
 values.forEach((v,i)=>svg+='<circle cx="'+x(i)+'" cy="'+y(v)+'" r="3" fill="'+color+'"><title>'+title+' '+f(v)+'</title></circle>')}
 $('plot').innerHTML=svg+'</svg>';
 $('legend').innerHTML=series.map(([k,c])=>'<span style="color:'+c+'">'+k+'</span>').join('');
}
function render(){
 const group=$('group').value,rule=$('rule').value;
 document.querySelectorAll('button').forEach(b=>b.setAttribute('aria-pressed',+b.value===capital));
 const match=r=>+r.capital===capital&&r.window===group&&r.rule===rule;
 const audit=d.a.filter(match),base=audit.find(r=>r.case==='base'),months=d.m.filter(match);
 const rows=months.filter(r=>r.case==='base'),withdraw=months.filter(r=>r.case==='withdraw');
 $('numbers').innerHTML=[['连续期末',f(base.wallet)+' U'],['最大回撤',f(base.dd)+'%'],['连续翻倍月',base.carry_hits+' / 12'],['重置翻倍月',base.reset2+' / 12']].map(([k,v])=>'<div><small>'+k+'</small><b>'+v+'</b></div>').join('');
 const series=[['每月重置','#b15b2d',[capital,...rows.map(r=>+r.reset)]],['连续交易','#00735f',[capital,...rows.map(r=>+r.balance)]]];
 if(withdraw.length)series.push(['取回本金后合计','#395eb6',[capital,...withdraw.map(r=>+r.wealth)]]);
 chart(series,rows);
 $('summary').textContent='每月重置后有 '+base.half+' 个月亏损至少一半。连续账户累计平仓 '+base.trades+' 笔，手续费 '+f(base.fees)+' U。'+(withdraw.length?'首次平仓余额达初始本金两倍后转出原本金的对照，期末合计 '+f(withdraw.at(-1).wealth)+' U。':'反转规则为事后探索，不参与预选。');
 const names=group==='original'?['BTC','ETH','SOL']:['BNB','DOGE','XRP'];
 $('coins').innerHTML=names.map(n=>'<span>'+n+' '+paint(base.coins[n+'USDT']||0)+' U</span>').join('');
 const types={base:'基准',cost:'提高滑点',delay:'延迟 5 分钟',minimum20:'最低名义额至少 20 U',withdraw:'取回本金对照'};
 $('stress').innerHTML=table('情景|账户余额|转出|合计|最大回撤|模拟强平',audit.map(r=>[types[r.case],f(r.wallet),f(r.reserve),paint(r.wealth,capital),r.dd?f(r.dd)+'%':'—',r.liqs]));
 $('ledger').innerHTML=table('月份|重置余额|连续余额|连续最低权益|平仓数|转出后合计',rows.map((r,i)=>[r.month,f(r.reset),f(r.balance),f(r.low),r.count,withdraw[i]?f(withdraw[i].wealth):'—']));
 const periods={'2021':'2021 全年','2022H1':'2022 上半年','2022-23':'2022.11 – 2023.10','2023-25':'2023.12 – 2025.11',original:'原三币 · 近 12 个月',other:'新增三币 · 近 12 个月'};
 $('past').innerHTML=table('反转模拟区间|期末 U|最大回撤|连续翻倍月|平仓数',d.a.filter(r=>r.rule==='basis'&&r.case==='base'&&+r.capital===capital).map(r=>[periods[r.window],paint(r.wallet,capital),f(r.dd)+'%',r.carry_hits+' / '+r.n,r.trades]));
 const events=d.e.filter(r=>r.window===group&&r.hours===$('horizon').value).sort((a,b)=>b.net_bp-a.net_bp);
 $('edges').innerHTML=table('事件|次数|毛均值|净均值|净中位数|去最佳 5 次|高滑点净均值',events.map(r=>[r.name,r.n,...[r.gross_bp,r.net_bp,r.median_bp,r.ex_top5_bp,r.high_cost_bp].map(v=>paint(v))]));
}
document.querySelectorAll('button').forEach(b=>b.onclick=()=>{capital=+b.value;render()});
document.querySelectorAll('select').forEach(s=>s.onchange=render);
window.addEventListener('resize',render);render();
</script></html>"""


if __name__=="__main__":
    build()
