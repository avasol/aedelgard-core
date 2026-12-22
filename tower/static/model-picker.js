/* The brain picker, sorted by the job (2026-12-21).
   chat.html owns the data and the switch; this seam paints the rows:
   window.AeModelPicker.build(picker, models, currentId,
     {isCurrent, pick, marks, tierLabel, providerLabel, tierOrder}). */
(function(){
  // Each sort answers a question a person asks when sourcing a job. The
  // figures are the catalogue's list prices; speed is the catalogue's
  // latency class when it states one, else a guess from the tier (shown
  // in italics). A model the catalogue cannot price sorts last.
  var CACHE_HIT=0.9;
  var SORTS=[
    {id:'provider',label:'By provider',note:'Grouped by provider, strongest tier first.'},
    {id:'cost',label:'Cheapest',note:'List price per 1M tokens, input then output, cheapest first.'},
    {id:'cache',label:'Cheapest with cache',note:'What 1M prompt tokens cost in a long session where '+Math.round(CACHE_HIT*100)+'% of the prompt is read from cache and the rest is written to it. A model with no caching pays full price every turn.'},
    {id:'speed',label:'Fastest',note:'The catalogue\u2019s latency class; where it gives none, a guess from the model\u2019s tier (in italics). Not measured on this machine.'},
    {id:'context',label:'Most context',note:'Largest context window first.'},
    {id:'strongest',label:'Strongest',note:'By the catalogue\u2019s tier: frontier, reasoning, flagship, fast, micro.'}
  ];
  var SORT_KEY='ae.modelSort';
  var sortMode=(function(){ try{ var v=localStorage.getItem(SORT_KEY); return SORTS.some(function(x){return x.id===v;})?v:'provider'; }catch(e){ return 'provider'; } })();
  var _lastPick=null,O=null;
  function num(v){ return (typeof v==='number'&&isFinite(v))?v:null; }
  function money(v){ return v===null?'?':'$'+(+v.toPrecision(3)); }
  function priceIn(m){ return num((m.cost||{}).input_per_1m); }
  function priceOut(m){ return num((m.cost||{}).output_per_1m); }
  function noCache(m){ return m.caching==='none'||m.caching==='explicit_unwired'; }
  function cachePrice(m){
    var c=m.cost||{},inp=num(c.input_per_1m); if(inp===null)return null;
    if(noCache(m))return inp;
    var hit=num(c.cached_input_per_1m); if(hit===null)return null;
    var miss=num(c.cache_write_per_1m); if(miss===null)miss=inp;
    return CACHE_HIT*hit+(1-CACHE_HIT)*miss;
  }
  var LATENCY={'low':{r:1,t:'quick'},'medium':{r:2,t:'medium'},'high':{r:3,t:'slow'}};
  var TIER_SPEED={'micro':1,'fast':1.2,'fast-flagship':2,'flagship':2.6,'reasoning':3,'legacy':2.5};
  function speedOf(m){
    var l=LATENCY[String(m.latency||'').toLowerCase()];
    if(l)return {rank:l.r,text:l.t,guess:false};
    var r=TIER_SPEED[m.tier]; if(r===undefined)return {rank:null,text:'?',guess:false};
    return {rank:r,text:r<1.5?'quick':r<2.5?'medium':'slow',guess:true};
  }
  function ctxOf(m){ return num(m.context_window); }
  function fmtCtx(n){ return n===null?'?':n>=1e6?(+(n/1e6).toPrecision(3))+'M':Math.round(n/1000)+'k'; }
  var STRONG_ORDER=['flagship','reasoning','fast-flagship','fast','micro','legacy'];
  function sortValue(m,mode){
    if(mode==='cost'){ var i=priceIn(m); return i===null?null:i*1e6+(priceOut(m)||0); }
    if(mode==='cache')return cachePrice(m);
    if(mode==='speed')return speedOf(m).rank;
    if(mode==='context'){ var c=ctxOf(m); return c===null?null:-c; }
    if(mode==='strongest'){ var k=STRONG_ORDER.indexOf(m.tier); return k<0?null:k; }
    return null;
  }
  function sorted(models,mode){
    return models.slice().sort(function(a,b){
      var x=sortValue(a,mode),y=sortValue(b,mode);
      if(x!==y){ if(x===null)return 1; if(y===null)return -1; return x-y; }
      return String(a.label||a.id).localeCompare(String(b.label||b.id));
    });
  }
  function cell(cls,label,text,title){
    var el=document.createElement('span'); el.className='mp-m'+(cls?' '+cls:'');
    el.dataset.label=label; el.textContent=text; if(title)el.title=title; return el;
  }
  function buildRow(m,currentId,showWhere){
    var row=document.createElement('div');
    row.title=m.availability_note||'';
    if(m.selectable===false){row.setAttribute('aria-disabled','true');row.style.opacity='0.5';}
    row.className='mp-row'+(O.isCurrent(m,currentId)?' active':'')+(m.key_present===false?' locked':'')+(m.key_health==='failed'?' attention':'');
    row.dataset.id=m.id;
    var left=document.createElement('div'); left.className='mp-left';
    var name=document.createElement('span'); name.className='mp-name'; name.textContent=(m.key_health==='failed'?'⚠ ':'')+(m.label||m.id);
    var tier=document.createElement('span'); tier.className='mp-tier'; tier.textContent=O.tierLabel[m.tier]||m.tier||'';
    left.appendChild(name); left.appendChild(tier);
    if(showWhere){ var wh=document.createElement('span'); wh.className='mp-where'; wh.textContent=O.providerLabel[m.provider]||m.provider||''; left.appendChild(wh); }
    var metrics=document.createElement('div'); metrics.className='mp-metrics';
    var sp=speedOf(m);
    metrics.appendChild(cell((sp.guess?'guess':'')+(sp.rank===null?' unknown':''),'speed',sp.text,
      sp.guess?'Guessed from the '+(O.tierLabel[m.tier]||m.tier)+' tier; the catalogue gives no latency.':(sp.rank===null?'No speed information.':'Catalogue latency: '+m.latency+'.')));
    var pi=priceIn(m),po=priceOut(m);
    metrics.appendChild(pi===null?cell('unknown','in/out',m.cost_str||'no price','The catalogue has no per-token price for this model.')
      :cell('','in/out',money(pi)+' / '+money(po),'Per 1M tokens: '+money(pi)+' input, '+money(po)+' output.'));
    var cp=cachePrice(m);
    metrics.appendChild(cell(cp===null?'unknown':'','cache',noCache(m)&&cp!==null?'\u2205 '+money(cp):money(cp),
      noCache(m)?'No prompt caching under the current wiring: every turn re-sends the full context.':
      cp===null?'The catalogue gives no cached price.':'Per 1M prompt tokens at '+Math.round(CACHE_HIT*100)+'% cache reads: '+money(num((m.cost||{}).cached_input_per_1m))+' cached.'));
    var cx=ctxOf(m); metrics.appendChild(cell(cx===null?'unknown':'','ctx',fmtCtx(cx),cx===null?'Context window unknown.':cx.toLocaleString()+' tokens.'));
    var right=document.createElement('div'); right.className='mp-right';
    O.marks(m,currentId,right);
    row.appendChild(left); row.appendChild(metrics); row.appendChild(right);
    row.addEventListener('click',function(){ O.pick(m); });
    return row;
  }
  function setSort(mode){
    sortMode=mode; try{ localStorage.setItem(SORT_KEY,mode); }catch(e){}
    if(_lastPick)build(_lastPick.picker,_lastPick.models,_lastPick.currentId,_lastPick.opts);
  }
  function buildSortBar(picker){
    var old=document.getElementById('mpSortBar'); if(old)old.remove();
    var oldNote=document.getElementById('mpSortNote'); if(oldNote)oldNote.remove();
    var bar=document.createElement('div'); bar.className='mp-sortbar'; bar.id='mpSortBar';
    bar.setAttribute('role','group'); bar.setAttribute('aria-label','Sort models');
    SORTS.forEach(function(x){
      var b=document.createElement('button'); b.type='button'; b.className='mp-sort'; b.dataset.sort=x.id;
      b.textContent=x.label; b.setAttribute('aria-pressed',x.id===sortMode?'true':'false');
      b.addEventListener('click',function(e){ e.stopPropagation(); setSort(x.id); });
      bar.appendChild(b);
    });
    var note=document.createElement('p'); note.className='mp-sortnote'; note.id='mpSortNote';
    SORTS.forEach(function(x){ if(x.id===sortMode)note.textContent=x.note; });
    picker.parentNode.insertBefore(bar,picker); picker.parentNode.insertBefore(note,picker);
  }
  function buildHead(){
    var h=document.createElement('div'); h.className='mp-head';
    [['Model','provider'],['Speed','speed'],['$ in / out','cost'],['With cache','cache'],['Context','context'],['','']].forEach(function(c){
      var s=document.createElement('span'); s.textContent=c[0];
      if(c[1]){ s.dataset.sort=c[1]; if(c[1]===sortMode)s.className='on'; s.addEventListener('click',function(e){ e.stopPropagation(); setSort(c[1]); }); }
      h.appendChild(s);
    });
    return h;
  }
  function build(picker,models,currentId,opts){
    O=opts;
    _lastPick={picker:picker,models:models,currentId:currentId,opts:opts};
    var keepScroll=picker.scrollTop;
    buildSortBar(picker);
    picker.innerHTML='';
    picker.appendChild(buildHead());
    if(sortMode!=='provider'){
      sorted(models,sortMode).forEach(function(m){ picker.appendChild(buildRow(m,currentId,true)); });
      picker.scrollTop=keepScroll;
      return;
    }
    var byProvider={};
    models.forEach(function(m){ var p=m.provider||'other'; if(!byProvider[p])byProvider[p]=[]; byProvider[p].push(m); });
    Object.keys(byProvider).sort().forEach(function(p){
      var group=byProvider[p]; if(!group||!group.length)return;
      var gEl=document.createElement('div'); gEl.className='mp-group';
      var hdr=document.createElement('div'); hdr.className='mp-provider'; hdr.textContent=O.providerLabel[p]||p; gEl.appendChild(hdr);
      function tord(t){ var i=O.tierOrder.indexOf(t||'unclassified'); return i<0?99:i; }
      group.sort(function(a,b){ return tord(a.tier)-tord(b.tier); });
      group.forEach(function(m){ gEl.appendChild(buildRow(m,currentId,false)); });
      picker.appendChild(gEl);
    });
    picker.scrollTop=keepScroll;
  }
  window.AeModelPicker={build:build};
})();
