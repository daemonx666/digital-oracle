"""Render a stand-alone local report, without scripts or requests to other hosts."""
import csv
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]/"research"/"perp"/"protection"


def validate(data):
    """Check that baseline, individual fills, monthly balances and reserves reconcile."""
    with (ROOT.parent/"small"/"lock_profit.csv").open(encoding="utf8") as f:
        previous=list(csv.DictReader(f))
    for r in data["audit"]:
        if (r["case"]=="base" and r["window"]=="recent" and r["policy"]=="legacy"
                and (r["capital"],r["rule"]) in [("10","push"),("20","nr7")]):
            orig=next(x for x in previous if x["group"]=="recent" and x["capital"]==r["capital"]
                      and x["target"]=="2" and x["loss_pause"]=="0")
            assert all(r[k]==orig[k] for k in ("x2","half","carry"))
            assert abs(float(orig["median"])*float(r["capital"])-float(r["middle"]))<.00002
    with (ROOT/"trades.csv").open(encoding="utf8") as f:
        trades=list(csv.DictReader(f))
    def key(r):
        return tuple(r[k] for k in ("window","capital","rule","policy","case"))
    balances={}
    for row in data["months"]:
        group=key(row)
        balance=balances.get(group,float(row["capital"]))
        tx=[t for t in trades if key(t)==group and t["month"]==row["month"]]
        assert len(tx)==int(row["carry_count"])
        for t in tx:
            assert abs(float(t["before"])-balance)<1e-5
            balance=float(t["after"])
            assert abs(balance-float(t["net"])-float(t["before"]))<1e-5
            assert int(t["opened"])<int(t["closed"])
        assert abs(balance-float(row["balance"]))<1e-5
        balances[group]=balance
    for r in data["audit"]:
        if key(r) in balances:
            assert abs(float(r["carry"])-balances[key(r)])<1e-5
    reserves={}
    for r in data["reserve"]:
        amount=float(r["withdrawn"])
        assert amount in (0,float(r["capital"])) and amount>=reserves.get(key(r),0)
        assert abs(float(r["total"])-float(r["remaining"])-amount)<1e-5
        reserves[key(r)]=amount


def render():
    data={"locked":json.loads((ROOT/"locked.json").read_text())}
    for name in ("audit","reserve","months"):
        with (ROOT/(name+".csv")).open(encoding="utf8") as f:
            data[name]=list(csv.DictReader(f))
    validate(data)
    payload=json.dumps(data,ensure_ascii=False,separators=(",",":")).replace("</","<\\/")
    (ROOT/"report.html").write_text(PAGE.replace("__DATA__",payload),encoding="utf8")


