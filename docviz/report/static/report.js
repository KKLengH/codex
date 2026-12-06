var DATA = JSON.parse(document.getElementById('docviz-data').textContent);
var charts = [];

/* 记录每张图最后一次 setOption 的配置，供 SVG 矢量导出使用 */
(function(){
  if(typeof echarts === 'undefined' || !echarts.init) return;
  var orig = echarts.init;
  echarts.init = function(){
    var inst = orig.apply(echarts, arguments);
    if(inst && !inst.__patched){
      var so = inst.setOption;
      inst.setOption = function(opt){ try{ inst.__lastOption = opt; }catch(e){} return so.apply(inst, arguments); };
      inst.__patched = true;
    }
    return inst;
  };
})();
function T(){
  var dark = document.documentElement.getAttribute('data-theme') === 'dark';
  return {
    dark: dark,
    text: dark ? '#E7E2D9' : '#161C22',
    sub:  dark ? '#AAB0B8' : '#5C6672',
    line: dark ? '#2C3239' : '#E5DFD4',
    paper:dark ? '#1C2126' : '#FFFFFF',
    palette: dark
      ? ['#E0745C','#4FBFA6','#E0AE55','#7FA8D6','#A994C9','#57B3BF','#D08A6C','#96A3AC']
      : ['#B0402F','#1F6F63','#C08A2E','#3B5A80','#7C6699','#2E7C86','#A65D43','#5C6B73']
  };
}
/* 每图一个主色：颜色不再是"第几根柱子"的装饰，而是"这是哪一块内容"的分区信号。
   参照报告的 6 张图分别用蓝 / 紫 / 红，读者扫一眼就能把图归到不同模块。
   同一视角在报告里始终同色，跨图可比；不同视角换色，避免整份报告一片朱红。 */
var MOD_COLOR = {
  composition:0, subject:0,     // 构成 / 主体参与：朱红（占比、份额）
  ranking:3,                    // 分布排名：靛蓝
  pareto:4,                     // 集中度：紫
  trend:1,                      // 时间趋势：青绿
  growth:7,                     // 增速变化：石板灰（与时间趋势的青绿区分，避免同一条时间轴两张图撞色）
  stacked:5,                    // 结构分解：青（与交叉的赭黄区分，避免两类"复合图"撞色）
  distribution:5, contrast:2,   // 分布形态 / 组间对比：青 / 赭黄
  cross:2,                      // 交叉：赭黄（热力图走单色渐变）
  diverging:4,                  // 态度对立：紫（正负另用语义色，见下）
  cooccurrence:6                // 共现网络：褐
};
function modColor(kind, t){
  var i = MOD_COLOR[kind];
  return t.palette[(i === undefined) ? 0 : i];
}
/* 同色系深浅：环形图要区分扇区，但不能靠彩虹色——
   那会把"每图一主色"拆成"每图八色"。做法是把主色往纸色方向按比例调淡。 */
function mix(hex, paper, r){
  function rgb(h){
    h = h.replace('#','');
    return [parseInt(h.slice(0,2),16), parseInt(h.slice(2,4),16), parseInt(h.slice(4,6),16)];
  }
  var a = rgb(hex), b = rgb(paper);
  var c = a.map(function(v,i){ return Math.round(v + (b[i]-v) * r); });
  return 'rgb(' + c.join(',') + ')';
}
function shades(main, n, paper){
  var out = [];
  for(var i=0;i<n;i++){ out.push(mix(main, paper, n<=1 ? 0 : (i/(n-1))*0.62)); }
  return out;
}
function axisBase(){
  var t = T();
  return {
    axisLine:{lineStyle:{color:t.line}},
    axisTick:{show:false},
    axisLabel:{color:t.sub, fontSize:11},
    splitLine:{lineStyle:{color:t.line, type:'dashed'}}
  };
}
function tip(){
  var t = T();
  return {backgroundColor:t.paper, borderColor:t.line, textStyle:{color:t.text, fontSize:12},
    extraCssText:'box-shadow:0 2px 12px rgba(0,0,0,.12);border-radius:2px'};
}
function sliceNamed(items, nameKey, valueKey, limit){
  var rows = (items || []).map(function(x){
    return {name: x[nameKey], value: Number(x[valueKey]) || 0};
  }).filter(function(x){ return x.name && x.value > 0; });
  if(limit && rows.length > limit){
    var head = rows.slice(0, limit);
    var rest = rows.slice(limit).reduce(function(s,x){ return s + x.value; }, 0);
    if(rest > 0) head.push({name:'其他', value: rest});
    return head;
  }
  return rows;
}
function drawRosterSpec(id, type, rows, unit, colorIndex){
  if(!rows || !rows.length) return;
  var el = document.getElementById(id);
  if(!el || typeof buildOption !== 'function') return;
  var spec = {
    type: type,
    unit: unit || '项',
    categories: rows.map(function(x){ return x.name; }),
    series: [{name: unit || '项', data: rows.map(function(x){ return x.value; })}]
  };
  var opt = buildOption(spec, T(), axisBase(), T().palette[colorIndex || 0]);
  var c = mount(id);
  if(c && opt) c.setOption(opt);
}
function renderRosterBizCharts(){
  if(!DATA.roster || !DATA.roster.active) return;
  var school = ((DATA.roster.school || {}).top || []);
  drawRosterSpec('chart-roster-school', 'bar-v',
    school.slice(0, 12).map(function(s){ return {name:s.name, value:s.count}; }), '项', 0);
  var rg = sliceNamed(((DATA.roster.region || {}).regions || []), 'region', 'count', 8);
  drawRosterSpec('chart-roster-region', rg.length && rg.length <= 8 ? 'donut' : 'bar-v', rg, '项', 1);
  var rr = sliceNamed((((DATA.roster.research_regions || {}).regions) || []), 'region', 'count', 10);
  drawRosterSpec('chart-roster-research', 'bar-v', rr, '项', 2);
  var types = (DATA.roster.by_type || []).map(function(x){ return {name:x.type, value:x.count}; });
  drawRosterSpec('chart-roster-type', 'donut', types, '项', 3);
}
function mount(id){
  var el = document.getElementById(id);
  if(!el) return null;
  var c = (window.chartsMap && window.chartsMap[id]) || echarts.init(el, null, {renderer:'canvas'});
  window.chartsMap = window.chartsMap || {};
  window.chartsMap[id] = c;
  if(charts.indexOf(c) < 0) charts.push(c);
  return c;
}
function fmt(n){ return (n||0).toString().replace(/\B(?=(\d{3})+(?!\d))/g, ','); }

/* 词云：自己用 canvas 螺旋布局绘制，不依赖 echarts-wordcloud 插件。
   插件在部分页面环境下会静默不渲染，自绘是同步的、可控的。 */
function renderWordCloud(id, words, palette, fontStack){
  var el = document.getElementById(id);
  if(!el) return null;
  el.innerHTML = '';
  var W = el.clientWidth, H = el.clientHeight;
  if(!W || !H || !words.length) return null;
  var dpr = window.devicePixelRatio || 1;
  var cv = document.createElement('canvas');
  cv.width = Math.round(W * dpr); cv.height = Math.round(H * dpr);
  cv.style.width = W + 'px'; cv.style.height = H + 'px';
  el.appendChild(cv);
  var ctx = cv.getContext('2d');
  ctx.scale(dpr, dpr);

  var maxV = words[0].value, minV = words[words.length - 1].value;
  var span = maxV - minV || 1;
  // 词很少时（小样本名单只抽出 1–5 个达标词）抬高字号并优先居中，
  // 避免单词语落在大画布上被验收脚本判成“空白”。
  var few = words.length <= 5;
  var MIN = W < 420 ? (few ? 18 : 11) : (few ? 22 : 13);
  var MAX = W < 420 ? (few ? 46 : 40) : (few ? 72 : 62);
  var placed = [];
  var cx = W / 2, cy = H / 2;

  function overlaps(r){
    for(var i=0;i<placed.length;i++){
      var p = placed[i];
      if(r.x < p.x + p.w && p.x < r.x + r.w && r.y < p.y + p.h && p.y < r.y + r.h) return true;
    }
    return false;
  }

  for(var i=0;i<words.length;i++){
    var ratio = (words[i].value - minV) / span;
    var size = Math.round(MIN + Math.pow(ratio, 0.65) * (MAX - MIN));
    ctx.font = '600 ' + size + 'px ' + fontStack;
    var tw = ctx.measureText(words[i].name).width + 6;
    var th = size * 1.12;
    var spot = null;
    // 首词直接居中，减少螺旋起步的空白
    if(i === 0){
      var x0 = cx - tw / 2, y0 = cy - th / 2;
      if(x0 >= 2 && y0 >= 2 && x0 + tw <= W - 2 && y0 + th <= H - 2){
        spot = {x:x0, y:y0, w:tw, h:th};
      }
    }
    for(var step=0; !spot && step<4000; step++){
      var ang = step * 0.31;
      var rad = (few ? 1.8 : 2.6) * ang;
      var x = cx + rad * Math.cos(ang) - tw / 2;
      var y = cy + rad * Math.sin(ang) * 0.72 - th / 2;
      if(x < 2 || y < 2 || x + tw > W - 2 || y + th > H - 2) continue;
      var rect = {x:x, y:y, w:tw, h:th};
      if(!overlaps(rect)){ spot = rect; break; }
    }
    if(!spot) continue;
    placed.push(spot);
    ctx.fillStyle = palette[i % palette.length];
    ctx.textBaseline = 'alphabetic';
    ctx.fillText(words[i].name, spot.x + 3, spot.y + size * 0.92);
  }
  return cv;
}

