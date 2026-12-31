// Only the browser keeps the user's list and last observed session dates.
const el = id => document.getElementById(id);
const key = "stock-visits-v1:" + location.pathname;
const watch = el("watch"), scope = el("scope"), search = el("search");
let local = true, saved = {};
try {
  saved = JSON.parse(localStorage.getItem(key) || "{}") || {};
} catch { local = false; }
let personal = new Set(Array.isArray(saved.list) ? saved.list : []);
let previous = new Map();
for (const [info,symbols] of saved.groups || []) {
  for (const s of symbols) previous.set(s,info);
}
let seen = new Map(previous);
scope.checked = Boolean(saved.only && personal.size);
watch.value = [...personal].join(", ");

function persist() {
  try {
    const groups=new Map();
    for (const [symbol,info] of seen) {
      const id=info.join("|");
      if (!groups.has(id)) groups.set(id,[info,[]]);
      groups.get(id)[1].push(symbol);
    }
    localStorage.setItem(key, JSON.stringify({groups:[...groups.values()],list:[...personal],only:scope.checked}));
  } catch { local = false; }
  const absent = [...personal].filter(s => !names.has(s));
  el("storage").textContent = (local ? "Saved in this browser for this file only. " :
    "Device storage unavailable. This visit only. ") +
    (absent.length ? "Not in this snapshot: " + absent.join(", ") : "");
}

function pager(id, count, start, size, change) {
  const nav = el(id);
  nav.replaceChildren();
  if (count <= size) return;
  const back = add(nav,"button","Previous");
  back.disabled = !start;
  back.onclick = () => change(start-size);
  add(nav,"span",(start+1)+"–"+Math.min(count,start+size)+" of "+count);
  const next = add(nav,"button","Next");
  next.disabled = start+size >= count;
  next.onclick = () => change(start+size);
}

function tableRow(row) {
  const [symbol,,flag,sector,industry,values,day,period,quote,from,to] = row;
  const tr = document.createElement("tr");
  const th = add(tr,"th",symbol);
  th.scope="row";
  add(th,"small",sector);
  add(th,"small",industry);
  if (flag) add(th,"small",flag,"warn");
  const labels = ["Revenue","Net income","Net margin","Operating margin","Market value","FY growth"];
  const sources = [day+" "+period,day,day,day,quote,from ? row[14]+" · "+from+" → "+to : ""];
  values.forEach((value,i) => {
    const cell = add(tr,"td",value);
    cell.dataset.label = labels[i];
    add(cell,"small","Yahoo Finance · "+(sources[i] || "—"));
  });
  return tr;
}

const names = new Set(series.map(r => r[0]));
const index = series.map(r => [r[0],r[3],r[4]].join(" ").toLowerCase());
const included = s => !scope.checked || personal.has(s);
function table(start=0) {
  const term=search.value.trim().toLowerCase();
  const results=series.filter((row,i) => included(row[0]) && index[i].includes(term));
  document.querySelector("tbody").replaceChildren(...results.slice(start,start+10).map(tableRow));
  el("count").textContent=results.length;
  el("empty").hidden=results.length!==0;
  pager("pages",results.length,start,10,n => {
    table(n);
    el("companies").scrollIntoView();
  });
}

// Reprice both endpoints from this snapshot so vendor adjustments stay consistent.
function outside(prices, at) {
  const span=prices.length-1-at;
  if (at<0 || span<1 || prices.slice(at).some(v => !v)) return null;
  const history=[];
  let lastGap=-1;
  for(let i=0;i<=at;i++) {
    if(!prices[i]) lastGap=i;
    if(i>=span && i-span>lastGap) history.push(Math.abs(prices[i]/prices[i-span]-1));
  }
  if(history.length<20) return null;
  history.sort((a,b) => a-b);
  const limit=history[Math.ceil(.9*history.length)-1];
  const move=prices[prices.length-1]/prices[at]-1;
  return Math.abs(move)>limit ? {move,limit} : false;
}

let moves=[], skipped=new Set();
function compareVisit() {
  moves=[];
  skipped=new Set();
  const cached = new Map();
  for(const row of series) {
    const [symbol,calendar]=row, days=dates[calendar], prices=row[11];
    const end=days[days.length-1], prior=previous.get(symbol);
    if(!end || !prices[prices.length-1]) { skipped.add(symbol); continue; }
    if(!prior || end>prior[0]) seen.set(symbol,[end,row[12],row[13]]);
    if(!prior || !row[12] || prior[1]!==row[12] || prior[2]!==row[13] || prior[0]>end) {
      skipped.add(symbol);
      continue;
    }
    if(prior[0]===end) continue;
    const at=days.indexOf(prior[0]);
    if(!cached.has(prices)) cached.set(prices,new Map());
    const ranges=cached.get(prices);
    if(!ranges.has(at)) ranges.set(at,outside(prices,at));
    const result=ranges.get(at);
    if(result===null) skipped.add(symbol);
    else if(result) moves.push({symbol,from:prior[0],end,...result});
  }
  moves.sort((a,b) => Math.abs(b.move)-Math.abs(a.move));
}

function showChanges(start=0) {
  const results=moves.filter(m => included(m.symbol));
  const unavailable=[...skipped].filter(included).length;
  el("status").textContent=previous.size
    ? results.length+" outside their usual range. "+unavailable+" without a comparable window."
    : "First visit. Open a newer report at this same file path to compare.";
  el("moves").replaceChildren();
  for(const m of results.slice(start,start+5)) {
    const p=add(el("moves"),"p","");
    add(p,"b",m.symbol+"  "+(m.move>0?"+":"")+(m.move*100).toFixed(2)+"%");
    add(p,"small","Usual range ±"+(m.limit*100).toFixed(2)+"% · Yahoo Finance · "+m.from+" → "+m.end);
  }
  pager("movePages",results.length,start,5,showChanges);
}

function refresh() {
  scope.disabled=!personal.size;
  showChanges();
  table();
}
el("save").onclick=() => {
  const list=[...new Set(watch.value.toUpperCase().split(/[,\s]+/).filter(Boolean))];
  if(list.length>20) { el("storage").textContent="Enter up to 20 symbols."; return; }
  personal=new Set(list);
  watch.value=list.join(", ");
  scope.checked=Boolean(list.length);
  persist();
  refresh();
};
watch.onkeydown=e=>{ if(e.key==="Enter") el("save").click(); };
el("forget").onclick=() => {
  try { localStorage.removeItem(key); } catch { local=false; }
  personal.clear();
  previous.clear();
  seen.clear();
  watch.value="";
  scope.checked=false;
  moves=[];
  el("storage").textContent="List and visit history cleared.";
  refresh();
};
scope.onchange=()=>{persist();refresh();};
search.oninput=()=>table();
compareVisit();
persist();
refresh();

const affected = series.filter(row => row[2]);
function showIssues(start=0) {
  const panel=el("issues");
  panel.replaceChildren();
  if (!affected.length) add(panel,"p","No flags on available rows.");
  for (const row of affected.slice(start,start+10)) {
    add(panel,"p",row[0]+" · "+row[2]);
  }
  pager("issuePages",affected.length,start,10,showIssues);
}
showIssues();
