/* ── THE TIDE (T2) ───────────────────────────────────────────────────────────
 * The drone view's viewer: the compact #tideChip in the top bar and the docked
 * #tide panel above the composer. Lifted out of chat.html (THE SEAM) so the
 * template stays under its 4550-line ceiling — chat.html loads this file right
 * after /static/chat-cache-panel.js and keeps only the markup. The look lives
 * in /static/tide.css.
 *
 * The view renders ONLY what /api/drone/tide sent: no invented percentage, no
 * invented verdict. Every string lands through textContent, never as markup.
 *
 * Exposed seam:
 *   window.AE_RENDER.tide      — the renderer, so the pulse client can paint
 *   localStorage['aedelgard.tide.open'] ('1' unfolded, '0' folded) — the
 *                              pilot's last choice, folded to the chip by default
 * ────────────────────────────────────────────────────────────────────────── */
(function(){
  // ── THE TIDE (T2): drone progress from the body's own clocks ──
  function _tideElapsed(sec){
    var s=Math.max(0, Math.floor(sec||0));
    return Math.floor(s/60)+':'+String(s%60).padStart(2,'0');
  }
  function _tideHoldLocal(iso){
    var d=new Date(iso); if(isNaN(d.getTime())) return null;
    return String(d.getHours()).padStart(2,'0')+':'+String(d.getMinutes()).padStart(2,'0');
  }
  function _tideMeta(lane, stallS){
    if(lane.state==='running'){
      return 'step '+(lane.steps||0)+' / '+(lane.max_steps!=null?lane.max_steps:'?');
    }
    if(lane.state==='stalled'){
      var mins=Math.floor((lane.silent_s||0)/60);
      var limit=Math.round(((stallS!=null?stallS:900))/60);
      return 'no activity for '+mins+' min \u00b7 limit '+limit+' min';
    }
    return lane.verdict||'';
  }
  function _tideVerdictKind(v){
    if(v==null) return '';
    var s=String(v).trim().toLowerCase();
    if(s==='pass'||s==='passed'||s==='ok'||s==='success'||s==='succeeded') return 'pass';
    if(s==='fail'||s==='failed'||s==='failure'||s==='bad'||s==='error') return 'fail';
    return '';
  }
  function _tideLane(lane, stallS){
    var el=document.createElement('div'); el.className='tide-lane';
    el.setAttribute('data-job', lane.id||'');
    el.setAttribute('data-state', lane.state||'');
    var cells=document.createElement('div'); cells.className='tide-cells';
    cells.setAttribute('role','progressbar');
    cells.setAttribute('aria-valuemin','0');
    cells.setAttribute('aria-valuenow', String(lane.steps||0));
    var max=lane.max_steps;
    if(max!=null) cells.setAttribute('aria-valuemax', String(max));
    cells.setAttribute('aria-valuetext',
      (max!=null ? 'step '+(lane.steps||0)+' of '+max+', '+(lane.state||'')
                 : 'step '+(lane.steps||0)+', '+(lane.state||'')));
    if(max!=null){
      var n=Math.max(0, Math.floor(max));
      var used=Math.min(lane.steps||0, n);
      var at=lane.steps||0;
      for(var i=0;i<n;i++){
        var c=document.createElement('div'); c.className='tide-cell';
        if(i<used) c.classList.add('used');
        if(lane.state==='running' && at<n && i===at) c.classList.add('now');
        cells.appendChild(c);
      }
    }
    el.appendChild(cells);
    var meta=document.createElement('div'); meta.className='tide-meta';
    var verdict=_tideVerdictKind(lane.verdict);
    // The lane carries its own verdict too, so CSS can tint the bars: a done
    // bar that failed is red, not green. Text stays textContent-only.
    var laneVerdict=(lane.verdict!=null && String(lane.verdict).trim())
      ? (verdict || String(lane.verdict).trim().toLowerCase()) : '';
    if(laneVerdict) el.setAttribute('data-verdict', laneVerdict);
    if(verdict){
      meta.setAttribute('data-verdict', verdict);
      var badge=document.createElement('span');
      badge.className='tide-verdict';
      badge.setAttribute('data-verdict', verdict);
      // A pass is the drone's own run speaking (its tests, its finish call):
      // nothing outside the drone's room has checked it, so it reads amber
      // CLAIMED, never a green PASS. A fail stays red: a claimed failure is
      // still worth stopping for.
      if(verdict==='pass'){
        badge.textContent='claimed \u00b7 '+String(lane.verdict);
        badge.title='The drone\u2019s own run reported '+String(lane.verdict)+'. Nothing outside the drone has verified it yet.';
      } else {
        badge.textContent=String(lane.verdict);
      }
      meta.appendChild(badge);
    }
    var metaText=_tideMeta(lane, stallS);
    if(metaText && !(verdict && metaText===String(lane.verdict))){
      if(meta.childNodes.length) meta.appendChild(document.createTextNode(' \u00b7 '));
      meta.appendChild(document.createTextNode(String(metaText)));
    }
    el.appendChild(meta);
    return el;
  }
  function _tideGroup(g, stallS, deadlineS){
    var grp=document.createElement('div'); grp.className='tide-group';
    var head=document.createElement('div'); head.className='tide-head';
    var name=document.createElement('span'); name.className='tide-name';
    name.textContent=g.convoy ? g.convoy : 'Solo job';
    head.appendChild(name);
    if(!g.convoy){
      var snippet='';
      var soloLane=(g.lanes&&g.lanes[0])||null;
      if(soloLane && typeof soloLane.task==='string') snippet=soloLane.task;
      snippet=String(snippet).replace(/\s+/g,' ').trim();
      if(snippet){
        if(snippet.length>72) snippet=snippet.slice(0,71).trim()+'\u2026';
        var taskEl=document.createElement('span');
        taskEl.className='tide-task';
        taskEl.textContent=snippet;
        head.appendChild(taskEl);
      }
    }
    if(g.elapsed_s!=null){
      var el=document.createElement('span'); el.className='tide-elapsed';
      el.textContent=_tideElapsed(g.elapsed_s);
      head.appendChild(el);
    }
    if(g.hold_ends_at){
      var local=_tideHoldLocal(g.hold_ends_at);
      if(local){ var hs=document.createElement('span'); hs.className='tide-hold'; hs.textContent='results held until '+local;
        hs.title='Finished drones\u2019 results wait here until the rest of the convoy finishes or '+local+', whichever comes first, then reach the mind together.';
        head.appendChild(hs); }
    }
    grp.appendChild(head);
    if(g.convoy){
      var clock=document.createElement('div'); clock.className='tide-clock';
      var fill=document.createElement('div'); fill.className='tide-clock-fill';
      var scale=null;
      if(g.hold_ends_at && g.started_at){
        var h=new Date(g.hold_ends_at).getTime(), s=new Date(g.started_at).getTime();
        if(!isNaN(h)&&!isNaN(s)&&h>s) scale=(h-s)/1000;
      }
      if(scale==null) scale=Math.max(deadlineS||0, g.elapsed_s||0);
      var w=0;
      if(scale>0) w=Math.min(100, Math.max(0, (g.elapsed_s||0)/scale*100));
      fill.style.width=w+'%';
      clock.appendChild(fill); grp.appendChild(clock);
    }
    (g.lanes||[]).forEach(function(lane){ grp.appendChild(_tideLane(lane, stallS)); });
    var summ=document.createElement('div'); summ.className='tide-summary';
    summ.textContent=g.summary||'';
    grp.appendChild(summ);
    return grp;
  }
  function _tideRender(d){
    var chip=document.getElementById('tideChip'), tide=document.getElementById('tide');
    if(!chip||!tide) return;
    var groups=(d&&d.groups)||[];
    if(!groups.length){
      chip.hidden=true; tide.hidden=true; tide.classList.remove('stale');
      return;
    }
    chip.hidden=false; tide.hidden=false; tide.classList.remove('stale');
    var atWork=(d&&d.at_work)||0, stalled=(d&&d.stalled)||0;
    var stallS=(d&&d.stall_s), deadlineS=(d&&d.deadline_s);
    chip.textContent='';
    chip.appendChild(document.createTextNode(atWork+' at work'));
    if(stalled>0){
      var badge=document.createElement('span'); badge.className='tide-stalled';
      badge.textContent=stalled+' stalled'; chip.appendChild(badge);
    }
    var hairs=document.createElement('span'); hairs.className='tide-hairs';
    var all=[];
    groups.forEach(function(g){ (g.lanes||[]).forEach(function(l){ all.push(l); }); });
    all.slice(0,6).forEach(function(l){
      var h=document.createElement('span'); h.className='tide-hair';
      var f=document.createElement('span'); f.className='tide-hair-fill';
      var pct=0;
      if(l.max_steps!=null && l.max_steps>0) pct=Math.min(100, Math.floor((l.steps||0)/l.max_steps*100));
      f.style.width=pct+'%';
      f.setAttribute('data-state', l.state||'');
      var hairVerdict=_tideVerdictKind(l.verdict) || (l.verdict!=null ? String(l.verdict).trim().toLowerCase() : '');
      if(hairVerdict) f.setAttribute('data-verdict', hairVerdict);
      h.appendChild(f); hairs.appendChild(h);
    });
    chip.appendChild(hairs);
    tide.textContent='';
    var body=document.createElement('div'); body.className='tide-body';
    groups.forEach(function(g){ body.appendChild(_tideGroup(g, stallS, deadlineS)); });
    tide.appendChild(body);
  }
  function _tidePoll(){ if(window.AE_PULSE_LIVE) return;
    fetch('/api/drone/tide').then(function(r){ if(!r.ok) throw new Error('tide '+r.status); return r.json(); })
      .then(function(d){ _tideRender(d||{}); })
      .catch(function(){ var t=document.getElementById('tide'); if(t) t.classList.add('stale'); });
  }
  // Folded to the compact chip by default; the pilot's last choice is
  // remembered locally (guarded — storage may be unavailable or hostile).
  (function(){ var c=document.getElementById('tideChip');
    var KEY='aedelgard.tide.open', t=document.getElementById('tide');
    function applyTideCollapsed(collapsed){
      if(!t) return;
      t.classList.toggle('collapsed', !!collapsed);
      if(c) c.setAttribute('aria-expanded', collapsed?'false':'true');
    }
    var isOpen=false;
    try { isOpen=(localStorage.getItem(KEY)==='1'); } catch(e) { isOpen=false; }
    applyTideCollapsed(!isOpen);
    if(c) c.addEventListener('click', function(){
      var collapsed=!t.classList.contains('collapsed');
      applyTideCollapsed(collapsed);
      try { localStorage.setItem(KEY, collapsed?'0':'1'); } catch(e) {}
    });
  })();
  (window.AE_RENDER=window.AE_RENDER||{}).tide=_tideRender; _tidePoll();
  setInterval(_tidePoll, 5000);
})();