/* 数值标签带单位：参考类报告把单位写在数后面（「2533项」），
   而不是只放在轴名里——读者不必来回看轴就能读数 */
function numLabel(v, unit){
  if(typeof v !== 'number') v = Number(v) || 0;
  var s = (v % 1 === 0) ? String(v) : v.toFixed(1);
  return s + (unit || '');
}

function renderAll(){
  var t = T();
  var ax = axisBase();
  charts.forEach(function(c){ if(c && !c.isDisposed()) c.dispose(); });
  var cloudBox = document.getElementById('chart-cloud');
  if(cloudBox) cloudBox.innerHTML = '';
  charts = []; window.chartsMap = {};
  var common = {color:t.palette, textStyle:{fontFamily:'"PingFang SC","Microsoft YaHei",sans-serif'}};

  /* 01 章节结构 */
  if(DATA.doc && DATA.doc.chapters && DATA.doc.chapters.length > 1){
    var cs = DATA.doc.chapters.slice().sort(function(a,b){return b.chars-a.chars;});
    if(cs.length > 18){
      var rest = cs.slice(17);
      var restSum = rest.reduce(function(s,x){return s+x.chars;},0);
      cs = cs.slice(0,17);
      cs.push({title:'其他 ' + rest.length + ' 个章节', chars:restSum, percent:0});
    }
    cs = cs.reverse();
    var c = mount('chart-structure');
    if(c) c.setOption(Object.assign({}, common, {
      grid:{left:170, right:60, top:20, bottom:30},
      tooltip:Object.assign({trigger:'axis', axisPointer:{type:'shadow'}}, tip()),
      xAxis:Object.assign({type:'value', name:'字数', nameTextStyle:{color:t.sub}}, ax),
      yAxis:Object.assign({type:'category', data:cs.map(function(x){return x.title.length>16?x.title.slice(0,16)+'…':x.title;})}, ax, {splitLine:{show:false}}),
      series:[{type:'bar', data:cs.map(function(x){return x.chars;}), barWidth:'58%',
        itemStyle:{color:function(p){return t.palette[p.dataIndex % t.palette.length];}, borderRadius:[0,2,2,0]},
        label:{show:true, position:'right', color:t.sub, fontSize:11,
          formatter:function(p){return (DATA.doc.chapters.reduce(function(s,x){return s+x.chars;},0)? Math.round(p.value/ DATA.doc.chapters.reduce(function(s,x){return s+x.chars;},0)*100):0)+'%';}}
      }]
    }));
  }

  /* 02 关键词 */
  if(DATA.keywords && DATA.keywords.top && DATA.keywords.top.length){
    var ks = DATA.keywords.top.slice(0,20);
    var c = mount('chart-keywords');
    if(c) c.setOption(Object.assign({}, common, {
      grid:{left:50, right:30, top:30, bottom:70},
      tooltip:Object.assign({trigger:'axis'}, tip()),
      xAxis:Object.assign({type:'category', data:ks.map(function(k){return k.word;}),
        axisLabel:{color:t.sub, fontSize:11, interval:0, rotate:38}}, ax),
      yAxis:Object.assign({type:'value', name:'出现次数'}, ax),
      series:[{type:'bar', data:ks.map(function(k){return k.count;}), barWidth:'52%',
        itemStyle:{color:function(p){return p.dataIndex<5 ? t.palette[0] : t.palette[1];},
          opacity:0.92, borderRadius:[2,2,0,0]}},
        {type:'line', data:ks.map(function(k){return Math.round(k.score*100)/100;}), yAxisIndex:0,
         symbol:'circle', symbolSize:5, lineStyle:{color:t.palette[3], width:1.5}, itemStyle:{color:t.palette[3]}}]
    }));
  }

  /* 词性 */
  if(DATA.keywords && DATA.keywords.pos && DATA.keywords.pos.length){
    var c = mount('chart-pos');
    if(c) c.setOption(Object.assign({}, common, {
      tooltip:Object.assign({trigger:'item', formatter:'{b} {c}%'}, tip()),
      series:[{type:'pie', radius:['42%','68%'], center:['50%','52%'],
        data:DATA.keywords.pos, itemStyle:{borderColor:t.paper, borderWidth:2},
        label:{color:t.sub, fontSize:11, formatter:'{b}\n{c}%'},
        labelLine:{length:8, length2:8, lineStyle:{color:t.line}}}]
    }));
  }

  /* 03 词云 */
  if(DATA.keywords && DATA.keywords.cloud && DATA.keywords.cloud.length){
    var cloud = DATA.keywords.cloud.slice(0,90).map(function(w){
      return {name:w.name, value:w.value};
    }).sort(function(a,b){return b.value-a.value;});
    renderWordCloud('chart-cloud', cloud, t.palette,
      '"Songti SC","Microsoft YaHei",serif');
  }

  /* 名单型：题名词云 + 分学科词云（复用同一个螺旋布局函数） */
  if(DATA.roster && DATA.roster.hot && DATA.roster.hot.top && DATA.roster.hot.top.length){
    var hw = DATA.roster.hot.top.map(function(w){ return {name:w.word, value:w.count}; });
    renderWordCloud('chart-cloud-roster', hw, t.palette,
      '"Songti SC","Microsoft YaHei",serif');
  }
  if(DATA.roster && DATA.roster.disc_keywords){
    DATA.roster.disc_keywords.slice(0,6).forEach(function(d,i){
      var ws = (d.keywords||[]).map(function(k){ return {name:k.word, value:k.count}; });
      renderWordCloud('chart-cloud-d'+(i+1), ws, t.palette,
        '"Songti SC","Microsoft YaHei",serif');
    });
  }
  if(DATA.roster && DATA.roster.by_type){
    DATA.roster.by_type.forEach(function(b,i){
      var ws = (b.words||[]).map(function(k){ return {name:k.word, value:k.count}; });
      renderWordCloud('chart-cloud-t'+(i+1), ws, t.palette,
        '"Songti SC","Microsoft YaHei",serif');
    });
  }
  renderRosterBizCharts();

  /* 04 短语 */
  if(DATA.phrases && DATA.phrases.top && DATA.phrases.top.length){
    var ps = DATA.phrases.top.slice(0,15).reverse();
    var c = mount('chart-phrases');
    if(c) c.setOption(Object.assign({}, common, {
      grid:{left:120, right:60, top:16, bottom:30},
      tooltip:Object.assign({trigger:'axis', axisPointer:{type:'shadow'}}, tip()),
      xAxis:Object.assign({type:'value'}, ax),
      yAxis:Object.assign({type:'category', data:ps.map(function(p){return p.phrase;})}, ax, {splitLine:{show:false}}),
      series:[{type:'bar', data:ps.map(function(p){return p.count;}), barWidth:'56%',
        itemStyle:{color:new echarts.graphic.LinearGradient(0,0,1,0,[{offset:0,color:t.palette[2]},{offset:1,color:t.palette[0]}]),
          borderRadius:[0,2,2,0]},
        label:{show:true, position:'right', color:t.sub, fontSize:11}}]
    }));
  }

  /* 05 主题 */
  if(DATA.topics && DATA.topics.topics && DATA.topics.topics.length){
    var c = mount('chart-topics');
    // 参照报告的「议题主题分布」用的是横向条形而非环形：
    // 主题名通常较长（"重点项目 / 江苏省"），环形标签放不下，且条形能读出相邻主题的落差
    if(c) c.setOption(Object.assign({}, common, {
      grid:{left:Math.min(190, 34 + 11*Math.max.apply(null, DATA.topics.topics.map(function(x){return String(x.name).length;}))),
            right:56, top:16, bottom:26},
      tooltip:Object.assign({trigger:'axis', axisPointer:{type:'shadow'}}, tip()),
      xAxis:Object.assign({type:'value', name:'%'}, ax),
      yAxis:Object.assign({type:'category',
        data:DATA.topics.topics.map(function(x){return x.name;}).reverse(),
        axisLabel:{color:t.sub, fontSize:11}}, ax, {splitLine:{show:false}}),
      series:[{type:'bar', barWidth:'56%',
        data:DATA.topics.topics.map(function(x){return x.percent;}).reverse(),
        itemStyle:{color:t.palette[0], borderRadius:[0,2,2,0]},
        label:{show:true, position:'right', color:t.sub, fontSize:11,
               formatter:function(p){ return p.value + '%'; }}}]
    }));
  }

  /* 06 句长分布 */
  if(DATA.readability && DATA.readability.hist){
    var c = mount('chart-sentlen');
    if(c) c.setOption(Object.assign({}, common, {
      title:{text:'句长分布', left:8, top:6, textStyle:{color:t.text, fontSize:13, fontWeight:500}},
      grid:{left:50, right:24, top:44, bottom:40},
      tooltip:Object.assign({trigger:'axis'}, tip()),
      xAxis:Object.assign({type:'category', data:DATA.readability.hist.map(function(h){return h.range;})}, ax),
      yAxis:Object.assign({type:'value', name:'句子数'}, ax),
      series:[{type:'bar', data:DATA.readability.hist.map(function(h){return h.count;}), barWidth:'55%',
        itemStyle:{color:t.palette[3], borderRadius:[2,2,0,0]}}]
    }));
  }
  if(DATA.readability && DATA.readability.by_chapter && DATA.readability.by_chapter.length > 1){
    var c = mount('chart-chaplen');
    if(c) c.setOption(Object.assign({}, common, {
      title:{text:'各章节平均句长', left:8, top:6, textStyle:{color:t.text, fontSize:13, fontWeight:500}},
      grid:{left:50, right:24, top:44, bottom:60},
      tooltip:Object.assign({trigger:'axis'}, tip()),
      xAxis:Object.assign({type:'category', data:DATA.readability.by_chapter.map(function(x){return x.chapter;}),
        axisLabel:{color:t.sub, fontSize:10, interval:0, rotate:30}}, ax),
      yAxis:Object.assign({type:'value', name:'字'}, ax),
      series:[{type:'line', data:DATA.readability.by_chapter.map(function(x){return x.avg;}),
        smooth:true, symbol:'circle', symbolSize:6,
        lineStyle:{color:t.palette[1], width:2}, itemStyle:{color:t.palette[1]},
        areaStyle:{color:new echarts.graphic.LinearGradient(0,0,0,1,[{offset:0,color:t.palette[1]+'33'},{offset:1,color:'transparent'}])}
      }]
    }));
  }

  /* 07 实体 */
  if(DATA.entities && DATA.entities.counts){
    var ct = DATA.entities.counts;
    var c = mount('chart-entities');
    var items = [['人物',ct.persons],['机构',ct.orgs],['地名',ct.places],['时间',ct.times],['金额/比例',ct.amounts]];
    if(c) c.setOption(Object.assign({}, common, {
      title:{text:'实体类型分布', left:8, top:6, textStyle:{color:t.text, fontSize:13, fontWeight:500}},
      grid:{left:60, right:24, top:44, bottom:34},
      tooltip:Object.assign({trigger:'axis'}, tip()),
      xAxis:Object.assign({type:'category', data:items.map(function(i){return i[0];})}, ax),
      yAxis:Object.assign({type:'value', name:'种类数'}, ax),
      series:[{type:'bar', data:items.map(function(i){return i[1];}), barWidth:'46%',
        itemStyle:{color:function(p){return t.palette[p.dataIndex % t.palette.length];}, borderRadius:[2,2,0,0]},
        label:{show:true, position:'top', color:t.sub, fontSize:11}}]
    }));
  }

  /* 09 情感仪表 */
  if(DATA.sentiment && DATA.sentiment.overall){
    var v = DATA.sentiment.overall.score || 0;
    var c = mount('chart-gauge');
    if(c) c.setOption({
      series:[{type:'gauge', startAngle:200, endAngle:-20, min:-1, max:1,
        radius:'82%', center:['50%','62%'],
        progress:{show:true, width:12, itemStyle:{color:t.palette[0]}},
        axisLine:{lineStyle:{width:12, color:[[1, t.line]]}},
        axisTick:{show:false}, splitLine:{length:8, lineStyle:{color:t.line, width:1}},
        axisLabel:{color:t.sub, fontSize:10, distance:-18},
        pointer:{width:4, length:'62%', itemStyle:{color:t.palette[0]}},
        anchor:{show:true, size:8, itemStyle:{color:t.palette[0]}},
        title:{show:true, offsetCenter:[0,'32%'], color:t.sub, fontSize:12},
        detail:{valueAnimation:true, fontSize:24, offsetCenter:[0,'2%'], color:t.text,
          fontFamily:'"Songti SC",serif', formatter:function(x){return DATA.sentiment.overall.label;}},
        data:[{value:v, name:'情感指数'}]}]
    });
  }
  if(DATA.sentiment && DATA.sentiment.curve && DATA.sentiment.curve.length > 1){
    var c = mount('chart-curve');
    if(c) c.setOption(Object.assign({}, common, {
      title:{text:'情绪走势（按句序滚动）', left:8, top:6, textStyle:{color:t.text, fontSize:13, fontWeight:500}},
      grid:{left:46, right:24, top:44, bottom:34},
      tooltip:Object.assign({trigger:'axis'}, tip()),
      xAxis:Object.assign({type:'category', data:DATA.sentiment.curve.map(function(x){return x.index;}), name:'句序'}, ax),
      yAxis:Object.assign({type:'value', min:-1, max:1}, ax),
      series:[{type:'line', data:DATA.sentiment.curve.map(function(x){return x.score;}),
        smooth:true, showSymbol:false, lineStyle:{color:t.palette[0], width:1.6},
        areaStyle:{color:new echarts.graphic.LinearGradient(0,0,0,1,[{offset:0,color:t.palette[0]+'2b'},{offset:1,color:'transparent'}])},
        markLine:{silent:true, symbol:'none', data:[{yAxis:0}],
          lineStyle:{color:t.line, type:'dashed'}, label:{show:false}}}]
    }));
  }
  if(DATA.sentiment && DATA.sentiment.by_chapter && DATA.sentiment.by_chapter.length > 1){
    var c = mount('chart-chaptertone');
    if(c) c.setOption(Object.assign({}, common, {
      title:{text:'各章节情感倾向', left:8, top:6, textStyle:{color:t.text, fontSize:13, fontWeight:500}},
      grid:{left:50, right:24, top:44, bottom:60},
      tooltip:Object.assign({trigger:'axis'}, tip()),
      xAxis:Object.assign({type:'category', data:DATA.sentiment.by_chapter.map(function(x){return x.chapter;}),
        axisLabel:{color:t.sub, fontSize:10, interval:0, rotate:30}}, ax),
      yAxis:Object.assign({type:'value', min:-1, max:1}, ax),
      series:[{type:'bar', data:DATA.sentiment.by_chapter.map(function(x){
          return {value:x.score, itemStyle:{color:x.score>=0?t.palette[1]:t.palette[0]}};}),
        barWidth:'48%', label:{show:true, position:'top', color:t.sub, fontSize:10,
          formatter:function(p){return p.value>0?'+'+p.value:p.value;}}}]
    }));
  }

  renderFindings();
  renderFacts();
  charts.forEach(function(c){ if(c && !c.isDisposed()) c.resize(); });
  sweepEmptyCharts();
}

