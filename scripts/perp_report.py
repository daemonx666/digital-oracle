"""Generate self-contained, offline HTML from simulation ledgers."""
import csv
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]/"research"/"perp"


def rows(rel):
    with (ROOT/rel).open(encoding="utf-8") as f:
        return list(csv.DictReader(f))


def make():
    selected=[r for r in rows("small/audit.csv")]
    months=rows("small/months.csv")
    locked=json.loads((ROOT/"small/locked.json").read_text())
    table={}
    for phase in ["dev","validation","test"]:
        for r in rows(phase+".csv"):
            if r["rule"]=="basket":
                continue
            key=(r["rule"],r["period"],r["exit"])
            table.setdefault(key,dict(name=r["name"],period=r["period"],profile=r["exit"]))[phase]=[
                round(float(r[k]),2) for k in ["pct","adverse_dd","stress","trades"]]
    dataset=dict(target=rows("small/lock_profit.csv"),selected=selected,months=months,locked=locked,rules=list(table.values()))
    page=TEMPLATE.replace("__DATA__",json.dumps(dataset,ensure_ascii=False).replace("</","<\\/"))
    (ROOT/"report.html").write_text(page,encoding="utf-8")


TEMPLATE="""<!doctype html>
<html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>小额永续合约研究 · Digital Oracle</title>
<style>
*{box-sizing:border-box}body{background:#f6f5ee;color:#172f2d;font:15px/1.65 "PingFang SC","Microsoft Yahei",sans-serif;margin:0}
main{max-width:1120px;margin:auto;padding:30px 20px 70px}header,.flex{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap}
header{background:#142d2a;color:white;padding:14px max(20px,calc((100% - 1080px)/2))}header b{font:600 21px Georgia}header small{color:#fbc589}
h1{font-size:clamp(25px,4vw,39px);letter-spacing:-1px;line-height:1.2}h2{font-size:21px;margin:28px 0 9px}p{margin:8px 0}
small,.muted{font-size:13px;color:#5d6b66}button,select{border:1px solid #bbc7bf;border-radius:5px;background:#fff;padding:9px 13px;color:inherit;font:inherit;cursor:pointer}
button[aria-pressed=true]{background:#1b5148;color:white;border-color:#1b5148}section,.scroll{background:white;border:1px solid #dadfd6;border-radius:10px;margin:12px 0;overflow:auto}
section{padding:18px}table{border-collapse:collapse;white-space:nowrap;width:100%;text-align:right;font:13px/1.6 ui-monospace,monospace}
th,td{padding:10px 12px;border-bottom:1px solid #e7eae4}th{position:sticky;top:0;background:#f1f4ed}tr:last-child td{border-bottom:0}th:first-child,td:first-child{text-align:left}
.up{color:#076e58}.down{color:#b14120}.main{background:#fff2dd}.tag{font:12px ui-monospace,monospace;letter-spacing:1px}
.cards{display:grid;grid-template-columns:repeat(4,1fr);gap:16px}.cards b{font:600 24px/1.6 ui-monospace,monospace;display:block}
#chart{display:grid;grid-auto-columns:minmax(32px,1fr);grid-auto-flow:column;gap:7px;min-width:320px;margin:18px 0 4px}
.month{display:flex;flex-direction:column;text-align:center;font:12px/1.6 ui-monospace,monospace}.bar{height:145px;display:flex;flex-direction:column;justify-content:end;border-bottom:1px solid #476f66;background:#f6f7f4}
.bar div{background:#11846c}.bar div.down{background:#d36745}.bar div.hit{background:#0c4942}
#all{max-height:430px}details{border-top:1px solid #ccc;padding:15px 0;margin-top:22px}summary{font-weight:600;cursor:pointer}select{max-width:100%}
@media(max-width:640px){.cards{grid-template-columns:1fr 1fr}main{padding:14px}section{padding:12px}.cards b{font-size:20px}}
</style>
<header><b>Digital Oracle</b><small>永续合约　/　历史模拟　/　USDT</small></header>
<main>
<div class="flex"><h1>一个月能翻倍，能撑过几个月？</h1><div id="funds"><button value="10">10 U</button> <button value="20">20 U</button></div></div>
<p>每月从同一本金重启，统计月底余额。连续账户只投入一次，中间不补钱。两种结果分开看。</p>
<div class="flex"><h2 id="heading">预先选定的组合</h2><select id="range" aria-label="复核区间"><option value="extra">独立复核 · 2022 年 1—6 月</option><option value="recent">近期复核 · 2026 年 3—11 月</option></select></div>
<p id="pick"></p>
<section><div class="cards" id="cards"></div><div id="chart"></div><small>柱高表示每月重置后的期末余额倍数，深绿为两倍以上，红色为亏损。数字按未四舍五入的余额判定。</small></section>
<div class="scroll" id="ledger"></div>
<h2>同一区间的四档风险</h2><p class="muted">每档从 194 组中按筛选期月底翻倍次数排序，同分时优先较少腰斩、较高中位数、较低回撤。底色标出筛选期第一名。强平列为发生过模拟强平的月份。</p>
<div class="scroll" id="risks"></div>
<p class="muted">初筛为 2023 年 12 月至 2026 年 2 月，共 27 个月。近期复核行情已用于上一轮常规研究，独立复核使用此前未参与选参的 2022 年上半年。不同市场环境不能简单合并成未来概率。</p>
<h2>达到目标后，当月停止交易</h2>
<p class="muted" id="lockInfo"></p><div class="scroll" id="lock"></div>
<p class="muted">止盈按平仓后余额检查，可能超过目标或跌穿暂停线。连续账户用上月余额作为新基数，每月重新计算目标，不补钱。该对照实验在查看过近期数据后追加，只作探索。</p>
<details><summary>小额模拟的约束与局限</summary>
<p>BTC、ETH、SOL 三币共用钱包，一次一仓，同时有信号时按 BTC、ETH、SOL 顺序尝试。每笔用余额固定比例作逐仓保证金，浮亏可触发强平。单边手续费 5 bp、滑点 2 bp，按标记价估算资金费。压力测试把滑点改为 7 bp。以 5 分钟判断强平、止损、止盈，冲突按此顺序。强平损失全笔保证金及开仓费，维持保证金率统一假设为 1%。</p>
<p>R1 至 R4 的名义敞口上限约为钱包的 5、10、18、30 倍。假设最低名义额为 100、20、5 USDT，数量步长为 0.001、0.001、0.01。未核实全历史规则或个人杠杆权限。余额不足按连最低名义金额也无法覆盖统计，不包含因步长而漏掉的订单。未模拟盘口深度、撮合队列或断线。</p>
<p>退出档位按止损、止盈、最长持仓列示。A 为 1% / 2% / 4 小时，B 为 1.6% / 4% / 12 小时，C 为 2% / 5% / 18 小时，D 为 1.2% / 3% / 8 小时。</p></details>
<div class="flex"><h2>常规仓位实验 · 194 组</h2><select id="sort" aria-label="排序"><option value="0">按验证期收益</option><option value="1">按验证期回撤</option><option value="2">按压力测试净额</option></select></div>
<p>下表使用 10,000 U 本金和每币 1,000 U 固定名义仓位，与小额实验分开。最后 9 个月排序属于事后观察。事先锁定的前三组等权组合在此期间亏损 2.46%。</p>
<div class="scroll" id="all"></div>
<p class="muted">数据来自 Binance USD-M 公开归档。历史模拟不能保证未来收益。此页面无交易功能。</p>
</main>
<script>
const data=__DATA__, $=id=>document.getElementById(id);
let capital=10;
const num=x=>Number(x).toFixed(2);
const col=x=>x<0?'down':'up';
const fmt=x=>'<span class="'+col(x)+'">'+num(x)+'</span>';
function table(head,rows){
 return '<table><thead><tr>'+head.split('|').map(x=>'<th>'+x+'</th>').join('')+'</tr></thead><tbody>'+rows.map(r=>'<tr class="'+(r.primary?'main':'')+'">'+r.map(x=>'<td>'+x+'</td>').join('')+'</tr>').join('')+'</tbody></table>';
}
function show(){
 document.querySelectorAll('#funds button').forEach(b=>b.setAttribute('aria-pressed',Number(b.value)===capital));
 const same=r=>+r.capital===capital&&r.group===$('range').value;
 const choices=data.selected.filter(same).sort((a,b)=>a.risk.localeCompare(b.risk)), main=choices.find(r=>+r.primary);
 const months=data.months.filter(r=>same(r)&&+r.primary);
 const target=data.target.filter(same);
 $('lockInfo').textContent='按初筛期月内曾翻倍次数选取另一组策略 · '+target[0].name+' '+target[0].period+' '+target[0].exit+' '+target[0].risk;
 $('lock').innerHTML=table('目标|亏损暂停|达标月|月底≤半本|中位数|连续期末 U',target.map(r=>[r.target+'×',+r.loss_pause?'亏 50%':'无',r['x'+r.target]+' / '+r.months,r.half,num(r.median)+'×',num(r.carry)]));
 const train=data.locked.find(r=>r.capital===capital&&r.primary);
 $('pick').textContent=main.name+' · '+main.period+' · 退出 '+main.exit+' · '+main.risk+'　初筛期 '+train.x2+'/27 个月月底翻倍';
 $('cards').innerHTML=[['月底翻倍',main.x2+' / '+main.months],['月底亏损过半',main.half+' / '+main.months],['月末中位数',num(main.median)+' ×'],['连续账户期末',num(main.continuous)+' U']].map(([k,v])=>'<div><small>'+k+'</small><b>'+v+'</b></div>').join('');
 const max=Math.max(2,...months.map(r=>+r.multiple));
 $('chart').innerHTML=months.map(r=>'<div class="month"><span>'+num(r.multiple)+'×</span><div class="bar"><div class="'+(+r.multiple>=2?'hit':+r.multiple<1?'down':'')+'" style="height:'+Math.max(1,100*r.multiple/max)+'%"></div></div><span>'+r.month.slice(5)+'月</span></div>').join('');
 $('ledger').innerHTML=table('月份|重置后期末 U|曾达到倍数|最大回撤|成交笔数|强平次数|跳过信号|余额不足',months.map(r=>[r.month,num(r.cash),num(r.best),num(r.dd)+'%',r.trades,r.liquidations,r.skipped,+r.blocked?'是':'—']));
 $('risks').innerHTML=table('档位|筛选策略|曾翻倍|月底翻倍|月底 ≥3倍|腰斩|强平|压力下翻倍|连续期末 U|连续回撤',choices.map(r=>{
 const row=[r.risk,r.name+' '+r.period+' '+r.exit,r.ever2,r.x2,r.x3,r.half,r.liq_months,r.stress_x2,num(r.continuous),num(r.continuous_dd)+'%'];row.primary=+r.primary;return row;}));
}
function rank(){
 const i=+$('sort').value;
 const rows=data.rules.slice().sort((a,b)=>(i===1?1:-1)*(a.test[i]-b.test[i]));
 $('all').innerHTML=table('策略|周期|退出|开发 %|筛选 %|验证 %|验证回撤 %|压力净额 U|笔数',rows.map(r=>[r.name,r.period,r.profile,fmt(r.dev[0]),fmt(r.validation[0]),fmt(r.test[0]),num(r.test[1]),fmt(r.test[2]),r.test[3]]));
}
$('funds').onclick=e=>{if(e.target.value){capital=+e.target.value;show()}};
$('range').onchange=show;$('sort').onchange=rank;show();rank();
</script></html>"""


if __name__=="__main__":
    make()
