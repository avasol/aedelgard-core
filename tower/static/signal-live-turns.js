/**
 * THE LIVE TRAIL — turns the page did not start, drawn while they run.
 *
 * A Tower send streams its own tool calls into its bubble. Every other turn the
 * mind takes (a drone or convoy review, a wake, morning, goodnight, a Discord
 * DM) used to run unseen until its reply landed in history. This file asks the
 * body which such turns are running (GET /api/chat/live, harness/live_turns.py),
 * opens each one's trail (GET /api/chat/live/events) and draws its interim text
 * and tool calls into a bubble of its own, the same way a send does. When the
 * turn ends the bubble steps aside and history paints the finished reply, with
 * its trail behind "View details", exactly as before.
 *
 * Watch only: it never marks the page busy, never holds the composer and never
 * touches the send's stream ledger. Drawing goes through window.AeTrail, which
 * chat.html exposes. Every string lands through the page's own renderers.
 */
(function(){
  var T = window.AeTrail;
  if(!T || !window.EventSource) return;
  var POLL_MS = 3000;
  var watching = {};          // turn_id -> the live bubble's row

  // The turn's name as the person knows it; a Discord id is an address, never shown.
  var NAMES = {drone: 'Drone review', morning: 'Morning', goodnight: 'Goodnight', heartbeat: 'Heartbeat',
               wake: 'Wake', github: 'GitHub', azure: 'Azure DevOps', dead_drop: 'Dead drop', tower: 'Tower', edge: 'Edge'};
  function nameOf(ch){ return NAMES[ch] || (/^discord|^[0-9]+$/.test(ch || '') ? 'Discord' : 'Turn'); }

  // Follow the trail unless the person scrolled up to read: then they stay
  // where they are. Only their own wheel, touch or keys count; the page
  // reflowing (a tray opening under the thread) is not them scrolling away.
  var reading = false, touched = 0;
  var sc = document.getElementById('scroll');
  if(sc){
    ['wheel', 'touchmove', 'keydown', 'mousedown'].forEach(function(t){
      sc.addEventListener(t, function(){ touched = Date.now(); }, {passive: true});
    });
    sc.addEventListener('scroll', function(){
      if(Date.now() - touched < 1500) reading = sc.scrollHeight - sc.scrollTop - sc.clientHeight > 80;
    }, {passive: true});
  }
  // A running turn is the newest thing in the conversation: history painted
  // after it (a page that loads mid-turn) must not bury it.
  function last(){
    for(var k in watching){ var m = watching[k]; if(m && m.parentNode && m.nextElementSibling) m.parentNode.appendChild(m); }
  }
  function draw(fn){
    var s = document.getElementById('scroll');
    var top = s && s.scrollTop;
    fn(); last();
    if(s) s.scrollTop = reading ? top : s.scrollHeight;
  }

  function watch(turnId, channel){
    var body;
    var steps = document.createElement('div'); steps.className = 'steps';
    var label = document.createElement('div'); label.className = 'live-turn-label';
    label.textContent = nameOf(channel) + ' \u00b7 live';
    label.style.cssText = 'font:11px var(--mono,monospace);letter-spacing:.08em;text-transform:uppercase;color:var(--amber);margin:0 0 .4rem';
    var cursor = document.createElement('div'); cursor.innerHTML = '<span class="cursor"></span>';
    draw(function(){ body = T.addMsg('assistant', ''); body.appendChild(label); body.appendChild(steps); body.appendChild(cursor); });
    var es = new EventSource('/api/chat/live/events?turn=' + encodeURIComponent(turnId));
    watching[turnId] = body.closest('.msg') || body;
    function close(){
      es.close(); delete watching[turnId];
      var m = body.closest('.msg') || body;
      if(m.parentNode) m.parentNode.removeChild(m);
      T.loadHistory(false);
    }
    es.onmessage = function(e){
      var ev; try{ ev = JSON.parse(e.data); }catch(_){ return; }
      if(ev.type === 'text' && ev.text){
        var p = document.createElement('div'); p.className = 'interim'; p.innerHTML = T.md(ev.text);
        draw(function(){ steps.appendChild(p); });
      }else if(ev.type === 'tool_start' && ev.name !== 'plan'){
        draw(function(){ T.paintStep(steps, ev.name, ev.input); });
      }else if(ev.type === 'tool_done' && ev.name !== 'plan'){
        draw(function(){ T.sealStep(steps, ev.name, ev.result); });
      }else if(ev.type === 'stream_ended'){
        close();
      }
    };
    es.onerror = function(){ if(es.readyState === 2) close(); };
  }

  function poll(){
    if(document.visibilityState !== 'visible') return;
    fetch('/api/chat/live').then(function(r){ return r.json(); }).then(function(d){
      ((d && d.turns) || []).forEach(function(t){
        if(t && t.turn_id && !watching[t.turn_id] && !T.owns(t.turn_id)) watch(t.turn_id, t.channel);
      });
    }).catch(function(){});
  }
  var thread = document.getElementById('thread');
  if(thread && window.MutationObserver) new MutationObserver(function(){ for(var k in watching){ draw(function(){}); return; } }).observe(thread, {childList: true});
  poll();
  setInterval(poll, POLL_MS);
  document.addEventListener('visibilitychange', poll);
})();