/* 「不达标就不出图」在展示层也要成立：数据不满足门槛时，上面的分支会跳过渲染，
   但模板里那个 .chart 空盒子还在，用户看到的是一个 320px 的空白框。
   画不出内容的图表容器直接移除，不留占位。 */
function sweepEmptyCharts(){
  var els = document.querySelectorAll('.chart');
  for(var i = els.length - 1; i >= 0; i--){
    var el = els[i];
    if(!el.querySelector('canvas') && !el.querySelector('table')){
      if(el.parentNode) el.parentNode.removeChild(el);
    }
  }
}

/* ============================================================
   图表规划层（结论驱动）：后端只给"画什么"，前端按 spec.type 分派渲染。
   与上面固定模块的区别：这些图的维度、指标、类型全部由文档内容反推得出，
   每份文档的数量与种类都不同，显著性不达标的视角根本不会出图。
   ============================================================ */
var FINDING_META = {
  composition:  {label:'构成分析'},
  ranking:      {label:'排名对比'},
  trend:        {label:'趋势变化'},
  growth:       {label:'增速变化'},
  cross:        {label:'交叉分析'},
  stacked:      {label:'结构分解'},
  distribution: {label:'分布形态'},
  pareto:       {label:'集中度'},
  contrast:     {label:'分组对比'},
  subject:      {label:'主体聚焦'},
  diverging:    {label:'正负对比'},
  cooccurrence: {label:'关联网络'},
  keywords:     {label:'热点词云'}
};
// 记录集的来源：让"这张表是原文表格还原的，还是纯文本标注重建的"一目了然
var SRC_LABEL = {
  'table':          '原文表格还原',
  'list':           '清单条目解析',
  'triples':        '叙述句三元组',
  'text-units':     '纯文本·逐句标注重建',
  'text-entities':  '纯文本·实体标注重建',
  'text-events':    '纯文本·事件标注重建',
  'text-stance':    '纯文本·语义标度编码'
};
// 列的数据形态（由 planner._profile 判定）。把标签直接摆出来，
// 是为了让"列名与内容不对齐"这种静默错误自己暴露：
// 一旦解析器把合并单元格的空格当垃圾丢掉，`序号` 列会装着"丈夫/儿子"，
// 而列类型仍是「标识」—— 扫一眼就觉得不对劲。这是零成本的对齐自检。
var TYPE_MARK = {
  numeric: '数值', category: '类别', time: '时间',
  ordinal: '有序', id: '标识', empty: '空列'
};
var FINDING_WHY = {
  composition:'要看「谁占多少」，且类别数适中 —— 环形图能同时读出各扇区占比与整体构成。',
  ranking:'要比条目间大小且名称偏长 —— 横向条形按降序排列，长短一目了然。',
  trend:'横轴是有序时间、关注变化方向 —— 折线加面积最能表达量级与走势。',
  growth:'同一条时间轴上要同时看「量」与「增长的快慢」—— 环比增速柱（零轴分界）叠当期值折线（次轴）；'
        + '增速恒定时不画，那种情形折线已经说清楚了。',
  cross:'两个类别维度的联合分布 —— 热力图用色深表达单元格密度，比堆叠柱更易定位异常格。',
  stacked:'要同时读「谁的总量大」与「它内部怎么构成」—— 堆叠条形把总量排序与结构分解合在一张图；'
          + '只在各组构成确有差异时才画，否则只是等比色块。',
  distribution:'连续数值的取值形态 —— 直方图等宽分箱，可看峰值、偏态与离群。',
  pareto:'关注头部贡献与累计占比 —— 柱 + 累计折线双轴是标准帕累托表达。',
  contrast:'分组均值的横向比较，类别名较短 —— 纵向条形即可。',
  cooccurrence:'词对之间的关系强度而非量级 —— 关系网络能呈现议题簇。',
  keywords:'题名里反复出现的研究用语 —— 词云用字号表达词频，便于一眼看到这份名单在研究什么。'
};

