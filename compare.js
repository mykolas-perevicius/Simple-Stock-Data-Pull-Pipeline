// The inline JSON contains only escaped text and local-session adjusted closes.
const series = JSON.parse(document.getElementById("series").textContent);
const plot = document.getElementById("plot");
const palette = ["#b6a1ff", "#60dec5", "#ffbc7b", "#7cbcff", "#fa91bd"];
const usable = series.filter(([, points]) => Object.values(points).filter(Boolean).length >= 2);
const pickers = Array.from({length: 5}, (_, i) => {
  const select = document.createElement("select");
  select.setAttribute("aria-label", "Symbol " + (i + 1));
  select.add(new Option("None", ""));
  usable.forEach(([symbol], j) => select.add(new Option(symbol, String(j))));
  if (i < 2 && i < usable.length) select.value = String(i);
  select.onchange = draw;
  document.getElementById("pickers").append(select);
  return select;
});

function add(parent, tag, text, style) {
  const item = document.createElement(tag);
  item.textContent = text;
  if (style) item.className = style;
  parent.append(item);
  return item;
}

function risk(values) {
  let peak = values[0], drop = 0;
  const returns = [];
  values.forEach((value, i) => {
    peak = Math.max(peak, value);
    drop = Math.min(drop, value / peak - 1);
    if (i) returns.push(value / values[i - 1] - 1);
  });
  const mean = returns.reduce((a,b) => a+b,0) / returns.length;
  const ss = returns.reduce((a,b) => a+(b-mean)**2,0);
  return [drop, returns.length > 1 ? Math.sqrt(ss / (returns.length-1)) : null];
}

function draw() {
  plot.replaceChildren();
  const selected = pickers.filter(p => p.value !== "").map(p => usable[p.value]);
  if (new Set(selected).size !== selected.length || selected.length < 2) {
    add(plot,"p",usable.length < 2 ? "Missing prices for comparison." : "Choose at least two distinct symbols.","warn");
    return;
  }
  const common = Object.keys(selected[0][1]).filter(d => selected.every(([,p]) => p[d])).sort();
  if (common.length < 2) {
    add(plot,"p","Missing shared dates for comparison.","warn");
    return;
  }
  const first = common[0], last = common[common.length - 1];
  const lines = selected.map(([,p]) => Object.keys(p).sort().filter(d => d >= first && d <= last)
    .map(d => [d, p[d] ? 100*p[d]/p[first] : null]));
  const levels = lines.flat().map(pair => pair[1]).filter(v => v !== null);
  const low = Math.min(99,...levels), high = Math.max(101,...levels);
  const x = d => 100*(Date.parse(d)-Date.parse(first))/(Date.parse(last)-Date.parse(first));
  const y = v => 95-90*(v-low)/(high-low);
  add(plot,"p","Yahoo Finance · " + first + " → " + last + " · adjusted closes");
  const svg = document.createElementNS("http://www.w3.org/2000/svg","svg");
  svg.setAttribute("viewBox","0 0 100 100");
  svg.setAttribute("preserveAspectRatio","none");
  svg.setAttribute("aria-label","Indexed adjusted closes");
  plot.append(svg);
  function path(d,color) {
    const node = document.createElementNS(svg.namespaceURI,"path");
    for (const [key,value] of Object.entries({d,stroke:color,fill:"none","stroke-width":"2","vector-effect":"non-scaling-stroke"}))
      node.setAttribute(key,value);
    svg.append(node);
  }
  path("M0 "+y(100)+" H100","#45495f");
  const stats = add(plot,"div","","stats");
  const pct = v => v === null ? "—" : (v*100).toFixed(2)+"%";
  lines.forEach((line,i) => {
    let d = "", command = "M";
    for (const [day,value] of line) {
      if (value === null) { command="M"; continue; }
      d += command+x(day)+" "+y(value)+" ";
      command="L";
    }
    path(d,palette[i]);
    const values = line.map(pair => pair[1]);
    const [drop,vol] = values.includes(null) ? [null,null] : risk(values);
    const card = add(stats,"div","");
    add(card,"b",selected[i][0]+" · "+values[values.length-1].toFixed(2)).style.color=palette[i];
    add(card,"span","Drawdown "+pct(drop));
    add(card,"span","Volatility "+pct(vol));
    if (selected[i][2]) add(card,"small",selected[i][2],"warn");
  });
}
draw();