PAGE="""<!doctype html>
<html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>小本金复核 · Digital Oracle</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f6f5ee;color:#172f2d;font:15px/1.65 "PingFang SC","Microsoft YaHei",sans-serif}
header,.row{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:12px}
header{background:#142d2a;color:#f9f6ed;padding:14px max(18px,calc((100% - 1060px)/2))}
header b{font:600 21px Georgia}header span{color:#fbc589;font-size:13px}
main{max-width:1100px;padding:28px 20px 60px;margin:auto}
h1{font-size:clamp(26px,3vw,38px);line-height:1.3;letter-spacing:-.8px;margin:4px 0}
p{margin:8px 0}h2{font-size:19px;margin:24px 0 8px}
.controls{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin:22px 0 14px}
button,select{font:inherit;border-radius:5px;padding:7px 13px;border:1px solid #b8c8bf;background:white;color:inherit;cursor:pointer;max-width:100%}
button[aria-pressed=true]{background:#1b5148;color:white;border-color:#1b5148}
.box,.scroll{border-radius:9px;border:1px solid #d5dfd7;background:#fff;overflow:auto}
.box{padding:18px}.scroll{margin-top:12px}
.metrics{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:14px}
.metrics b{display:block;font:600 26px/1.6 "SFMono-Regular",monospace}
small,.note{font-size:13px;color:#566361}
#chart svg{width:100%;display:block;margin:14px 0 2px}
#chart text{font:12px monospace;fill:#536461}
#legend{display:flex;gap:16px;font-size:13px;flex-wrap:wrap}
#legend span{display:inline-flex;align-items:center;gap:6px}
#legend i{width:15px;height:4px}
table{border-collapse:collapse;width:100%;text-align:right;font:13px/1.75 monospace;white-space:nowrap}
td,th{padding:8px 12px;border-bottom:1px solid #e4e9e3}
td:first-child,th:first-child{text-align:left}
th{background:#eef2eb}tr:last-child td{border:0}tbody tr:hover{background:#f4f7f3}
.negative{color:#b6411d}.positive{color:#087258}
.callout{border-left:3px solid #ba6326;padding:9px 14px;background:#fff4e2;margin:17px 0}
details{margin-top:24px;border-top:1px solid #cad4c9;padding-top:14px}
summary{cursor:pointer;font-weight:bold}a{color:#096953}
@media(max-width:650px){main{padding:18px 13px}.metrics{grid-template-columns:1fr 1fr}.metrics b{font-size:22px}.box{padding:13px}button,select{padding:6px 10px}#legend{gap:9px}}
</style>
<header><b>Digital Oracle</b><span>永续合约历史模拟　/　小本金复核</span></header>
<main>
<h1>翻倍之后，还能留下多少？</h1>
<p>每种本金筛选了 64 组。没有一组同时达到翻倍频率、连续收益、回撤和成本要求。以下两组只用于复核。</p>
<div class="controls"><button value="10">10 U</button><button value="20">20 U</button>
<select aria-label="选择区间" id="window"><option value="recent">近期回放 · 2026 年 3—11 月</option><option value="blind">独立复核 · 2021 年全年</option></select></div>
<div class="row"><strong id="pick"></strong><small>一次入金 · 不补钱 · 单位 USDT</small></div>
<section class="box">
<div class="metrics" id="metrics"></div>
<div id="chart"></div>
<div id="legend"></div>
</section>
<div id="cashout" class="callout"></div>
<p class="note">取回本金对照为事后追加。首次平仓余额达到初始本金两倍时，模拟转出原本金并暂停到次月。转出部分不再参与交易，未计转账成本。</p>
<h2>成本与资金管理对照</h2>
<p class="note">每笔成交的滑点从 2 bp 提高到 7 bp，手续费仍为每边 5 bp。压力测试重新模拟成交，结果会随下单门槛和交易次序改变。</p>
<div class="scroll" id="cost"></div>
<h2>逐月资金记录</h2>
<p class="note">“重置”代表每个月都重新提供一笔本金。“连续”按上月底余额继续，单月翻倍以每月月初余额为基准。</p>
<div class="scroll" id="monthly"></div>
<h2>保持上一轮入场信号，只换保护机制</h2>
<div id="policies" class="scroll"></div>
<details><summary>实验口径与限制</summary>
<p>2023 年 12 月至 2026 年 2 月和 2022 年 11 月至 2023 年 10 月用于筛选。近期九个月在此前研究中用过。2021 年数据在候选确定后才计算收益，属于跨时期复核，不能等同于未来表现。</p>
<p>BTC、ETH、SOL 共用一个模拟钱包。用 5 分钟成交价和标记价，按历史资金费计费，维持保证金率假设为 1%。最低名义额假设为 100、20、5 U，未逐日还原个人交易权限、下单规则、深度和强平分档。</p>
<p>最大回撤比较此前权益峰值与后续持仓期最差标记价，可能包含已离场后的同根波动。报告没有任何下单功能。<a href="README.md">复现说明</a> · <a href="trades.csv">逐笔明细</a> · <a href="reserve.csv">转出本金对照</a></p></details>
</main>
<script>
const d=__DATA__, $=id=>document.getElementById(id);
const fmt=n=>Number(n).toFixed(2), tick=v=>'<span class="'+(v>=capital?'positive':'negative')+'">'+fmt(v)+'</span>';
const titles={nr7:'七线最窄后突破',push:'顺势放量延续'},pol={legacy:'原策略',lock:'利润回撤暂停',partial:'分批止盈',reduce:'连亏降仓',cool:'连亏冷静期',guard:'月度风险预算',defense:'组合保护',scaleout:'组合保护＋分批止盈'};
let capital=20;
function table(head,rows){
 return '<table><thead><tr>'+head.split('|').map(x=>'<th>'+x+'</th>').join('')+'</tr></thead><tbody>'+rows.map(r=>'<tr>'+r.map(v=>'<td>'+v+'</td>').join('')+'</tr>').join('')+'</tbody></table>';
}
function plot(series,months){
 const width=Math.max(264,$('chart').clientWidth), height=235,top=18,bot=height-29;
 const upper=Math.ceil(Math.max(...series.flatMap(s=>s[2]))/5)*5;
 const x=i=>39+(width-52)*i/months.length,y=v=>bot-v/upper*(bot-top);
 let svg='<svg role="img" aria-label="连续账户的月末余额" viewBox="0 0 '+width+' '+height+'">';
 for(let i=0;i<=4;i++){
   const val=i*upper/4;
   svg+='<text x="0" y="'+(y(val)+4)+'">'+Number(val.toFixed(1))+'</text><path stroke="#dce5dd" d="M37 '+y(val)+' H'+width+'"/>';
 }
 svg+='<path stroke="#83958c" stroke-dasharray="3 4" d="M37 '+y(capital)+' H'+width+'"/>';
 months.forEach((m,i)=>{if(width>430||i%2===1)svg+='<text x="'+x(i+1)+'" text-anchor="middle" y="227">'+m.month.slice(5)+'</text>'});
 for(const [label,color,values] of series){
   svg+='<polyline stroke="'+color+'" stroke-width="2.5" fill="none" points="'+values.map((v,i)=>x(i)+','+y(v)).join(' ')+'"/>';
   values.forEach((v,i)=>{svg+='<circle r="3" fill="'+color+'" cx="'+x(i)+'" cy="'+y(v)+'"><title>'+label+' '+fmt(v)+' U</title></circle>'});
 }
 $('chart').innerHTML=svg+'</svg>';
 $('legend').innerHTML=series.map(s=>'<span><i style="background:'+s[1]+'"></i>'+s[0]+'</span>').join('');
}
function render(){
 const w=$('window').value, filter=r=>r.window===w&&+r.capital===capital;
 document.querySelectorAll('button').forEach(b=>b.setAttribute('aria-pressed',+b.value===capital));
 const p=d.locked.find(r=>r.capital===capital),old=capital===10?'push':'nr7';
 const a=d.audit.filter(filter),months=d.months.filter(filter),reserve=d.reserve.filter(filter);
 const base=a.find(r=>r.policy===p.policy&&r.rule===p.rule&&r.case==='base');
 const same=r=>r.policy===p.policy&&r.rule===p.rule;
 const path=months.filter(same),prev=months.filter(r=>r.policy==='legacy'),safe=reserve.filter(r=>same(r)&&r.case==='base');
 const last=safe.at(-1);
 $('pick').textContent=titles[p.rule]+' · '+pol[p.policy]+'　对照：'+titles[old];
 $('metrics').innerHTML=[['原策略期末',fmt(prev.at(-1).balance)+' U'],['复核方案期末',fmt(base.carry)+' U'],['复核最大回撤',fmt(base.carry_dd)+'%'],['连续账户翻倍月',base.carry_hits+' / '+base.n]].map(r=>'<div><small>'+r[0]+'</small><b>'+r[1]+'</b></div>').join('');
 plot([['原策略','#aa4d2b',[capital,...prev.map(r=>+r.balance)]],['复核方案','#00705c',[capital,...path.map(r=>+r.balance)]],['转出后合计','#4165af',[capital,...safe.map(r=>+r.total)]]],path);
 $('cashout').textContent=last.withdrawal_month?'事后对照 · '+last.withdrawal_month+' 取回 '+last.withdrawn+' U，期末交易余额 '+fmt(last.remaining)+' U，合计 '+fmt(last.total)+' U。':'事后对照 · 未达到转出门槛。';
 $('cost').innerHTML=table('情景|连续期末|最大回撤|重置翻倍月|转出金额|转出后合计',a.filter(same).map(r=>{
   const s=reserve.filter(t=>same(t)&&t.case===r.case).at(-1);
   return [{base:'基准',cost:'高滑点',min5:'最低名义额统一 5 U'}[r.case],tick(r.carry),fmt(r.carry_dd)+'%',r.x2+' / '+r.n,s?s.withdrawn:'—',s?tick(s.total):'—']}));
 $('monthly').innerHTML=table('月份|原策略连续|复核连续|当月最低权益|转出后合计|复核重置|连续账户成交笔数',path.map((r,i)=>[r.month,tick(prev[i].balance),tick(r.balance),fmt(r.carry_low),tick(safe[i].total),tick(r.reset),r.carry_count]));
 $('policies').innerHTML=table('保护机制|连续期末|最大回撤|重置翻倍月|重置腰斩月',a.filter(r=>r.rule===old&&r.case==='base').map(r=>[pol[r.policy],tick(r.carry),fmt(r.carry_dd)+'%',r.x2,r.half]));
}
document.querySelectorAll('button').forEach(b=>b.onclick=()=>{capital=+b.value;render()});
$('window').onchange=render;window.addEventListener('resize',render);render();
</script></html>"""


if __name__=="__main__":
    render()