/* 对数刻度的轴起点：对数轴不能含 0，取最小正值的六成，
   既让最短的那一类有可见长度，又不至于把轴起点推得太远。 */
function logMin(vals){
  var vs = (vals||[]).filter(function(v){ return typeof v === 'number' && v > 0; });
  if(!vs.length) return 0.1;
  return Math.max(0.1, Math.min.apply(null, vs) * 0.6);
}
function buildOption(spec, t, ax, main, useLog){
  main = main || t.palette[0];
  // useLog 未传时听后端的判定（log_hint），传了则听用户切换
  var logOn = (useLog === undefined || useLog === null) ? !!spec.log_hint : !!useLog;
  var dim = mix(main, t.dark ? '#1C2126' : '#FFFFFF', 0.55);   // 同一主色的弱化版
  var common = {color:t.palette, textStyle:{fontFamily:'"PingFang SC","Microsoft YaHei",sans-serif'}};
  var cats = spec.categories || [];
  var ser = spec.series || [];
  var type = spec.type;

  if(type === 'donut'){
    var d = cats.map(function(c,i){ return {name:c, value:ser[0].data[i]}; });
    // 环形中心放总量：参照报告的构成图在圆心写了「2713 合计」。
    // 环形天然是"部分 vs 整体"，中心空着等于浪费一个位置
    var tot = d.reduce(function(s,x){ return s + (Number(x.value) || 0); }, 0);
    var totTxt = Math.abs(tot) >= 10000
      ? (tot / 10000).toFixed(1) + '万'
      : String(Math.round(tot * 10) / 10);
    return Object.assign({}, common, {
      graphic:[
        {type:'text', left:'center', top:'38%',
         style:{text:totTxt, fill:t.text, fontSize:19, fontWeight:500, textAlign:'center',
                fontFamily:'"PingFang SC","Microsoft YaHei",sans-serif'}},
        {type:'text', left:'center', top:'46%',
         style:{text:'合计' + (spec.unit || ''), fill:t.sub, fontSize:11, textAlign:'center',
                fontFamily:'"PingFang SC","Microsoft YaHei",sans-serif'}}
      ],
      tooltip:Object.assign({trigger:'item', formatter:'{b}：{c}（{d}%）'}, tip()),
      legend:{type:'scroll', bottom:0, itemWidth:10, itemHeight:10,
        textStyle:{color:t.sub, fontSize:11}},
      series:[{type:'pie', radius:['42%','68%'], center:['50%','43%'],
        // 单色系深浅，不是彩虹色：构成图要能分扇区，但整张图仍只有一个主色
        data:d.map(function(x,i){
          x.itemStyle = {color:shades(main, d.length, t.paper)[i]};
          return x;}),
        itemStyle:{borderColor:t.paper, borderWidth:2},
        label:{color:t.sub, fontSize:11, formatter:'{b}\n{d}%'},
        labelLine:{lineStyle:{color:t.line}},
        emphasis:{itemStyle:{shadowBlur:10, shadowColor:'rgba(0,0,0,.15)'}}}]
    });
  }
  if(type === 'bar-h'){
    var cs = cats.slice().reverse();
    var ds = ser[0].data.slice().reverse();
    return Object.assign({}, common, {
      grid:{left:Math.min(160, 34 + 11*Math.max.apply(null, cats.map(function(c){return String(c).length;}))),
            right:logOn?68:56, top:16, bottom:26},
      tooltip:Object.assign({trigger:'axis', axisPointer:{type:'shadow'}}, tip()),
      xAxis:logOn
        ? Object.assign({}, ax, {type:'log', min:logMin(ds),
            name:(spec.unit||'') + '（对数）',
            axisLabel:{color:t.sub, fontSize:11, formatter:function(v){ return fmt(v); }}})
        : Object.assign({type:'value', name:spec.unit||''}, ax),
      yAxis:Object.assign({type:'category', data:cs,
        axisLabel:{color:t.sub, fontSize:11}}, ax, {splitLine:{show:false}}),
      series:[{type:'bar', data:ds, barWidth:'56%',
        itemStyle:{color:main, borderRadius:[0,2,2,0]},
        label:{show:true, position:'right', color:t.sub, fontSize:11,
               formatter:function(p){ return numLabel(p.value, spec.unit); }}}]
    });
  }
  if(type === 'bar-h-stack'){
    var cs2 = cats.slice().reverse();
    // 堆叠段用「主色系深浅」而不是彩虹色：整张图仍只有一个主色，
    // 深浅只用来区分段落（与环形的 shades() 同一套逻辑）。
    var pal = shades(main, Math.max(2, ser.length), t.paper);
    return Object.assign({}, common, {
      grid:{left:Math.min(160, 34 + 11*Math.max.apply(null, cats.map(function(c){return String(c).length;}))),
            right:80, top:38, bottom:44},
      tooltip:Object.assign({trigger:'axis', axisPointer:{type:'shadow'}}, tip()),
      legend:{type:'scroll', top:4, itemWidth:10, itemHeight:10,
        textStyle:{color:t.sub, fontSize:11}},
      xAxis:Object.assign({type:'value', name:spec.unit||''}, ax),
      yAxis:Object.assign({type:'category', data:cs2,
        axisLabel:{color:t.sub, fontSize:11}}, ax, {splitLine:{show:false}}),
      series:ser.map(function(s, si){
        return {name:s.name, type:'bar', stack:'total',
                data:s.data.slice().reverse(), barWidth:'58%',
                itemStyle:{color:pal[si]},
                label:{show:si === ser.length-1, position:'right', color:t.sub,
                       fontSize:11,
                       formatter:function(p){
                         var tot = 0;
                         ser.forEach(function(x){ tot += (Number(x.data[p.dataIndex])||0); });
                         return numLabel(tot, spec.unit); }}};}),
      /* 段数多时给每根柱的末段标总数，读者不必逐段相加 */
      graphic:[]
    });
  }
  if(type === 'bar-v'){
    return Object.assign({}, common, {
      grid:{left:logOn?62:52, right:26, top:34, bottom:64},
      tooltip:Object.assign({trigger:'axis', axisPointer:{type:'shadow'}}, tip()),
      xAxis:Object.assign({}, ax, {type:'category', data:cats,
        axisLabel:{color:t.sub, fontSize:11, interval:0, rotate:cats.length>6?30:0}}),
      yAxis:logOn
        ? Object.assign({}, ax, {type:'log', min:logMin(ser[0].data),
            name:(spec.unit||'') + '（对数）',
            axisLabel:{color:t.sub, fontSize:11, formatter:function(v){ return fmt(v); }}})
        : Object.assign({type:'value', name:spec.unit||''}, ax),
      series:[{type:'bar', data:ser[0].data, barWidth:'52%',
        itemStyle:{color:function(p){return p.dataIndex<3 ? main : dim;},
                   borderRadius:[2,2,0,0]},
        label:{show:true, position:'top', color:t.sub, fontSize:11,
               formatter:function(p){ return numLabel(p.value, spec.unit); }}}]
    });
  }
  if(type === 'bar-diverging'){
    var dv = (ser[0] && ser[0].data) || [];
    return Object.assign({}, common, {
      grid:{left:Math.min(120, 28 + 8*Math.max.apply(null, cats.map(function(c){return c.length;}))),
            right:56, top:22, bottom:52},
      tooltip:Object.assign({trigger:'axis', axisPointer:{type:'shadow'}}, tip()),
      xAxis:Object.assign({type:'value', name:spec.unit||''}, ax),
      yAxis:Object.assign({}, ax, {type:'category', data:cats, inverse:true,
        axisLabel:{color:t.sub, fontSize:11, interval:0}}),
      series:[{type:'bar', data:dv, barWidth:'58%',
        label:{show:true, position:'right', color:t.sub, fontSize:11,
               formatter:function(p){return p.value;}},
        // 正负是方向语义（不是装饰），保留固定的对立色；正向用本图主色
        itemStyle:{color:function(p){return p.value >= 0 ? main : t.palette[3];},
                   borderRadius:2},
        markLine:{silent:true, symbol:'none',
          lineStyle:{color:t.line, type:'solid', width:1},
          data:[{xAxis:0}]}}]
    });
  }
  if(type === 'bar-growth'){
    /* 增速图：柱 = 环比增速%（零轴分界，正用主色、负用对立色）；
       折线 = 当期值（次轴）。单画柱会丢掉量级参照，单画折线就退回普通趋势图，
       两者叠起来才读得出「总量在涨、增速在掉」这种结论。
       第一期没有上期，增速为 null，柱不画，折线仍从第一期起。
       两个轴各自标名：不给名字的双轴图是最容易读错的那类图。 */
    var gs = (ser[0] && ser[0].data) || [];
    var lv = (ser[1] && ser[1].data) || [];
    var grow = (ser[1] && ser[1].name) || '当期值';
    var lcol = mix(main, '#000000', t.dark ? 0.25 : 0.35);   // 折线用主色的深色版，与柱区分
    /* 负增速柱在零轴下方，标签若也放 top 就会压在零线上、和柱身分离，
       所以逐点把负值的标签改到柱下方。 */
    var gsData = gs.map(function(v){
      if(v === null || v === undefined) return v;
      return (v >= 0) ? v : {value:v, label:{position:'bottom'}};
    });
    var gnums = gs.filter(function(v){ return v !== null && v !== undefined; });
    var gmin = gnums.length ? Math.min.apply(null, gnums) : 0;
    var gmax = gnums.length ? Math.max.apply(null, gnums) : 0;
    return Object.assign({}, common, {
      grid:{left:70, right:74, top:62, bottom:78},
      legend:{top:0, itemWidth:14, itemHeight:8,
        /* 图例色块必须显式给：当 series.itemStyle.color 是函数时，
           ECharts 的图例会退回调色盘首色，出现"柱是灰的、图例是红的"这种自相矛盾 */
        data:[{name:(ser[0]&&ser[0].name)||'环比增速', itemStyle:{color:main}},
              {name:grow, itemStyle:{color:lcol, borderColor:lcol}, lineStyle:{color:lcol, type:'dashed'}}],
        textStyle:{color:t.sub, fontSize:11}},
      tooltip:Object.assign({trigger:'axis'}, tip()),
      xAxis:Object.assign({}, ax, {type:'category', data:cats,
        axisLabel:{color:t.sub, fontSize:11, interval:0, rotate:cats.length>6?28:0}}),
      /* 注意 assign 的顺序：ax 里已有一份 axisLabel，先放 ax 再覆盖才换得掉它。
         否则自定义的 '%' 后缀会被默认样式顶掉。 */
      /* 轴范围留白：柱子顶/底若正好压在轴边界上，"top"/"bottom" 的数值标签
         就会落进 x 轴标签区（-49.4% 压住 "2024"）。两端各留一截余量。 */
      yAxis:[
        Object.assign({}, ax, {type:'value', name:'环比增速',
          min:gmin < 0 ? gmin * 1.35 : 0,
          max:gmax > 0 ? gmax * 1.12 : undefined,
          nameTextStyle:{color:t.sub, fontSize:11, align:'left'},
          axisLabel:{color:t.sub, fontSize:11,
            /* 显式 min/max 会让 ECharts 在非整刻度上切分，浮点误差会显示成
               "00000003%" 这种；自己格式化并限一位小数即可 */
            formatter:function(v){ return (Math.round(v*10)/10) + '%'; }},
          splitLine:{lineStyle:{color:t.line, type:'dashed'}}}),
        Object.assign({}, ax, {type:'value', name:(spec.unit2 ? grow + '（' + spec.unit2 + '）' : grow),
          nameTextStyle:{color:t.sub, fontSize:11, align:'right'},
          axisLabel:{color:t.sub, fontSize:11, formatter:function(v){ return fmt(v); }},
          splitLine:{show:false}})
      ],
      series:[
        {name:(ser[0]&&ser[0].name)||'环比增速', type:'bar', yAxisIndex:0, data:gsData, barWidth:'46%',
         itemStyle:{color:function(p){ return p.value===null||p.value===undefined
                     ? 'transparent' : (p.value>=0 ? main : t.palette[3]); },
                   borderRadius:2},
         /* 顶部留了 62px，最高的柱顶也够放下标签 */
         label:{show:true, position:'top', color:t.sub, fontSize:10,
                formatter:function(p){ return (p.value===null||p.value===undefined)
                  ? '' : (p.value>0?'+':'') + p.value + '%'; }},
         markLine:{silent:true, symbol:'none',
           lineStyle:{color:t.line, type:'solid', width:1},
           data:[{yAxis:0}]}},
        {name:grow, type:'line', yAxisIndex:1, data:lv,
         smooth:false, symbol:'circle', symbolSize:5, z:5,
         lineStyle:{color:lcol, width:2, type:'dashed'}, itemStyle:{color:lcol}}
      ]
    });
  }
  if(type === 'line'){
    return Object.assign({}, common, {
      grid:{left:52, right:26, top:26, bottom:56},
      tooltip:Object.assign({trigger:'axis'}, tip()),
      xAxis:Object.assign({}, ax, {type:'category', data:cats, boundaryGap:false,
        axisLabel:{color:t.sub, fontSize:11, interval:0, rotate:cats.length>6?28:0}}),
      yAxis:Object.assign({type:'value', name:spec.unit||''}, ax),
      series:[{type:'line', data:ser[0].data, smooth:true, symbol:'circle', symbolSize:6,
        lineStyle:{color:main, width:2}, itemStyle:{color:main},
        areaStyle:{color:new echarts.graphic.LinearGradient(0,0,0,1,
          [{offset:0,color:main+'3A'},{offset:1,color:'transparent'}]),
                  origin:'start'}}]
    });
  }
  if(type === 'histogram'){
    return Object.assign({}, common, {
      grid:{left:52, right:26, top:22, bottom:62},
      tooltip:Object.assign({trigger:'axis', axisPointer:{type:'shadow'}}, tip()),
      xAxis:Object.assign({}, ax, {type:'category', data:cats,
        axisLabel:{color:t.sub, fontSize:10, interval:0, rotate:cats.length>5?30:0}}),
      yAxis:Object.assign({type:'value', name:'记录数'}, ax),
      series:[{type:'bar', data:ser[0].data, barWidth:'92%',
        itemStyle:{color:main, opacity:.9, borderRadius:[2,2,0,0]}}]
    });
  }
  if(type === 'heatmap'){
    var xs = spec.x || [], ys = spec.y || [];
    /* 残差与期望值按「行,列」建索引，供 tooltip 与格内标签查表 */
    var residMap = {}, expectMap = {};
    (spec.resid || []).forEach(function(d){ residMap[d[1] + ',' + d[0]] = d[2]; });
    (spec.expect || []).forEach(function(d){ expectMap[d[1] + ',' + d[0]] = d[2]; });
    return Object.assign({}, common, {
      grid:{left:Math.min(150, 30 + 11*Math.max.apply(null, ys.map(function(y){return String(y).length;}))),
            right:24, top:20, bottom:76},
      tooltip:Object.assign({position:'top', formatter:function(p){
        var k = p.value[1] + ',' + p.value[0];
        var e = expectMap[k], r = residMap[k];
        var s = ys[p.value[1]] + ' × ' + xs[p.value[0]] + '：实际 <b>' + p.value[2] + '</b> 条';
        if(e !== undefined && e >= 3){
          s += '<br>独立预期 ' + e + ' 条，残差 <b>' + (r>0?'+':'') + r + '</b>'
             + (Math.abs(r) >= 1.96 ? '（显著偏离）' : '（在预期内）');
        }
        return s; }}, tip()),
      xAxis:{type:'category', data:xs, splitArea:{show:true,
        areaStyle:{color:[t.dark?'#1F252B':'#FCFAF6', t.dark?'#242B32':'#F5F0E6']}},
        axisLabel:{color:t.sub, fontSize:10, interval:0, rotate:30},
        axisLine:{lineStyle:{color:t.line}}, axisTick:{show:false}},
      yAxis:{type:'category', data:ys, splitArea:{show:true,
        areaStyle:{color:[t.dark?'#1F252B':'#FCFAF6', t.dark?'#242B32':'#F5F0E6']}},
        axisLabel:{color:t.sub, fontSize:10},
        axisLine:{lineStyle:{color:t.line}}, axisTick:{show:false}},
      visualMap:{min:0, max:Math.max.apply(null, [1].concat(spec.data.map(function(d){return d[2];}))),
        calculable:false, orient:'horizontal', left:'center', bottom:6,
        itemWidth:12, itemHeight:80, textStyle:{color:t.sub, fontSize:10},
        inRange:{color:[t.dark?'#20262C':'#FBF8F2', main]}},
      series:[{type:'heatmap', data:spec.data,
        /* 计数 + 残差标记：光看色深只知道"这一格密"，
           加上 ▲▼ 才知道"这一格密得反常 / 稀得反常"。 */
        label:{show:true, color:t.dark?'#E7E2D9':'#FFFFFF', fontSize:10,
               formatter:function(p){
                 var r = residMap[p.value[1] + ',' + p.value[0]];
                 if(!p.value[2]) return '';
                 if(r === undefined || Math.abs(r) < 1.96) return String(p.value[2]);
                 return p.value[2] + (r > 0 ? '▲' : '▼'); }},
        itemStyle:{borderColor:t.paper, borderWidth:1.5}}]
    });
  }
  if(type === 'pareto'){
    return Object.assign({}, common, {
      grid:{left:52, right:56, top:26, bottom:74},
      tooltip:Object.assign({trigger:'axis', axisPointer:{type:'shadow'}}, tip()),
      legend:{data:[spec.count_based ? '记录数' : '数值', '累计占比'], bottom:0,
        textStyle:{color:t.sub, fontSize:11}},
      xAxis:Object.assign({type:'category', data:cats,
        axisLabel:{color:t.sub, fontSize:10, interval:0, rotate:32}}, ax),
      yAxis:[Object.assign({type:'value', name:spec.unit||''}, ax),
             Object.assign({type:'value', max:100, axisLabel:{formatter:'{value}%', color:t.sub, fontSize:11}},
                           {axisLine:{lineStyle:{color:t.line}}, axisTick:{show:false}, splitLine:{show:false}})],
      series:[{name:spec.count_based ? '记录数' : '数值', type:'bar', data:spec.values,
                barWidth:'54%', itemStyle:{color:main, borderRadius:[2,2,0,0]}},
              {name:'累计占比', type:'line', yAxisIndex:1, data:spec.cum,
                symbol:'circle', symbolSize:5, lineStyle:{color:t.text, width:2},
                itemStyle:{color:t.text}}]
    });
  }
  if(type === 'graph'){
    var mx = Math.max.apply(null, [1].concat((spec.nodes||[]).map(function(n){return n.value;})));
    return Object.assign({}, common, {
      tooltip:Object.assign({}, tip()),
      series:[{type:'graph', layout:'force', roam:true, draggable:true,
        data:(spec.nodes||[]).map(function(n){
          return {name:n.name, value:n.value,
                  symbolSize: 14 + 26*Math.sqrt(n.value/mx),
                  itemStyle:{color:main}};}),
        edges:(spec.links||[]).map(function(l){
          return {source:l.source, target:l.target, value:l.value,
                  lineStyle:{width:1 + Math.min(4, l.value), color:t.line, curveness:.12}};}),
        force:{repulsion:320, edgeLength:[80,190], gravity:.06},
        label:{show:true, position:'right', color:t.text, fontSize:10},
        labelLayout:{hideOverlap:true},
        lineStyle:{opacity:.65}, emphasis:{focus:'adjacency',
          lineStyle:{color:main, width:3}}}]
    });
  }
  return null;
}

