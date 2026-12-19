/* ── CACHE & CONTEXT PANEL ───────────────────────────────────────────────────
 * The right pop-in's bookkeeping, lifted out of chat.html (THE SEAM) so the
 * template stays under its 4550-line ceiling. chat.html loads this file just
 * above its main inline <script> and only ever calls in through
 * window.AeCachePanel — the template owns no panel state of its own.
 *
 * Everything here reads the body's real numbers from /api/usage:
 *   • .input/.cache_read/.cache_write/.output — the last call (occupancy gauge)
 *   • .totals                                — the agent's running ledger
 *   • .price                                 — the server-computed price card
 *   • .cache                                 — the canonical cache descriptor
 *                                              shared with Prompt Studio
 *
 * Exposed seam:
 *   window.AeCachePanel = {
 *     pollUsage, recordUsage, syncCtxMax, setModelCaching, paintCacheHint, fmt
 *   }
 * ────────────────────────────────────────────────────────────────────────── */
(function(){
  "use strict";

  // ── cache & context panel — real counts from the model's own usage ──
  var CTX_MAX=200000;
  // ── THE HONEST TILL (2026-09-28) ──────────────────────────────────────
  // The panel no longer GUESSES a price from the model's name. It renders
  // the price card computed once, server-side, in /api/usage ('price') —
  // {billing, rate_per_1m, read_mult, write_mult}. Dollars appear ONLY when
  // billing==='metered' and a real catalogue rate is known. A brokered
  // (flat-subscription) or local brain has no per-token charge, so it shows
  // no dollar figure; an unpriced brain shows none either. We never invent
  // one — the old family-guess printed a ~19x fiction for a mis-named model.
  var priceCard=null;
  function computeNet(t){
    if(!priceCard||priceCard.billing!=='metered'||!priceCard.rate_per_1m) return null;
    var reads=t.cache_read||0, writes=t.cache_write||0;
    var rm=(priceCard.read_mult==null?0.10:priceCard.read_mult);
    var wm=(priceCard.write_mult==null?1.25:priceCard.write_mult);
    return (reads*(1-rm) - writes*(wm-1))*priceCard.rate_per_1m/1e6;
  }
  function moneyText(net){
    var el=document.getElementById('mSaved'); if(!el) return;
    var b=priceCard?priceCard.billing:'unknown';
    if(b==='subscription'){
      el.textContent='n/a · flat subscription'; el.className='mval';
      el.title='This brain is brokered by Aedelgard on a flat subscription — no per-token charge, so there is no dollar saving to show. The token counts above are real.';
      return;
    }
    if(b==='free'){
      el.textContent='n/a · local brain'; el.className='mval';
      el.title='This brain runs locally — nothing is billed per token, so there is no dollar saving to show.';
      return;
    }
    if(net===null){
      el.textContent='— · no price data'; el.className='mval';
      el.title="No catalogue price is known for this brain, so no dollar figure is shown. We do not guess one.";
      return;
    }
    el.className='mval ok';
    el.textContent=(net<0?'≈ −$':'≈ $')+Math.abs(net).toFixed(4);
    var rm=Math.round(100*(priceCard.read_mult==null?0.10:priceCard.read_mult));
    var wm=(priceCard.write_mult>1)?(' +'+Math.round(100*(priceCard.write_mult-1))+'% write premium'):' (no write premium)';
    el.title='Net estimate at this brain’s real catalogue price ($'+(priceCard.rate_per_1m)+'/MTok input): cached reads bill at '+rm+'% of base'+wm+'.';
  }
  var MIN_CACHE=4096;
  var ctxTokens=0, sessTokens=0, totReads=0, savedUSD=0, turns=0, hitTurns=0;
  var lastUsageSig = '';     // dedupe /api/usage records
  // THE TRUE LEDGER: the body keeps the books; this panel merely reads them.
  // Totals are the agent's own per-call accounting (/api/usage .totals) —
  // every call since it last woke, mid-cascade and self-initiated turns
  // included. Survives page reloads. The browser no longer guesses.
  function applyTotals(t){
    if(!t||!t.calls)return;
    turns=t.calls; hitTurns=t.hit_calls||0; totReads=t.cache_read||0;
    sessTokens=(t.input||0)+(t.cache_read||0)+(t.cache_write||0)+(t.output||0);
    // NET savings: reads save ~90% of the base input rate, MINUS the 25%
    // premium the cache writes cost. Early in a waking this is honestly
    // negative — the cache has not paid for itself yet.
    savedUSD=computeNet(t)||0;
    document.getElementById('mReads').textContent=fmt(totReads);
    document.getElementById('mHit').textContent=turns?Math.round(hitTurns/turns*100)+'%':'—';
    paintCacheHint();
    moneyText(computeNet(t));
    document.getElementById('mSess').textContent=fmt(sessTokens);
  }
  function recordUsage(u){
    var sig=JSON.stringify(u); if(sig===lastUsageSig)return; lastUsageSig=sig;
    var read=u.cache_read||0, create=u.cache_write||0, inp=u.input||0, outp=u.output||0;
    // THE HONEST GAUGE (v0.25.21): occupancy = input+cache_read+cache_write only.
    // Output tokens are NOT part of the current window; they join the next prompt as history.
    // Bug: adding output here inflated the gauge by one full reply (~40k on long tool cascades).
    // Assignment (not +=) self-heals after self-initiated turns and FALLS when the mind compacts.
    ctxTokens=inp+read+create;
    paintCacheHint();
    var pct=Math.min(100,ctxTokens/CTX_MAX*100);
    var fill=document.getElementById('ctxFill'); if(fill) fill.style.height=pct+'%';
    var tok=document.getElementById('ctxTok'); if(tok) tok.textContent=fmt(ctxTokens);
    var d=document.getElementById('liveDot');
    if(d){ d.classList.add('on'); setTimeout(function(){d.classList.remove('on');},900); }
  }
  // ── THE LIVING GAUGE (v0.19.3) + THE TRUE LEDGER (v0.21.12): poll the
  // agent's REAL usage. The last call feeds the occupancy gauge; the running
  // totals feed every counter. The done-event nudges the poll so numbers
  // land the moment a turn finishes.
  // ── ONE TRUTH FOR CACHING MODE ────────────────────────────────────────
  // /api/usage carries the canonical descriptor {mode, ttl_seconds, label,
  // writes_reported} computed server-side (prompt_anatomy.cache_mode_for) —
  // the same one Prompt Studio renders. The panel reads IT, never a guess
  // from the model's name.
  var cacheMode=null;
  // THE HONEST DIAL (2026-08-29): which caching mode the CURRENT brain
  // actually has under this wiring — "automatic" | "explicit_unwired" |
  // "none" | null (unknown/hardcoded-fallback list, no Aedelsten data).
  // Set from the catalogue only until /api/usage .cache answers; paintCacheHint()
  // reads it so a brain that structurally cannot cache (every Bedrock model
  // today) says so, instead of "warming" forever.
  var modelCaching = null;
  function cacheModeText(c){
    if(!c||!c.mode) return '—';
    if(c.mode==='implicit') return 'implicit';
    if(c.mode==='explicit'){
      var ttl=c.ttl_seconds===3600?'1h':(c.ttl_seconds===300?'5m':'');
      return ttl?'explicit · '+ttl:'explicit';
    }
    if(c.mode==='none') return 'none';
    return c.mode;
  }
  function applyCacheMode(c){
    if(!c||!c.mode) return;
    cacheMode=c;
    modelCaching=c.mode;   // paintCacheHint() reads this
    var el=document.getElementById('mCacheMode');
    if(el){
      el.textContent=cacheModeText(c);
      el.title=(c.label||c.mode)+(c.writes_reported
        ? ' Cache writes are reported and billed separately.'
        : ' No separate cache-write tokens are billed.');
    }
    paintCacheHint();
  }
  // The gauge's ceiling: the lifetime ledger reports the brain's real window
  // (u.lifetime.limits.context_window) — use it when present.
  function syncCtxMax(n){
    if(!(n>0)) return;
    CTX_MAX=n;
    var m=document.getElementById('ctxMax'); if(m) m.textContent=fmt(CTX_MAX);
    var f=document.getElementById('ctxFill'); if(f) f.style.height=Math.min(100,ctxTokens/CTX_MAX*100)+'%';
  }
  function pollUsage(){
    fetch('/api/usage').then(function(r){return r.json();}).then(function(u){
      if(!u) return;
      var n={input:u.input||0,cache_read:u.cache_read||0,
             cache_write:u.cache_write||0,output:u.output||0};
      if(n.input||n.cache_read||n.cache_write||n.output) recordUsage(n);
      if(u.price) priceCard=u.price;
      // THE CANONICAL MODE: /api/usage .cache, shared with Prompt Studio.
      applyCacheMode(u.cache);
      var lim=u.lifetime&&u.lifetime.limits;
      if(lim&&lim.context_window>0) syncCtxMax(lim.context_window);
      applyTotals(u.totals);
    }).catch(function(){});
  }
  function fmt(n){return n>=1000?(n/1000).toFixed(n>=10000?0:1)+'k':String(n);}
  function paintCacheHint(){
    var hit=document.getElementById('mHit');
    if(!hit) return;
    // THE HONEST DIAL (2026-08-29): a brain with caching:"none" under this
    // wiring (every Bedrock model today — Nova, DeepSeek, Qwen, Claude-via-
    // Bedrock, all of it, since BedrockNovaProvider sends no cache
    // directives regardless of the underlying vendor) was told "warming"
    // forever — implying caching was coming any moment. It structurally
    // isn't, under this wiring. Say so.
    if(modelCaching==='implicit'||modelCaching==='automatic'){
      // IMPLICIT (Gemini 4 / OpenAI direct): the provider manages the cache
      // window itself. There is no TTL to count down and no separate
      // cache-write token count — so never imply either.
      if(turns===0 || ctxTokens<MIN_CACHE){
        hit.textContent='warming';
        hit.title='This brain caches implicitly — the provider warms the prefix on its own once the shared context passes ~'+Math.round(MIN_CACHE/1000)+'k tokens. Below that nothing can be cached; nothing is wrong.';
      } else {
        hit.title='This brain caches implicitly: the provider manages the window and bills no separate cache-write tokens — reads still bill at a discount.';
      }
      return;
    }
    if(modelCaching==='none'){
      hit.textContent='n/a'; hit.title="This brain can't cache under the current wiring — nothing to warm, nothing wrong.";
      return;
    }
    if(turns===0 || ctxTokens<MIN_CACHE){
      var why = modelCaching==='explicit_unwired'
        ? 'This brain has its own explicit caching API that Aedelgard hasn\'t wired yet — no discount will appear regardless of context size.'
        : 'Caching engages once the shared context passes ~'+Math.round(MIN_CACHE/1000)+'k tokens for this model. Below that, the API cannot cache — nothing is wrong.';
      hit.textContent = modelCaching==='explicit_unwired' ? 'unwired' : 'warming';
      hit.title = why;
    }
  }
  // The catalogue's `caching` flag is only a FALLBACK: /api/usage .cache is
  // the canonical descriptor, so once usage has told us the mode we keep it.
  function setModelCaching(mode){
    if(!cacheMode) modelCaching = mode || null;
    paintCacheHint();
  }

  // The seam: everything chat.html is allowed to call.
  window.AeCachePanel = {
    pollUsage: pollUsage,
    recordUsage: recordUsage,
    syncCtxMax: syncCtxMax,
    setModelCaching: setModelCaching,
    paintCacheHint: paintCacheHint,
    fmt: fmt
  };

  // ── the Helm: #panelToggle fold/unfold + the vertical tab rail ────────
  var panelWired=false;
  function initPanel(){
    if(panelWired) return;   // idempotent: parse-time and DOMContentLoaded may both call
    var p=document.getElementById('cachepanel'), t=document.getElementById('panelToggle');
    if(!p||!t) return;       // panel markup not parsed yet — DOMContentLoaded retries
    panelWired=true;
    // the initial fold must land before first paint — no 280ms transition, so
    // workspace geometry (e.g. #brainStrip) is final immediately
    p.classList.add('no-anim');
    try{ if(localStorage.getItem('ae_helm_fold')!=='0') p.classList.add('folded'); }catch(_){}
    if(window.innerWidth<=820) p.classList.add('folded');
    void p.offsetWidth; p.classList.remove('no-anim');
    t.textContent=p.classList.contains('folded')?'⟨':'⟩';
    t.addEventListener('click',function(){ var f=p.classList.toggle('folded'); t.textContent=f?'⟨':'⟩';
      try{ localStorage.setItem('ae_helm_fold',f?'1':'0'); }catch(_){} if(!f) pollUsage(); });
    // the vertical rail: one hand, four instruments
    var tabs=document.querySelectorAll('.helm-tab'), panes=document.querySelectorAll('.helm-pane');
    function show(name){
      var found=false;
      panes.forEach(function(pn){ var on=pn.getAttribute('data-pane')===name; pn.style.display=on?'':'none'; if(on)found=true; });
      if(!found){ panes.forEach(function(pn){ pn.style.display=pn.getAttribute('data-pane')==='cache'?'':'none'; }); name='cache'; }
      tabs.forEach(function(tb){ tb.classList.toggle('on',tb.getAttribute('data-helm')===name); });
    }
    var saved=null; try{ saved=localStorage.getItem('ae_helm_tab'); }catch(_){}
    show(saved||'cache');
    tabs.forEach(function(tb){ tb.addEventListener('click',function(){
      var n=tb.getAttribute('data-helm'); show(n);
      try{ localStorage.setItem('ae_helm_tab',n); }catch(_){} }); });
  }
  // Wire the Helm at once when the panel markup is already parsed above (this
  // script is loaded just before the page's main inline script), so the panel
  // never flashes open. DOMContentLoaded covers a head-placed load.
  initPanel();
  if(document.readyState==='loading'){ document.addEventListener('DOMContentLoaded',initPanel); }

  pollUsage();setInterval(pollUsage,12000);
})();