function renderRecordsets(){
  var host = document.getElementById('recordsets-host');
  if(!host) return;
  var sets = (DATA.chart_plan || {}).recordsets || [];
  host.innerHTML = '';
  if(!sets.length) return;
  var tipEl = document.createElement('p');
  tipEl.className = 'plan-intro';
  tipEl.innerHTML = '<b>第一步 · 从正文还原出的记录集</b>（共 ' + sets.length +
    ' 个）：下列维度不是预设的，而是从文档的表格、清单、叙述句中抽取，' +
    '或在全文没有表格时由<b>逐句语言标注重建</b>而来，并逐列判定了数据形态。';
  host.appendChild(tipEl);
  sets.forEach(function(s){
    var card = document.createElement('div');
    card.className = 'rs-card';
    // 列类型从"半透明小字"改成可见的 chip：
    // 表格错位时（序号列里装着"丈夫/儿子"），列类型会立刻显得荒谬 ——
    // `序号·标识` 下面一排中文名，人一眼就看出来。这是最便宜的对齐自检。
    var cols = (s.columns||[]).map(function(c){
      var ty = (s.types||{})[c];
      var mark = TYPE_MARK[ty] || '—';
      return '<span class="rs-col">' + esc(c) +
        '<i class="rs-ty ty-' + esc(ty || 'none') + '">' + mark + '</i></span>';
    }).join('');
    var badge = SRC_LABEL[s.source] || '';
    var warn = s.warn
      ? '<p class="rs-warn">⚠ ' + esc(s.warn) + '</p>' : '';
    card.innerHTML = '<h4>' + esc(s.name) +
      (badge ? '<span class="rs-src">' + esc(badge) + '</span>' : '') +
      (s.warn ? '<span class="rs-src rs-warn-badge">结构自检</span>' : '') + '</h4>' +
      '<p>' + esc(s.note || '') + '</p>' +
      warn +
      '<p class="rs-cols">' + cols + '</p>';
    host.appendChild(card);
  });
}

/* ------------------------------------------------------------
   事实明细表：把"数字在说谁"直接摊开。
   之前主体只在"主体排名/主体构成"这类图里间接出现，改对了也看不见；
   这一节让每条事实可搜索、可核对、可看到是哪一路判定的主体。
------------------------------------------------------------ */
var FACTS = {sets:[], idx:0, q:'', onlyLlm:false};

function factCell(v){
  if(v===null || v===undefined || v==='') return '';
  if(typeof v === 'number'){
    if(Math.abs(v) >= 100000) return fmt(Math.round(v));
    return String(v);
  }
  return esc(String(v));
}

function renderFacts(){
  var sec = document.getElementById('m-facts');
  var tbl = document.getElementById('facts-tbl');
  if(!sec || !tbl) return;
  var sets = ((DATA.chart_plan||{}).recordsets||[]).filter(function(s){
    return (s.preview||[]).length > 0;
  });
  if(!sets.length){
    sec.style.display = 'none';
    var wrap = document.getElementById('facts-debug');
    if(wrap) wrap.style.display = 'none';
    return;
  }
  sec.style.display = '';
  FACTS.sets = sets;
  var pick = 0;
  sets.forEach(function(s,i){ if(s.source === 'triples') pick = i; });
  FACTS.idx = pick;

  var sel = document.getElementById('facts-set');
  sel.innerHTML = sets.map(function(s,i){
    return '<option value="' + i + '">' + esc(s.name) + '（' + s.rows + ' 条）</option>';
  }).join('');
  sel.value = String(pick);
  sel.onchange = function(){ FACTS.idx = parseInt(sel.value,10) || 0; drawFacts(); };

  var q = document.getElementById('facts-q');
  q.oninput = function(){ FACTS.q = (q.value || '').trim(); drawFacts(); };

  var cb = document.getElementById('facts-llm');
  cb.onchange = function(){ FACTS.onlyLlm = !!cb.checked; drawFacts(); };
  drawFacts();
}

function drawFacts(){
  var s = FACTS.sets[FACTS.idx];
  if(!s) return;
  var head = document.getElementById('facts-head');
  var body = document.getElementById('facts-body');
  var cnt = document.getElementById('facts-count');
  var empty = document.getElementById('facts-empty');
  if(!head || !body) return;

  var cols = (s.columns || []).filter(function(c){ return c !== '主体来源'; });
  // 表头带列类型：错位时（`序号` 下面一排中文名）一眼能看出来。
  head.innerHTML = cols.map(function(c){
    var ty = (s.types || {})[c];
    return '<th>' + esc(c) +
      (ty ? '<i class="rs-ty ty-' + esc(ty) + '">' + (TYPE_MARK[ty] || '—') + '</i>' : '') +
      '</th>';
  }).join('');

  // 结构自检：这张表行宽不一致，列名与内容可能没对齐 —— 必须在表头上方说出来。
  var warnEl = document.getElementById('facts-warn');
  if(warnEl){
    if(s.warn){ warnEl.textContent = '⚠ ' + s.warn; warnEl.style.display = ''; }
    else { warnEl.style.display = 'none'; }
  }

  var rows = (s.preview || []);
  var q = FACTS.q.toLowerCase();
  var shown = rows.filter(function(r){
    if(FACTS.onlyLlm && String(r['主体来源'] || '') !== '大模型') return false;
    if(!q) return true;
    return cols.some(function(c){
      return String(r[c] === undefined ? '' : r[c]).toLowerCase().indexOf(q) >= 0;
    });
  });

  body.innerHTML = shown.map(function(r){
    return '<tr>' + cols.map(function(c){
      if(c === '主体'){
        var src = String(r['主体来源'] || '');
        var cls = src === '大模型' ? 'src-llm' : (src ? 'src-rule' : '');
        var tag = src ? '<span class="src-tag ' + cls + '">' + esc(src) + '</span>' : '';
        return '<td>' + factCell(r[c]) + tag + '</td>';
      }
      if(c === '原句') return '<td class="f-ev">' + factCell(r[c]) + '</td>';
      if(c === '数值') return '<td class="num">' + factCell(r[c]) + '</td>';
      return '<td>' + factCell(r[c]) + '</td>';
    }).join('') + '</tr>';
  }).join('');

  if(empty) empty.style.display = shown.length ? 'none' : '';
  var more = s.rows > rows.length ? '（共 ' + s.rows + ' 条，报告内表只带前 ' + rows.length + ' 条）' : '';
  if(cnt) cnt.textContent = '显示 ' + shown.length + ' 条' + more;
}

function renderFindings(){
  var host = document.getElementById('findings-host');
  if(!host) return;
  renderRecordsets();
  var plan = DATA.chart_plan || {};
  var list = plan.findings || [];
  host.innerHTML = '';
  var empty = document.getElementById('findings-empty');
  if(empty) empty.style.display = list.length ? 'none' : '';

  list.forEach(function(f, i){
    var meta = FINDING_META[f.kind] || {label:'分析视角'};
    var sec = document.createElement('section');
    sec.className = 'mod';
    // 卡片色随图走：编号、结论引线都用本图主色，颜色成为"模块分区"信号
    var mc = modColor(f.kind, T());
    sec.style.setProperty('--mc', mc);
    var head = document.createElement('div');
    head.className = 'mod-head';
    head.innerHTML =
      '<span class="mod-no">' + ('0' + (i+1)).slice(-2) + '</span>' +
      '<h2>' + esc(f.title) + '</h2>' +
      '<span class="tag tag-' + (f.strength==='强'?'s':(f.strength==='中'?'m':'w')) + '">' +
        '显著性 ' + f.strength + ' · ' + f.salience + '</span>' +
      '<span class="mod-kind">' + esc(meta.label) + '</span>' +
      (f.derived ? '<span class="tag tag-derived" title="数值为编码/推导所得，非原文字面数值">推导刻度</span>' : '');
    // 数量级悬殊时给一个刻度开关：默认对数（否则尾部类别只有一两像素、等于不存在），
    // 但不锁死——对数轴会压缩倍数感，读者必须能一键切回线性自己对照。
    var tg = null;
    if((f.chart || {}).log_hint){
      tg = document.createElement('button');
      tg.type = 'button';
      tg.className = 'scale-toggle';
      tg.title = '对数刻度放得下跨数量级的数值，但条长表示数量级而非倍数；线性刻度相反';
      head.appendChild(tg);
    }
    sec.appendChild(head);

    // 文字解读档位：off 时 claim 为空，只留图与口径，不渲染结论段
    if(f.claim){
      var claim = document.createElement('p');
      claim.className = 'claim';
      claim.innerHTML = '<span class="claim-mark">' +
        (f.narration === 'llm' ? '结论·模型润色' : '结论') + '</span>' + esc(f.claim);
      sec.appendChild(claim);
    }

    var box = document.createElement('div');
    box.className = 'chart chart-plan';
    box.id = 'fx-chart-' + i;
    var logState = {on: !!((f.chart || {}).log_hint)};
    // 全量展示要配高度：参照报告把 29 类 / 31 省画成长图。
    // 固定 400px 时 26 个类别每根条不到 14px，等于把"全量"变成一团糊。
    var ncat = ((f.chart || {}).categories || []).length;
    if((f.chart || {}).type === 'bar-h' && ncat > 12){
      box.style.height = Math.min(1400, 60 + ncat * 26) + 'px';
    }
    sec.appendChild(box);

    var why = document.createElement('p');
    why.className = 'why';
    why.innerHTML = '<b>为什么用这张图</b>：' + esc(FINDING_WHY[f.kind] || '') +
                    '<br><b>口径</b>：' + esc(f.basis || '');
    sec.appendChild(why);

    if(f.table && f.table.rows && f.table.rows.length){
      var det = document.createElement('details');
      det.className = 'evidence';
      var sum = document.createElement('summary');
      sum.textContent = '展开数据明细（' + f.table.rows.length + ' 行，可复制到论文）';
      det.appendChild(sum);
      det.appendChild(makeTable(f.table));
      sec.appendChild(det);
    }
    host.appendChild(sec);

    if((f.chart || {}).type === 'wordcloud'){
      box.className = 'chart chart-plan cloud-box';
      if(!box.style.height) box.style.height = '360px';
      var words = (f.chart.words || []).slice();
      if(!words.length){
        var cats = f.chart.categories || [];
        var series = ((f.chart.series || [])[0] || {}).data || [];
        words = cats.map(function(c, idx){
          return {name:String(c), value:Number(series[idx]) || 1};
        });
      }
      renderWordCloud(box.id, words, T().palette,
        '"PingFang SC","Microsoft YaHei",sans-serif');
      return;
    }
    var opt = buildOption(f.chart, T(), axisBase(), mc, logState.on);
    if(!opt) return;
    var inst = echarts.init(box, null, {renderer:'canvas'});
    window.chartsMap = window.chartsMap || {};
    window.chartsMap[box.id] = inst;
    charts.push(inst);
    inst.setOption(opt);
    if(tg){
      tg.textContent = logState.on ? '切回线性刻度' : '换成对数刻度';
      tg.onclick = function(){
        logState.on = !logState.on;
        tg.textContent = logState.on ? '切回线性刻度' : '换成对数刻度';
        inst.setOption(buildOption(f.chart, T(), axisBase(), mc, logState.on), true);
      };
    }
  });
}
function esc(s){
  return String(s == null ? '' : s)
    .replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
}
function makeTable(tb){
  var tbEl = document.createElement('table');
  tbEl.className = 'tb';
  var thead = document.createElement('thead');
  var hr = document.createElement('tr');
  (tb.cols||[]).forEach(function(c){ var th=document.createElement('th'); th.textContent=c; hr.appendChild(th); });
  thead.appendChild(hr); tbEl.appendChild(thead);
  var tbody = document.createElement('tbody');
  (tb.rows||[]).forEach(function(r){
    var tr = document.createElement('tr');
    r.forEach(function(v){ var td=document.createElement('td');
      td.textContent = (typeof v === 'number') ? String(v) : (v==null?'':String(v)); tr.appendChild(td); });
    tbody.appendChild(tr);
  });
  tbEl.appendChild(tbody);
  return tbEl;
}

function toggleTheme(){
  var el = document.documentElement;
  el.setAttribute('data-theme', el.getAttribute('data-theme') === 'dark' ? 'light' : 'dark');
  renderAll();
}
function exportJSON(){
  var blob = new Blob([JSON.stringify(DATA, null, 2)], {type:'application/json'});
  var a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = (DATA.doc && DATA.doc.name ? DATA.doc.name : 'docviz') + '-data.json';
  a.click();
  URL.revokeObjectURL(a.href);
}
function exportPNG(){
  charts.forEach(function(c, i){
    if(!c || c.isDisposed()) return;
    var url = c.getDataURL({pixelRatio:2, backgroundColor:'#FFFFFF'});
    var a = document.createElement('a');
    a.href = url; a.download = 'docviz-chart-' + (i+1) + '.png'; a.click();
  });
  var cloudCv = document.querySelector('#chart-cloud canvas');
  if(cloudCv){
    var a2 = document.createElement('a');
    a2.href = cloudCv.toDataURL('image/png');
    a2.download = 'docviz-chart-cloud.png'; a2.click();
  }
}
function download(name, content, mime){
  var blob = (content instanceof Blob) ? content : new Blob([content], {type:mime});
  var a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = name;
  document.body.appendChild(a); a.click(); document.body.removeChild(a);
  setTimeout(function(){ URL.revokeObjectURL(a.href); }, 1500);
}

/* 论文用：把每张图用 SVG 渲染器重绘并导出矢量图（可无损缩放、可转 PDF/EPS） */
function exportSVG(){
  var base = (DATA.doc && DATA.doc.name ? DATA.doc.name.replace(/\.[^.]+$/, '') : 'docviz');
  var names = {structure:'01-章节结构', keywords:'02-高频关键词', pos:'02b-词性分布',
    cloud:'03-词云', phrases:'04-关键短语', topics:'05-主题分布', sentlen:'06-句长分布',
    chaplen:'06b-各章节句长', entities:'07-实体构成', gauge:'08-语气倾向',
    curve:'08b-情绪走势', chaptertone:'08c-章节语气'};
  var n = 0;
  Object.keys(window.chartsMap || {}).forEach(function(id){
    var c = window.chartsMap[id];
    if(!c || c.isDisposed() || !c.__lastOption) return;
    var el = document.getElementById(id);
    if(!el) return;
    var tmp = document.createElement('div');
    tmp.style.cssText = 'position:absolute;left:-99999px;top:0;width:' + el.clientWidth +
      'px;height:' + el.clientHeight + 'px';
    document.body.appendChild(tmp);
    try{
      var s = echarts.init(tmp, null, {renderer:'svg'});
      s.setOption(c.__lastOption);
      var svg = tmp.querySelector('svg');
      if(svg){
        svg.setAttribute('xmlns', 'http://www.w3.org/2000/svg');
        if(!svg.getAttribute('width')) svg.setAttribute('width', el.clientWidth);
        if(!svg.getAttribute('height')) svg.setAttribute('height', el.clientHeight);
        var short = id.replace('chart-', '');
        download(base + '-' + (names[short] || short) + '.svg',
          '<?xml version="1.0" encoding="UTF-8"?>\n' + svg.outerHTML, 'image/svg+xml');
        n++;
      }
      s.dispose();
    }catch(e){}
    document.body.removeChild(tmp);
  });
  /* 词云是自绘位图，另附高分辨率 PNG */
  var cloudCv = document.querySelector('#chart-cloud canvas');
  if(cloudCv) download(base + '-03-词云.png', cloudCv.toDataURL('image/png').split(',')[1]
    ? cloudCv.toDataURL('image/png') : '', 'image/png');
  alert('已导出 ' + n + ' 张矢量 SVG' + (cloudCv ? ' + 词云 PNG' : '') + '。\n' +
        'SVG 可用 Illustrator / Inkscape 打开，或另存为 PDF / EPS 插入论文。');
}

/* 论文用：把主要统计结果导出成 CSV 表格（便于用论文模板重画图表） */
function exportCSV(){
  var rows = [];
  function put(a){ rows.push(a.map(function(v){
    var s = (v === null || v === undefined) ? '' : String(v);
    return /[",\n]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s;
  }).join(',')); }
  /* 自动发现的分析视角：结论、显著性、口径与支撑数据表一并导出，供论文取数 */
  var plan = DATA.chart_plan || {};
  if((plan.findings || []).length){
    put(['自动发现的分析视角']);
    put(['图表类型', '标题', '结论', '显著性', '口径']);
    plan.findings.forEach(function(f){
      put([(FINDING_META[f.kind]||{}).label || f.kind, f.title, f.claim,
           f.strength + '(' + f.salience + ')', f.basis]);
    });
    plan.findings.forEach(function(f){
      put([]);
      put(['【' + f.title + '】支撑数据']);
      put((f.table && f.table.cols) || []);
      ((f.table && f.table.rows) || []).forEach(function(r){ put(r); });
    });
    put([]);
  }
  var rosterOn = DATA.roster && DATA.roster.active;
  if(rosterOn){
    var sc = DATA.roster.school || {};
    put(['名单指标', '数值']);
    if(sc.total != null) put(['立项总数', sc.total]);
    if(sc.distinct != null) put(['单位数', sc.distinct]);
    put([]);
    if((sc.all || []).length){
      put(['单位', '立项数', '占比%'].concat(sc.type_labels || []));
      sc.all.forEach(function(s){
        var row = [s.name, s.count, s.share];
        (s.by_type || []).forEach(function(b){ row.push(b.count); });
        put(row);
      });
      put([]);
    }
    var rg = (DATA.roster.region && DATA.roster.region.regions) || [];
    if(rg.length){
      put(['省份', '项数']);
      rg.forEach(function(r){ put([r.region, r.count]); });
      put([]);
    }
    var hot = (DATA.roster.hot && DATA.roster.hot.top) || [];
    if(hot.length){
      put(['题名热点', '出现项数']);
      hot.forEach(function(w){ put([w.word, w.count]); });
      put([]);
    }
  }else{
  var o = DATA.overview || {};
  put(['指标', '数值']);
  put(['总字数', o.char_total]); put(['不含空格字数', o.char_no_space]);
  put(['中文字符数', o.cjk_chars]); put(['段落数', o.paragraphs]);
  put(['句子数', o.sentences]);
  put(['章节数', (DATA.doc.chapters || []).length]);  /* 与下方章节表同口径：仅正文标题章节 */
  put(['平均句长', o.avg_sentence_len]); put(['句长中位数', o.median_sentence_len]);
  put(['平均段落长', o.avg_paragraph_len]); put(['词汇量', o.vocab_size]);
  put(['词汇丰富度TTR', o.ttr]); put(['预计阅读分钟', o.reading_minutes]);
  put([]);
  put(['章节', '字数', '占比%']);
  (DATA.doc.chapters || []).forEach(function(c){ put([c.title, c.chars, c.percent]); });
  put([]);
  put(['关键词', '综合得分', '词频']);
  (DATA.keywords.top || []).forEach(function(k){ put([k.word, k.score, k.count]); });
  put([]);
  put(['关键短语', '凝固度', '词频']);
  (DATA.phrases.top || []).forEach(function(p){ put([p.phrase, p.score, p.count]); });
  put([]);
  put(['主题', '权重%', '成员词']);
  (DATA.topics.topics || []).forEach(function(t){
    put([t.name, t.percent, (t.words || []).map(function(w){return w.word;}).join(' / ')]);
  });
  put([]);
  put(['实体类型', '实体', '出现次数']);
  ['persons','orgs','places','times','amounts'].forEach(function(k){
    (DATA.entities[k] || []).forEach(function(e){ put([k, e.name, e.count]); });
  });
  put([]);
  put(['章节', '平均句长', '句数', '情感得分', '语气']);
  var toneMap = {};
  (DATA.sentiment.by_chapter || []).forEach(function(s){ toneMap[s.chapter] = s; });
  (DATA.readability.by_chapter || []).forEach(function(c){
    var s = toneMap[c.chapter];
    put([c.chapter, c.avg, c.sentences, s ? s.score : '', s ? s.label : '']);
  });
  }
  
  var base = (DATA.doc && DATA.doc.name ? DATA.doc.name.replace(/\.[^.]+$/, '') : 'docviz');
  download(base + '-统计表.csv', '\ufeff' + rows.join('\n'), 'text/csv;charset=utf-8');
}

var resizeTimer = null;
window.addEventListener('resize', function(){
  charts.forEach(function(c){ if(c && !c.isDisposed()) c.resize(); });
  clearTimeout(resizeTimer);
  resizeTimer = setTimeout(renderAll, 260);
});

/* ---- report customization helpers (search / evidence expand) ---- */
function bindReportSearch(){
  var input = document.getElementById('report-q');
  var countEl = document.getElementById('report-q-count');
  if(!input) return;
  function qs(sel){ return Array.prototype.slice.call(document.querySelectorAll(sel)); }
  function run(){
    var raw = (input.value || '').trim();
    var q = raw.toLowerCase();
    qs('.search-hide').forEach(function(el){ el.classList.remove('search-hide'); });
    var units = qs('.module, .rk-block, .concl-item, .narr-item, table tbody tr, .rk-row');
    if(!q){
      if(countEl){ countEl.hidden = true; countEl.textContent = ''; }
      return;
    }
    var hits = 0, first = null;
    units.forEach(function(el){
      var ok = ((el.textContent || '').toLowerCase().indexOf(q) !== -1);
      el.classList.toggle('search-hide', !ok);
      if(ok){
        hits++;
        if(!first) first = el;
      }
    });
    qs('.mod-group').forEach(function(g){
      var any = g.querySelector('.module:not(.search-hide), .rk-block:not(.search-hide), tr:not(.search-hide), .rk-row:not(.search-hide), .concl-item:not(.search-hide)');
      g.classList.toggle('search-hide', !any);
    });
    if(countEl){
      countEl.hidden = false;
      countEl.textContent = hits ? ('找到 ' + hits + ' 处') : '无匹配结果';
    }
    if(first){
      try { first.scrollIntoView({block:'center', behavior:'smooth'}); } catch (err) {}
    }
  }
  input.addEventListener('input', run);
  input.addEventListener('keydown', function(ev){
    if(ev.key === 'Enter'){ ev.preventDefault(); run(); }
  });
}
function applyEvidenceDefault(){
  var opts = (DATA && DATA.report_options) || {};
  if(opts.show_evidence === false) return;
  Array.prototype.forEach.call(document.querySelectorAll('details.evidence'), function(d){
    d.open = true;
  });
}

bindReportSearch();
applyEvidenceDefault();
renderAll();
