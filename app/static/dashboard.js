/* Admin Dashboard sound + motion + live counters (ui.md §5.1).
   8 sounds WebAudio synth se (0KB file). Sound sirf important event
   par — har tap/click par nahi (ui.md §5.1 ka niyam; click tick
   2026-12-21 ko spec ke mutaabiq hataya gaya).
   Recipes animation-sound-demo.html se demo-exact hain (2026-12-21).
   Sound kabhi akela signal nahi — har sound ke saath toast/badge/card
   badlav bhi hota hai.
   Default: sound ON (Prakash ka 2026-12-20 faisla — preview wale sounds
   asal dashboard me bhi bajne chahiye). Pehli baar koi stored preference
   na ho to ON; user ne Settings se OFF kiya ho to OFF hi rahega.
   Sound/motion ka single source of truth localStorage hai
   (key: wa-dashboard-sound-motion-v1); server toggle render nahi karta,
   settings.html me checkbox sirf default-ON paint ke liye checked hai
   aur JS load par localStorage se sync ho jata hai. */
(function () {
  var LS_KEY = 'wa-dashboard-sound-motion-v1';
  var settings = { sound: true, volume: 0.7, motion: 'full' };
  try {
    var raw = localStorage.getItem(LS_KEY);
    if (raw) {
      var parsed = JSON.parse(raw);
      if (parsed && typeof parsed === 'object') {
        if (typeof parsed.sound === 'boolean') settings.sound = parsed.sound;
        if (typeof parsed.volume === 'number') settings.volume = Math.min(1, Math.max(0, parsed.volume));
        if (parsed.motion === 'kam' || parsed.motion === 'full') settings.motion = parsed.motion;
      }
    }
  } catch (e) { /* localStorage na mile to defaults (sound ON) */ }

  function save() {
    try { localStorage.setItem(LS_KEY, JSON.stringify(settings)); } catch (e) {}
  }

  function applyMotion() {
    document.body.classList.toggle('motion-kam', settings.motion === 'kam');
    document.body.classList.toggle('motion-full', settings.motion === 'full');
  }

  /* ---------------- WebAudio synth sounds ---------------- */
  var audioCtx = null;
  var audioReady = false;
  function ctx() {
    try {
      if (!audioCtx) {
        var AC = window.AudioContext || window.webkitAudioContext;
        if (!AC) return null;
        audioCtx = new AC();
      }
      if (audioCtx.state === 'suspended') {
        var p = audioCtx.resume();
        if (p && p.catch) p.catch(function () {});
      }
      return audioCtx;
    } catch (e) { return null; }
  }

  /* Browser policy: pehle user gesture se pehle sound nahi baj sakta.
     Pehle pointerdown/keydown par context banao/resume karo; tab tak
     playSound chup-chaap no-op rahega (throw kabhi nahi). */
  function unlockAudio() {
    if (audioReady) return;
    audioReady = true;
    ctx();
  }
  document.addEventListener('pointerdown', unlockAudio, { once: true, passive: true });
  document.addEventListener('keydown', unlockAudio, { once: true });

  function tone(freq, startOffset, dur, type, gainPeak) {
    if (!audioReady) return;
    var ac = ctx();
    if (!ac || ac.state !== 'running') return;
    try {
      var t0 = ac.currentTime + startOffset;
      var osc = ac.createOscillator();
      var gain = ac.createGain();
      osc.type = type || 'sine';
      osc.frequency.setValueAtTime(freq, t0);
      var peak = (gainPeak || 0.22) * settings.volume;
      gain.gain.setValueAtTime(0.0001, t0);
      gain.gain.exponentialRampToValueAtTime(Math.max(peak, 0.0002), t0 + 0.015);
      gain.gain.exponentialRampToValueAtTime(0.0001, t0 + dur);
      osc.connect(gain).connect(ac.destination);
      osc.start(t0);
      osc.stop(t0 + dur + 0.05);
    } catch (e) { /* sound fail ho to UI kabhi na ruke */ }
  }

  /* Demo-exact recipes (animation-sound-demo.html, Prakash approved
     2026-12-21): frequency/delay/duration/wave/peak sab demo jaisa.
     Volume setting peak ko scale karti hai (demo slider ki tarah). */
  var SOUNDS = {
    booking: function () { tone(1318, 0, 0.16, 'sine'); tone(1760, 0.09, 0.22, 'sine'); },
    pop: function () { tone(620, 0, 0.09, 'sine', 0.16); tone(920, 0.05, 0.1, 'sine', 0.14); },
    success: function () { tone(523, 0, 0.14, 'triangle'); tone(659, 0.09, 0.14, 'triangle'); tone(784, 0.18, 0.14, 'triangle'); tone(1046, 0.27, 0.26, 'triangle'); },
    approval: function () { tone(880, 0, 0.13, 'square', 0.1); tone(880, 0.17, 0.13, 'square', 0.1); tone(1174, 0.34, 0.24, 'square', 0.1); },
    handoff: function () { tone(659, 0, 0.18, 'triangle'); tone(523, 0.2, 0.3, 'triangle'); tone(659, 0.55, 0.18, 'triangle'); tone(523, 0.75, 0.3, 'triangle'); },
    error: function () { tone(164, 0, 0.28, 'sawtooth', 0.12); },
    order: function () { tone(987, 0, 0.1, 'sine'); tone(1318, 0.07, 0.22, 'sine'); },
    report: function () { tone(784, 0, 0.2, 'sine', 0.15); tone(1046, 0.16, 0.3, 'sine', 0.15); }
  };
  /* Purane call sites 'message' naam use karte hain — demo ka 'pop' hi hai. */
  SOUNDS.message = SOUNDS.pop;

  function playSound(name, force) {
    if (!settings.sound && !force) return;
    var fn = SOUNDS[name];
    if (fn) fn();
  }

  /* ---------------- Toast (sound ke saath hamesha dikhta hai) ---------------- */
  var toastEl = null;
  var toastTimer = null;
  /* showToast default me 'message' (toast) sound bajata hai; jis jagah
     khaas sound pehle hi baja ho wahan silent=true bhejo taaki do sound
     ek saath na bajein. */
  function showToast(text, silent) {
    if (!toastEl) {
      toastEl = document.createElement('div');
      toastEl.id = 'toast';
      document.body.appendChild(toastEl);
    }
    toastEl.textContent = text;
    toastEl.classList.add('show');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { toastEl.classList.remove('show'); }, 3200);
    if (!silent) playSound('message');
  }

  function notify(name, text) {
    playSound(name);
    if (text) showToast(text, true);
  }

  /* ---------------- Count-up numbers (spec band 200-350ms) ---------------- */
  function countUp(el) {
    var target = parseFloat(el.getAttribute('data-count'));
    if (isNaN(target)) return;
    if (settings.motion === 'kam' || window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
      el.textContent = String(target);
      return;
    }
    var start = null;
    var durMs = 320;
    function step(ts) {
      if (!start) start = ts;
      var p = Math.min(1, (ts - start) / durMs);
      el.textContent = String(Math.round(target * p));
      if (p < 1) requestAnimationFrame(step);
    }
    requestAnimationFrame(step);
  }

  /* ---------------- Confirm modal ("Pakka?") ---------------- */
  var pendingForm = null;
  function openConfirm(message, form) {
    pendingForm = form;
    var backdrop = document.getElementById('confirm-modal');
    if (!backdrop) return;
    var text = document.getElementById('confirm-text');
    if (text) text.textContent = message;
    backdrop.classList.add('show');
  }
  function closeConfirm() {
    pendingForm = null;
    var backdrop = document.getElementById('confirm-modal');
    if (backdrop) backdrop.classList.remove('show');
  }

  /* ---------------- Pending approvals badge ---------------- */
  function badgeText(n) { return n > 99 ? '99+' : String(n); }

  function updatePendingBadges(count) {
    var n = parseInt(count, 10);
    if (isNaN(n)) return;
    /* P19: sirf Approvals wale badge — bell ka count notifications ka hai */
    document.querySelectorAll('[data-pending-badge]').forEach(function (b) {
      b.textContent = badgeText(n);
      if (n <= 0) { b.setAttribute('hidden', ''); b.style.display = 'none'; }
      else { b.removeAttribute('hidden'); b.style.display = ''; }
    });
    var pc = document.getElementById('pending-count');
    if (pc) pc.textContent = String(n);
  }

  /* P19: bell badge = na-dekhi notifications (live poll ka notif_unseen) */
  function updateNotifBadge(count) {
    var n = parseInt(count, 10);
    if (isNaN(n)) return;
    document.querySelectorAll('[data-notif-badge]').forEach(function (b) {
      b.textContent = badgeText(n);
      if (n <= 0) { b.setAttribute('hidden', ''); b.style.display = 'none'; }
      else { b.removeAttribute('hidden'); b.style.display = ''; }
    });
  }

  function currentPendingCount() {
    var b = document.querySelector('[data-pending-badge]');
    if (b) { var v = parseInt(b.textContent, 10); if (!isNaN(v)) return v; }
    var pc = document.getElementById('pending-count');
    if (pc) { var v2 = parseInt(pc.textContent, 10); if (!isNaN(v2)) return v2; }
    return 0;
  }

  /* Naya pending badge dikhe to approval sound (badge sound = approval).
     Page load par sound policy ki wajah se pehle gesture ke baad hi
     bajega; gesture ho chuka ho to turant. */
  var badgeSoundPlayed = false;
  function maybeBadgeSound() {
    if (badgeSoundPlayed) return;
    if (currentPendingCount() <= 0) return;
    badgeSoundPlayed = true;
    playSound('approval');
  }

  /* ---------------- Approvals live counter (fetch decide) ---------------- */
  function initDecideForms() {
    document.querySelectorAll('form.decide-form').forEach(function (form) {
      form.addEventListener('submit', function (ev) {
        /* Pakka modal pehle: confirm na hua ho to modal wala handler
           rokega; confirmed submit par hi fetch chalega. */
        if (form.hasAttribute('data-confirm') && form.dataset.confirmed !== '1') return;
        if (!window.fetch || !window.FormData) return; /* purana browser: normal submit */
        ev.preventDefault();
        var buttons = form.querySelectorAll('button, input[type="submit"]');
        buttons.forEach(function (b) { b.disabled = true; });
        var card = form.closest('[data-approval-card]') || form.closest('.card');
        var body;
        try { body = new FormData(form); } catch (e) { form.submit(); return; }
        fetch(form.action, {
          method: 'POST',
          body: body,
          credentials: 'same-origin',
          headers: { 'X-Requested-With': 'fetch', 'Accept': 'application/json' }
        }).then(function (resp) {
          var ct = (resp.headers.get('content-type') || '').toLowerCase();
          if (!resp.ok || ct.indexOf('application/json') === -1) throw new Error('non-json');
          return resp.json();
        }).then(function (data) {
          if (!data || data.ok !== true) throw new Error('not-ok');
          var rejected = data.decision === 'rejected' ||
            (!data.decision && /Reject/.test(data.message || ''));
          var finishDecide = function () {
            if (card && card.parentNode) card.parentNode.removeChild(card);
            if (!document.querySelector('[data-approval-card]')) {
              var holder = document.querySelector('.card-stagger');
              if (holder && !document.getElementById('approvals-empty')) {
                var empty = document.createElement('div');
                empty.className = 'card';
                empty.id = 'approvals-empty';
                empty.innerHTML = '<div class="empty-state"><div class="big">Koi pending approval nahi hai</div><div>Jab AI ko bada discount ya risky kaam milega, wo yahan tumhari haan maangega.</div></div>';
                holder.appendChild(empty);
              }
            }
          };
          if (typeof data.pending_count !== 'undefined') updatePendingBadges(data.pending_count);
          else updatePendingBadges(Math.max(0, currentPendingCount() - 1));
          if (rejected) {
            /* Demo: reject par shake + error buzz, phir card hatao. */
            playSound('error');
            showToast(data.message || txt('rejected', 'Reject ho gaya'), true);
            if (card) { card.classList.remove('shake'); void card.offsetWidth; card.classList.add('shake'); }
            setTimeout(finishDecide, settings.motion === 'kam' ? 60 : 680);
          } else {
            /* Demo: approve par check-draw + success sound, phir card hatao. */
            playSound('success');
            showToast(data.message || txt('decision-saved', 'Faisla save ho gaya'), true);
            if (card) {
              var chk = document.createElement('div');
              chk.className = 'checkwrap pop-in';
              chk.innerHTML = '<svg class="checksvg" viewBox="0 0 26 26" aria-hidden="true"><circle cx="13" cy="13" r="11"/><path d="M8 13.5 L11.5 17 L18 9.5"/></svg>Approve ho gaya';
              card.appendChild(chk);
            }
            setTimeout(finishDecide, settings.motion === 'kam' ? 60 : 900);
          }
        }).catch(function () {
          /* Fetch/JSON fail: asal form submit par wapas (server redirect
             wala purana raasta) — faisla kabhi khoye nahi. */
          buttons.forEach(function (b) { b.disabled = false; });
          form.submit();
        });
      });
    });
  }

  /* ---------------- Live events (dashboard khula ho tab) ----------------
     Har 15s /dashboard/api/live-counts poll: nayi booking/order par usi
     ka sound, approval/handoff badhne par alert sound, naye customer
     message par halka pop, aur subah report chime din me ek baar —
     har sound ke saath badge bounce + toast. Pehle poll par baseline
     banta hai — purane counts par sound nahi bajta. Tab hidden ho to
     poll rukta hai; wapas dikhne par turant ek poll. Sound kabhi akela
     nahi — toast hamesha saath. */
  var liveBaseline = null;
  var liveTimer = null;
  function bounceBadges() {
    document.querySelectorAll('[data-pending-badge], .bell-badge, .nav-badge').forEach(function (b) {
      if (parseInt(b.textContent, 10) > 0) {
        b.classList.remove('bounce'); void b.offsetWidth; b.classList.add('bounce');
      }
    });
  }
  function setLiveNumber(key, value) {
    document.querySelectorAll('[data-live="' + key + '"]').forEach(function (el) {
      if (el.textContent !== String(value)) {
        el.textContent = String(value);
        el.classList.remove('pop-in'); void el.offsetWidth; el.classList.add('pop-in');
      }
    });
  }
  /* Subah report chime (ui.md §5.1: "Subah ki report ready → shaant
     report chime"): din me ek hi baar. localStorage me aaj ki tareekh
     (server ki report_date, business timezone) store hoti hai; tareekh
     badli ho aur audio gesture ho chuka ho tabhi chime + toast —
     gesture se pehle tareekh store nahi karte, warna chime kho jayega.
     Usi poll me koi bada event ho to chime agle poll par (do sound
     ek saath nahi). */
  var REPORT_CHIME_KEY = 'wa-report-chime-date';
  /* S-11 notification toggles (server settings → body data-notif-*):
     toggle band ho to us event ka sound+toast nahi bajega. Badge count
     phir bhi sach dikhega (count DB read hai, alert nahi). */
  function notifOn(name) {
    var v = document.body.getAttribute('data-notif-' + name);
    return v === null || v === '1';
  }
  function maybeReportChime(reportDate) {
    if (!reportDate || !audioReady || !settings.sound) return;
    if (!notifOn('report')) return;
    var stored = null;
    try { stored = window.localStorage.getItem(REPORT_CHIME_KEY); } catch (e) { /* storage na mile to chup */ }
    if (stored === reportDate) return;
    try { window.localStorage.setItem(REPORT_CHIME_KEY, reportDate); } catch (e) { /* ignore */ }
    playSound('report');
    showToast(txt('morning-report', 'Subah ki report taiyaar hai'), true);
  }
  function livePoll() {
    if (!window.fetch) return;
    if (document.hidden) return;
    fetch('/dashboard/api/live-counts', {
      credentials: 'same-origin',
      headers: { 'Accept': 'application/json' }
    }).then(function (resp) {
      if (!resp.ok) throw new Error('live-counts ' + resp.status);
      return resp.json();
    }).then(function (d) {
      if (!d || d.ok !== true) return;
      updatePendingBadges(d.pending_approvals);
      if (typeof d.notif_unseen !== 'undefined') updateNotifBadge(d.notif_unseen);
      setLiveNumber('bookings_today', d.bookings_today);
      setLiveNumber('pending_approvals', d.pending_approvals);
      setLiveNumber('open_handoffs', d.open_handoffs);
      setLiveNumber('orders_today', d.orders_today);
      setLiveNumber('failed_jobs', d.failed_jobs);
      if (!liveBaseline) { liveBaseline = d; maybeReportChime(d.report_date); return; }
      var prev = liveBaseline;
      liveBaseline = d;
      var events = [];
      if ((d.latest_booking_id || 0) > (prev.latest_booking_id || 0)) {
        events.push({ sound: 'booking', text: 'Nayi ' + (d.action_singular || 'booking') + ' aayi' });
      }
      if ((d.latest_order_id || 0) > (prev.latest_order_id || 0)) {
        events.push({ sound: 'order', text: 'Naya order aaya' });
      }
      if ((d.latest_approval_id || 0) > (prev.latest_approval_id || 0) && notifOn('approval')) {
        events.push({ sound: 'approval', text: 'Naya approval pending hai' });
      }
      if ((d.latest_handoff_id || 0) > (prev.latest_handoff_id || 0) && notifOn('handoff')) {
        events.push({ sound: 'handoff', text: 'Customer ko insaan chahiye — handoff aaya' });
      }
      /* Naya garam lead → lead alert (S-11 toggle): halka pop + toast. */
      if ((d.latest_lead_id || 0) > (prev.latest_lead_id || 0) && d.latest_lead_hot && notifOn('lead')) {
        events.push({ sound: 'pop', text: 'Naya garam lead aaya — Leads me dekho' });
      }
      /* Naya customer message → halka pop (ui.md §5.1). Booking/order
         banane wala message bhi message hai — usi poll me booking ya
         order event ho to pop chhodo, sirf bada event bajega. */
      var hasBigEvent = events.some(function (e) { return e.sound === 'booking' || e.sound === 'order'; });
      if (!hasBigEvent && (d.latest_message_id || 0) > (prev.latest_message_id || 0)) {
        events.push({
          sound: 'pop',
          text: 'Naya message aaya' + (d.latest_message_customer ? ' — ' + d.latest_message_customer : '')
        });
      }
      if (!events.length) { maybeReportChime(d.report_date); return; }
      /* Ek poll me kai event: sabse urgent sound (handoff > approval >
         booking > order > message pop), toast me sab likha aayega. */
      var order = { handoff: 0, approval: 1, booking: 2, order: 3, pop: 4 };
      events.sort(function (a, b) { return order[a.sound] - order[b.sound]; });
      playSound(events[0].sound);
      showToast(events.map(function (e) { return e.text; }).join(' · '), true);
      bounceBadges();
    }).catch(function () { /* poll fail: chup raho, agla poll try karega */ });
  }
  function initLivePoll() {
    if (!document.body.classList.contains('has-sidebar')) return; /* sirf login ke baad */
    livePoll();
    liveTimer = setInterval(livePoll, 15000);
    document.addEventListener('visibilitychange', function () {
      if (!document.hidden) livePoll();
    });
  }

  /* ---------------- Services: price tap-to-edit ---------------- */
  function closePriceForms(exceptForm) {
    document.querySelectorAll('form.price-form').forEach(function (f) {
      if (f === exceptForm) return;
      f.setAttribute('hidden', '');
      var wrap = f.closest('.card') || f.parentNode;
      if (wrap) {
        var disp = wrap.querySelector('.price-display');
        if (disp) { disp.removeAttribute('hidden'); disp.setAttribute('aria-expanded', 'false'); }
      }
    });
  }
  function initPriceToggle() {
    document.addEventListener('click', function (ev) {
      var toggle = ev.target.closest ? ev.target.closest('.price-display[data-price-toggle], .price-display') : null;
      if (toggle) {
        var wrap = toggle.closest('.card') || toggle.parentNode;
        var form = wrap ? wrap.querySelector('form.price-form') : null;
        if (!form) return;
        ev.preventDefault();
        closePriceForms(form);
        toggle.setAttribute('hidden', '');
        toggle.setAttribute('aria-expanded', 'true');
        form.removeAttribute('hidden');
        var input = form.querySelector('input:not([type="hidden"])');
        if (input) { input.focus(); if (input.select) input.select(); }
        return;
      }
      var cancel = ev.target.closest ? ev.target.closest('.price-cancel') : null;
      if (cancel) {
        var cwrap = cancel.closest('.card') || cancel.parentNode;
        var cform = cancel.closest('form.price-form') || (cwrap ? cwrap.querySelector('form.price-form') : null);
        if (!cform) return;
        ev.preventDefault();
        cform.setAttribute('hidden', '');
        var disp2 = cwrap ? cwrap.querySelector('.price-display') : null;
        if (disp2) { disp2.removeAttribute('hidden'); disp2.setAttribute('aria-expanded', 'false'); disp2.focus(); }
      }
    });
  }

  /* ---------------- Onboarding wizard ---------------- */
  function initWizard() {
    var steps = Array.prototype.slice.call(document.querySelectorAll('.wizard-step[data-step]'));
    if (!steps.length) return;
    steps.sort(function (a, b) {
      return (parseInt(a.getAttribute('data-step'), 10) || 0) - (parseInt(b.getAttribute('data-step'), 10) || 0);
    });
    var total = steps.length;
    /* Shuruaati step server (DB sthiti) se aata hai — hamesha Step 1 nahi */
    var _initEl = document.querySelector('[data-initial-step]');
    var _initStep = _initEl ? parseInt(_initEl.getAttribute('data-initial-step'), 10) : 1;
    var current = Math.min(Math.max((_initStep || 1) - 1, 0), total - 1);
    var progress = document.querySelector('.wizard-progress');
    var label = document.querySelector('[data-wizard-label]');
    function render() {
      steps.forEach(function (s, i) {
        if (i === current) s.removeAttribute('hidden'); else s.setAttribute('hidden', '');
      });
      if (label) label.textContent = 'Step ' + (current + 1) + ' of ' + total;
      if (progress) {
        var dots = progress.querySelectorAll('[data-wizard-dot], .wizard-dot, .dot');
        dots.forEach(function (d, i) {
          d.classList.toggle('active', i === current);
          d.classList.toggle('done', i < current);
          if (i === current) d.setAttribute('aria-current', 'step'); else d.removeAttribute('aria-current');
        });
        var bar = progress.querySelector('[data-wizard-bar], .wizard-bar-fill');
        if (bar) bar.style.width = Math.round(((current + 1) / total) * 100) + '%';
        progress.setAttribute('aria-valuenow', String(current + 1));
        progress.setAttribute('aria-valuemax', String(total));
      }
    }
    function go(idx) {
      if (idx < 0 || idx >= total) return;
      current = idx;
      render();
      var top = steps[current];
      if (top && top.scrollIntoView) top.scrollIntoView({ behavior: settings.motion === 'kam' ? 'auto' : 'smooth', block: 'start' });
    }
    document.addEventListener('click', function (ev) {
      if (!ev.target.closest) return;
      var gotoBtn = ev.target.closest('[data-goto]');
      if (gotoBtn) { ev.preventDefault(); go((parseInt(gotoBtn.getAttribute('data-goto'), 10) || 1) - 1); }
      else if (ev.target.closest('.wizard-next')) { ev.preventDefault(); go(current + 1); }
      else if (ev.target.closest('.wizard-back')) { ev.preventDefault(); go(current - 1); }
    });
    render();
  }

  /* ---------------- Settings unsaved warning ---------------- */
  function initUnsavedWarn() {
    var forms = document.querySelectorAll('form[data-unsaved-warn], #settings-form');
    var seen = [];
    forms.forEach(function (form) {
      if (seen.indexOf(form) !== -1) return;
      seen.push(form);
      var dirty = false;
      form.addEventListener('input', function () { dirty = true; });
      form.addEventListener('change', function () { dirty = true; });
      form.addEventListener('submit', function () { dirty = false; });
      window.addEventListener('beforeunload', function (ev) {
        if (dirty) { ev.preventDefault(); ev.returnValue = ''; }
      });
    });
  }

  /* ---------------- PWA: service worker + install ---------------- */
  var deferredInstall = null;
  function installButtons() {
    return document.querySelectorAll('[data-install-btn], #install-app-btn, .install-app-btn');
  }
  function showInstallButtons() {
    installButtons().forEach(function (b) { b.removeAttribute('hidden'); b.style.display = ''; });
    document.querySelectorAll('[data-install-row]').forEach(function (r) { r.removeAttribute('hidden'); });
  }
  function hideInstallButtons() {
    installButtons().forEach(function (b) { b.setAttribute('hidden', ''); });
    document.querySelectorAll('[data-install-row]').forEach(function (r) { r.setAttribute('hidden', ''); });
  }
  function isStandalone() {
    return (window.matchMedia && window.matchMedia('(display-mode: standalone)').matches) || window.navigator.standalone === true;
  }
  function initPwa() {
    if ('serviceWorker' in navigator) {
      navigator.serviceWorker.register('/dashboard/sw.js', { scope: '/dashboard/' }).catch(function () {});
    }
    window.addEventListener('beforeinstallprompt', function (ev) {
      ev.preventDefault();
      deferredInstall = ev;
      if (!isStandalone()) showInstallButtons();
    });
    window.addEventListener('appinstalled', function () {
      deferredInstall = null;
      hideInstallButtons();
      notify('success', 'App install ho gaya');
    });
    document.addEventListener('click', function (ev) {
      if (!ev.target.closest) return;
      var btn = ev.target.closest('[data-install-btn], #install-app-btn, .install-app-btn');
      if (!btn) return;
      if (!deferredInstall) return;
      deferredInstall.prompt();
      var choice = deferredInstall.userChoice;
      deferredInstall = null;
      if (choice && choice.then) {
        choice.then(function (res) {
          if (res && res.outcome === 'accepted') hideInstallButtons();
        }).catch(function () {});
      }
    });
    /* iOS Safari me beforeinstallprompt nahi aata — hint dikhao. */
    var ua = navigator.userAgent || '';
    var isIos = /iPhone|iPad|iPod/i.test(ua) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
    if (isIos && !isStandalone()) {
      document.querySelectorAll('[data-install-hint]').forEach(function (h) { h.removeAttribute('hidden'); });
      document.querySelectorAll('[data-install-row]').forEach(function (r) { r.removeAttribute('hidden'); });
      document.querySelectorAll('[data-install-ios-line]').forEach(function (h) { h.removeAttribute('hidden'); });
      document.querySelectorAll('[data-install-default-line]').forEach(function (h) { h.setAttribute('hidden', ''); });
    }
    if (isStandalone()) hideInstallButtons();
  }

  document.addEventListener('DOMContentLoaded', function () {
    applyMotion();

    /* Page par server ka msg/err aaya ho to toast + sound (sound OFF ho to sirf toast).
       Server data-sound bhej sakta hai (booking/order/report/handoff/approval);
       na bheje to success. Page load par gesture nahi hua hota, isliye sound
       pehle gesture ke baad hi sunega — toast hamesha dikhega. */
    var body = document.body;
    var pageMsg = body.getAttribute('data-msg');
    var pageErr = body.getAttribute('data-err');
    var pageSound = body.getAttribute('data-sound') || 'success';
    if (pageMsg) notify(pageSound, pageMsg);
    if (pageErr) {
      playSound('error');
      showToast(pageErr, true);
      var errCard = document.querySelector('.alert-err');
      if (errCard) errCard.classList.add('shake');
    }
    /* Gesture ke baad pending-badge sound + page-msg sound ek baar */
    var gestureSoundsDone = false;
    function onFirstGesture() {
      if (gestureSoundsDone) return;
      gestureSoundsDone = true;
      if (pageMsg) playSound(pageSound);
      if (pageErr) playSound('error');
      maybeBadgeSound();
    }
    document.addEventListener('pointerdown', onFirstGesture, { once: true, passive: true });
    document.addEventListener('keydown', onFirstGesture, { once: true });

    /* Bell badge bounce jab pending approvals hon */
    document.querySelectorAll('[data-pending-badge], .bell-badge').forEach(function (badge) {
      if (parseInt(badge.textContent, 10) > 0) badge.classList.add('bounce');
    });

    /* Count-up */
    document.querySelectorAll('[data-count]').forEach(countUp);

    /* Confirm wale forms: data-confirm="Pakka?" */
    document.querySelectorAll('form[data-confirm]').forEach(function (form) {
      form.addEventListener('submit', function (ev) {
        if (form.dataset.confirmed === '1') return;
        ev.preventDefault();
        openConfirm(form.getAttribute('data-confirm') || 'Pakka?', form);
      });
    });
    var yesBtn = document.getElementById('confirm-yes');
    var noBtn = document.getElementById('confirm-no');
    if (yesBtn) yesBtn.addEventListener('click', function () {
      if (pendingForm) {
        var form = pendingForm;
        closeConfirm();
        form.dataset.confirmed = '1';
        form.requestSubmit ? form.requestSubmit() : form.submit();
      }
    });
    if (noBtn) noBtn.addEventListener('click', closeConfirm);
    var backdropEl = document.getElementById('confirm-modal');
    if (backdropEl) backdropEl.addEventListener('click', function (ev) {
      if (ev.target === backdropEl) closeConfirm();
    });

    /* S-11 Sound & Animation controls */
    var soundToggle = document.getElementById('sound-toggle');
    var volumeSlider = document.getElementById('sound-volume');
    var motionToggle = document.getElementById('motion-toggle');
    if (soundToggle) {
      soundToggle.checked = settings.sound;
      soundToggle.addEventListener('change', function () {
        settings.sound = soundToggle.checked;
        save();
        if (settings.sound) { playSound('success', true); showToast(txt('sound-on', 'Sound chalu ho gaya'), true); }
        else showToast(txt('sound-off', 'Sound band ho gaya'), true);
      });
    }
    if (volumeSlider) {
      volumeSlider.value = String(Math.round(settings.volume * 100));
      volumeSlider.addEventListener('input', function () {
        settings.volume = Math.min(1, Math.max(0, parseInt(volumeSlider.value, 10) / 100));
        save();
      });
      volumeSlider.addEventListener('change', function () { playSound('message', true); });
    }
    if (motionToggle) {
      motionToggle.checked = settings.motion === 'kam';
      motionToggle.addEventListener('change', function () {
        settings.motion = motionToggle.checked ? 'kam' : 'full';
        save();
        applyMotion();
        showToast(settings.motion === 'kam' ? txt('motion-less', 'Motion kam ho gaya') : txt('motion-full', 'Motion full ho gaya'));
      });
    }

    /* "Sound suno" test buttons — ye khud gesture hain, context yahin
       resume hoga; sound OFF ho tab bhi sunai dega (sun kar faisla). */
    document.querySelectorAll('[data-sound-test]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        unlockAudio();
        var name = btn.getAttribute('data-sound-test');
        playSound(name, true);
        showToast(txt('this-sound', 'Ye "{name}" wala sound hai').replace('{name}', btn.textContent.trim()), true);
      });
    });

    initDecideForms();
    initLivePoll();
    initPriceToggle();
    initWizard();
    initUnsavedWarn();
    initPwa();
    initLogin();
    initSubmitGuard();
    initDateTimePickers();
    initBookings();
    initNotifRead();
    initHistoryBack();
  });

  /* ---------------- Login (S-1): eye toggle + loading + error sound ----
     Pure UI hai — koi data-claim nahi. Error par shake server-side
     class se aata hai; error sound pehle gesture par bajta hai
     (ui.md §5.1, demo-exact 'error' recipe). */
  function initLogin() {
    var eyeBtn = document.querySelector('[data-eye-toggle]');
    var passInput = document.getElementById('password');
    if (eyeBtn && passInput) {
      eyeBtn.addEventListener('click', function () {
        var show = passInput.type === 'password';
        passInput.type = show ? 'text' : 'password';
        eyeBtn.setAttribute('aria-pressed', show ? 'true' : 'false');
        eyeBtn.setAttribute('aria-label', show ? 'Password chhupao' : 'Password dikhao');
        var openIcon = eyeBtn.querySelector('.eye-open');
        var closedIcon = eyeBtn.querySelector('.eye-closed');
        if (openIcon) openIcon.hidden = show;
        if (closedIcon) closedIcon.hidden = !show;
        passInput.focus();
      });
    }
    var loginForm = document.querySelector('[data-login-form]');
    if (loginForm) {
      var loginSent = false;
      loginForm.addEventListener('submit', function (ev) {
        if (loginSent) { ev.preventDefault(); return; }
        loginSent = true;
        var btn = loginForm.querySelector('[data-login-btn]');
        if (!btn) return;
        btn.disabled = true;
        btn.setAttribute('aria-busy', 'true');
        btn.textContent = txt('login-loading', 'Login ho raha hai…');
      });
    }
    /* Galat login par field-error dikhta hai — pehle gesture par error
       sound (pageErr wala toast yahan nahi, error card me hi hai). */
    if (document.querySelector('.field-error')) {
      var loginErrSoundDone = false;
      var onLoginGesture = function () {
        if (loginErrSoundDone) return;
        loginErrSoundDone = true;
        playSound('error');
      };
      document.addEventListener('pointerdown', onLoginGesture, { once: true, passive: true });
      document.addEventListener('keydown', onLoginGesture, { once: true });
    }
  }


  /* ---------------- Preview-match visual wiring (2026-12-21) ----------------
     Sirf visual vyavhaar — sound recipes is block me nahi hain. */
  function initPreviewMatch() {
    /* Price editor: aria-controls se form kholo, price dikhta rahe */
    document.addEventListener('click', function (ev) {
      if (!ev.target.closest) return;
      var toggle = ev.target.closest('.price-display[data-price-toggle]');
      if (toggle && toggle.getAttribute('aria-controls')) {
        var form = document.getElementById(toggle.getAttribute('aria-controls'));
        if (form) {
          ev.preventDefault();
          ev.stopPropagation();
          var willOpen = form.hasAttribute('hidden');
          document.querySelectorAll('form.price-form').forEach(function (f) { f.setAttribute('hidden', ''); });
          document.querySelectorAll('.price-display[data-price-toggle]').forEach(function (t) { t.setAttribute('aria-expanded', 'false'); });
          if (willOpen) {
            form.removeAttribute('hidden');
            toggle.setAttribute('aria-expanded', 'true');
            var input = form.querySelector('input:not([type="hidden"])');
            if (input) { input.focus(); if (input.select) input.select(); }
          }
          return;
        }
      }
      var closer = ev.target.closest('[data-price-cancel]');
      if (closer) {
        var cform = closer.closest('form.price-form');
        if (cform) {
          cform.setAttribute('hidden', '');
          var t2 = document.querySelector('[aria-controls="' + cform.id + '"]');
          if (t2) { t2.setAttribute('aria-expanded', 'false'); t2.focus(); }
        }
      }
    }, true);

    /* Service/staff switch: badalte hi form submit */
    document.querySelectorAll('[data-svc-toggle]').forEach(function (box) {
      box.addEventListener('change', function () {
        var f = box.closest('form');
        if (f) f.submit();
      });
    });

    /* Add-service form toggle */
    var addToggle = document.querySelector('[data-add-svc-toggle]');
    if (addToggle) {
      var addForm = document.querySelector('.add-svc-form');
      addToggle.addEventListener('click', function () {
        if (!addForm) return;
        var open = addForm.hasAttribute('hidden');
        if (open) { addForm.removeAttribute('hidden'); addToggle.setAttribute('aria-expanded', 'true'); }
        else { addForm.setAttribute('hidden', ''); addToggle.setAttribute('aria-expanded', 'false'); }
      });
      var addClose = document.querySelector('[data-add-svc-close]');
      if (addClose) addClose.addEventListener('click', function () {
        addForm.setAttribute('hidden', '');
        addToggle.setAttribute('aria-expanded', 'false');
        addToggle.focus();
      });
    }

    /* Settings: profile Edit toggle */
    var editBtn = document.querySelector('[data-profile-edit]');
    if (editBtn) {
      editBtn.addEventListener('click', function () {
        var panel = document.querySelector('.profile-edit');
        if (!panel) return;
        var open = panel.hasAttribute('hidden');
        if (open) { panel.removeAttribute('hidden'); editBtn.setAttribute('aria-expanded', 'true'); }
        else { panel.setAttribute('hidden', ''); editBtn.setAttribute('aria-expanded', 'false'); }
      });
    }

    /* Settings: type badla to note dikhao */
    var typeNote = document.querySelector('[data-type-note]');
    if (typeNote) {
      var currentType = null;
      document.querySelectorAll('input[name="biz_type"]').forEach(function (r) {
        if (r.checked) currentType = r.value;
        r.addEventListener('change', function () {
          if (r.checked && currentType && r.value !== currentType) typeNote.removeAttribute('hidden');
          else typeNote.setAttribute('hidden', '');
        });
      });
    }

    /* Settings: hours switch (closed_ checkbox) — time inputs band/chalu */
    document.querySelectorAll('[data-hours-toggle]').forEach(function (box) {
      box.addEventListener('change', function () {
        var row = box.closest('.hours-row');
        if (!row) return;
        row.classList.toggle('is-off', box.checked);
        row.querySelectorAll('input[type="time"], [data-dt-raw], [data-dt-display], .dt-btn').forEach(function (inp) { inp.disabled = box.checked; });
      });
    });

    /* Settings: discount stepper (−/+ ₹100) */
    var dInput = document.querySelector('[data-discount-input]');
    var dVal = document.querySelector('[data-discount-val]');
    if (dInput && dVal) {
      var renderDiscount = function () {
        var v = parseInt(dInput.value, 10) || 0;
        dVal.textContent = '₹' + v.toLocaleString('en-IN');
        var minus = document.querySelector('[data-discount-minus]');
        if (minus) minus.disabled = v <= 0;
      };
      var stepDiscount = function (delta) {
        var v = Math.max(0, (parseInt(dInput.value, 10) || 0) + delta);
        dInput.value = String(v);
        renderDiscount();
        dInput.dispatchEvent(new Event('input', { bubbles: true }));
      };
      var minusBtn = document.querySelector('[data-discount-minus]');
      var plusBtn = document.querySelector('[data-discount-plus]');
      if (minusBtn) minusBtn.addEventListener('click', function () { stepDiscount(-100); });
      if (plusBtn) plusBtn.addEventListener('click', function () { stepDiscount(100); });
      renderDiscount();
    }

    /* Settings: volume % label */
    var vol = document.getElementById('sound-volume');
    var volLabel = document.querySelector('[data-vol-label]');
    if (vol && volLabel) {
      var renderVol = function () { volLabel.textContent = vol.value + '%'; };
      vol.addEventListener('input', renderVol);
      renderVol();
    }

    /* Settings: motion chips Full/Kam — purana #motion-toggle hi sach hai */
    var motionToggle = document.getElementById('motion-toggle');
    var motionBtns = document.querySelectorAll('[data-motion]');
    if (motionToggle && motionBtns.length) {
      var renderMotion = function () {
        var kam = motionToggle.checked;
        motionBtns.forEach(function (b) {
          b.classList.toggle('on', (b.getAttribute('data-motion') === 'kam') === kam);
        });
      };
      motionBtns.forEach(function (b) {
        b.addEventListener('click', function () {
          motionToggle.checked = b.getAttribute('data-motion') === 'kam';
          motionToggle.dispatchEvent(new Event('change', { bubbles: true }));
          renderMotion();
        });
      });
      motionToggle.addEventListener('change', renderMotion);
      renderMotion();
    }

    /* Wizard: "Baad me dalunga" — seedha step par jao */
    document.addEventListener('click', function (ev) {
      if (!ev.target.closest) return;
      var gotoBtn = ev.target.closest('[data-goto]');
      if (!gotoBtn) return;
      var target = parseInt(gotoBtn.getAttribute('data-goto'), 10);
      if (!target) return;
      var steps = document.querySelectorAll('.wizard-step[data-step]');
      steps.forEach(function (st) {
        var n = parseInt(st.getAttribute('data-step'), 10);
        if (n === target) st.removeAttribute('hidden'); else st.setAttribute('hidden', '');
      });
      document.querySelectorAll('[data-wizard-dot], .wizard-dot').forEach(function (d, i) {
        d.classList.toggle('active', i + 1 === target);
        d.classList.toggle('done', i + 1 < target);
      });
    });

    /* Documents: file chuna to naam dikhao; dropzone click + drag-drop
       bhi asal me file input se juda hai (DB-change test 2026-12-21:
       "PDF yahan dalo" wala hissa sirf dikhawa nahi hona chahiye). */
    var fileInput = document.querySelector('[data-file-input]');
    var fileName = document.querySelector('[data-file-name]');
    if (fileInput && fileName) {
      var showFileName = function () {
        if (fileInput.files && fileInput.files.length) {
          fileName.textContent = 'Chuna gaya: ' + fileInput.files[0].name;
          fileName.removeAttribute('hidden');
        } else {
          fileName.setAttribute('hidden', '');
        }
      };
      /* P21: preview flow — file chunte hi upload (alag button nahi) */
      var submitUpload = function () {
        showFileName();
        if (!fileInput.files || !fileInput.files.length) return;
        var form = document.querySelector('[data-upload-form]');
        if (!form) return;
        if (form.requestSubmit) form.requestSubmit(); else form.submit();
      };
      fileInput.addEventListener('change', submitUpload);
      var chooseBtn = document.querySelector('[data-choose-file]');
      if (chooseBtn) chooseBtn.addEventListener('click', function () { fileInput.click(); });
      var dropzone = document.querySelector('[data-dropzone]');
      if (dropzone) {
        dropzone.addEventListener('click', function (ev) {
          if (ev.target.closest('button, select, input, label, a')) return;
          fileInput.click();
        });
        dropzone.addEventListener('dragover', function (ev) {
          ev.preventDefault();
          dropzone.classList.add('drag-over');
        });
        dropzone.addEventListener('dragleave', function () {
          dropzone.classList.remove('drag-over');
        });
        dropzone.addEventListener('drop', function (ev) {
          ev.preventDefault();
          dropzone.classList.remove('drag-over');
          var files = ev.dataTransfer && ev.dataTransfer.files;
          if (files && files.length) {
            try { fileInput.files = files; } catch (e) { /* purane browser */ }
            submitUpload();
          }
        });
      }
    }
  }
  document.addEventListener('DOMContentLoaded', initPreviewMatch);


  /* P14: JS ke dikhne wale shabd body ke data-txt-* se (base.html t() se
     bharta hai); na mile to Hinglish fallback. */
  function txt(name, fallback) {
    var v = document.body ? document.body.getAttribute('data-txt-' + name) : null;
    return v || fallback;
  }

  /* ---------------- Problems pack 21 Dec: common submit guard (P2 UI) ----------------
     Har form submit par button disable + loading text — double-tap se
     duplicate row nahi banegi. data-confirm wale forms par modal ke
     pakka hone ke baad hi lagta hai; decide-forms apna fetch sambhalte
     hain; login ka apna handler hai. */
  function initSubmitGuard() {
    document.addEventListener('submit', function (ev) {
      var form = ev.target;
      if (!form || form.tagName !== 'FORM') return;
      if (form.hasAttribute('data-login-form')) return;
      if (form.classList.contains('decide-form')) return;
      if (form.hasAttribute('data-no-guard')) return;
      if (form.hasAttribute('data-confirm') && form.dataset.confirmed !== '1') return;
      if (form.dataset.submitting === '1') { ev.preventDefault(); return; }
      form.dataset.submitting = '1';
      var btn = ev.submitter || form.querySelector('button[type="submit"], input[type="submit"], button:not([type])');
      var loadingText = (btn && btn.getAttribute('data-loading-text')) || form.getAttribute('data-loading-text') || txt('sending', 'Bhej rahe hain…');
      form.querySelectorAll('button[type="submit"], input[type="submit"]').forEach(function (b) {
        if (!b.dataset.origText) b.dataset.origText = (b.tagName === 'INPUT' ? b.value : b.textContent);
        b.disabled = true;
        b.setAttribute('aria-busy', 'true');
      });
      if (btn) {
        if (btn.tagName === 'INPUT') btn.value = loadingText;
        else btn.textContent = loadingText;
      }
    });
    /* Back/forward cache se wapas aaye to buttons phir chalu */
    window.addEventListener('pageshow', function () {
      document.querySelectorAll('form[data-submitting="1"]').forEach(function (form) {
        delete form.dataset.submitting;
        form.querySelectorAll('button[type="submit"], input[type="submit"]').forEach(function (b) {
          b.disabled = false;
          b.removeAttribute('aria-busy');
          if (b.dataset.origText) {
            if (b.tagName === 'INPUT') b.value = b.dataset.origText;
            else b.textContent = b.dataset.origText;
          }
        });
      });
    });
  }

  /* ---------------- Problems pack 21 Dec: More X = peeche (P9) ---------------- */
  function initHistoryBack() {
    document.querySelectorAll('[data-history-back]').forEach(function (el) {
      el.addEventListener('click', function (ev) {
        if (window.history.length > 1) { ev.preventDefault(); window.history.back(); }
      });
    });
  }

  /* ---------------- Problems pack 21 Dec: notification read (P10) ----------------
     Item tap par asal page khulta hai; saath me read POST bhi jata hai
     (keepalive — page badalne par bhi request poori ho). */
  function initNotifRead() {
    document.querySelectorAll('[data-notif-read]').forEach(function (el) {
      el.addEventListener('click', function () {
        var id = el.getAttribute('data-notif-read');
        if (!id || !window.fetch) return;
        try {
          fetch('/dashboard/notifications/' + encodeURIComponent(id) + '/read', {
            method: 'POST', credentials: 'same-origin', keepalive: true,
            headers: { 'X-Requested-With': 'fetch' }
          }).catch(function () {});
        } catch (e) { /* link phir bhi khulega */ }
        el.classList.remove('is-unread');
        var dot = el.querySelector('.notif-dot');
        if (dot) dot.remove();
      });
    });
  }

  /* ---------------- Problems pack 21 Dec: custom calendar + time picker (P6) ----------------
     Native popup kabhi nahi: asli input hidden (name/value yyyy-mm-dd ya
     HH:MM waisa hi), dikhne wala readonly text input + button picker
     kholta hai. Band din data-closed-dates / data-closed-weekdays se
     nishan ke saath (0=Sunday … 6=Saturday). */
  var DT_MONTHS = ['January','February','March','April','May','June','July','August','September','October','November','December'];
  var DT_MONTHS_SHORT = ['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];
  var DT_WEEK = ['Mo','Tu','We','Th','Fr','Sa','Su'];
  var dtState = null;

  function dtPad(n) { return (n < 10 ? '0' : '') + n; }
  function dtParseDate(v) {
    var m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(v || '');
    if (!m) return null;
    var d = new Date(parseInt(m[1], 10), parseInt(m[2], 10) - 1, parseInt(m[3], 10));
    return isNaN(d.getTime()) ? null : d;
  }
  function dtFmtDate(v) {
    var d = dtParseDate(v);
    if (!d) return '';
    return d.getDate() + ' ' + DT_MONTHS_SHORT[d.getMonth()] + ' ' + d.getFullYear();
  }
  function dtFmtTime(v) {
    var m = /^(\d{1,2}):(\d{2})/.exec(v || '');
    if (!m) return '';
    var h = parseInt(m[1], 10), min = m[2];
    var ap = h >= 12 ? 'PM' : 'AM';
    var h12 = h % 12; if (h12 === 0) h12 = 12;
    return h12 + ':' + min + ' ' + ap;
  }
  function dtDateValue(d) { return d.getFullYear() + '-' + dtPad(d.getMonth() + 1) + '-' + dtPad(d.getDate()); }

  function dtClose() {
    var bd = document.querySelector('.dt-backdrop');
    if (bd) bd.remove();
    document.removeEventListener('keydown', dtKeydown, true);
    if (dtState && dtState.display) dtState.display.focus();
    dtState = null;
  }
  function dtKeydown(ev) {
    if (ev.key === 'Escape' || ev.key === 'Esc') { ev.preventDefault(); dtClose(); }
  }
  function dtSetValue(raw, display, value) {
    raw.value = value;
    display.value = raw.getAttribute('data-dt-kind') === 'time' ? dtFmtTime(value) : dtFmtDate(value);
    raw.dispatchEvent(new Event('input', { bubbles: true }));
    raw.dispatchEvent(new Event('change', { bubbles: true }));
  }

  function dtOpenCalendar(raw, display) {
    dtClose();
    var closedDates = {};
    (raw.getAttribute('data-closed-dates') || '').split(',').forEach(function (x) { x = x.trim(); if (x) closedDates[x] = true; });
    var closedWd = {};
    (raw.getAttribute('data-closed-weekdays') || '').split(',').forEach(function (x) { x = x.trim(); if (x !== '') closedWd[x] = true; });
    var minD = dtParseDate(raw.getAttribute('min'));
    var maxD = dtParseDate(raw.getAttribute('max'));
    var selected = dtParseDate(raw.value);
    var view = selected ? new Date(selected.getFullYear(), selected.getMonth(), 1) : new Date();
    view = new Date(view.getFullYear(), view.getMonth(), 1);
    var today = new Date(); today = new Date(today.getFullYear(), today.getMonth(), today.getDate());
    var picked = selected;

    var bd = document.createElement('div');
    bd.className = 'dt-backdrop';
    bd.innerHTML =
      '<div class="dt-sheet" role="dialog" aria-modal="true" aria-label="' + txt('pick-date', 'Tarikh chuno') + '">' +
        '<div class="dt-head">' +
          '<button type="button" class="dt-nav" data-dt-prev aria-label="' + txt('prev-month', 'Pichhla mahina') + '"><svg viewBox="0 0 24 24" fill="none" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m15 6-6 6 6 6"/></svg></button>' +
          '<div class="dt-title" data-dt-title></div>' +
          '<button type="button" class="dt-nav" data-dt-next aria-label="' + txt('next-month', 'Agla mahina') + '"><svg viewBox="0 0 24 24" fill="none" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m9 6 6 6-6 6"/></svg></button>' +
        '</div>' +
        '<div class="dt-week">' + DT_WEEK.map(function (w) { return '<span>' + w + '</span>'; }).join('') + '</div>' +
        '<div class="dt-grid" data-dt-grid></div>' +
        '<div class="dt-legend" data-dt-legend hidden><i></i>' + txt('closed-day', 'Band din') + '</div>' +
        '<div class="dt-foot">' +
          (raw.required ? '' : '<button type="button" class="btn-ghost" data-dt-clear>' + txt('clear', 'Khali karo') + '</button>') +
          '<button type="button" class="btn-ghost" data-dt-cancel>' + txt('close', 'Band karo') + '</button>' +
          '<button type="button" class="btn-primary" data-dt-done>' + txt('choose', 'Chuno') + '</button>' +
        '</div>' +
      '</div>';
    document.body.appendChild(bd);
    dtState = { raw: raw, display: display };
    document.addEventListener('keydown', dtKeydown, true);
    bd.addEventListener('click', function (ev) { if (ev.target === bd) dtClose(); });

    var grid = bd.querySelector('[data-dt-grid]');
    var title = bd.querySelector('[data-dt-title]');
    var legend = bd.querySelector('[data-dt-legend]');
    if (Object.keys(closedDates).length || Object.keys(closedWd).length) legend.removeAttribute('hidden');

    function render() {
      title.textContent = DT_MONTHS[view.getMonth()] + ' ' + view.getFullYear();
      var first = new Date(view.getFullYear(), view.getMonth(), 1);
      var startOffset = (first.getDay() + 6) % 7; /* Monday se shuru */
      var start = new Date(first.getFullYear(), first.getMonth(), 1 - startOffset);
      grid.innerHTML = '';
      for (var i = 0; i < 42; i++) {
        var d = new Date(start.getFullYear(), start.getMonth(), start.getDate() + i);
        var val = dtDateValue(d);
        var btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'dt-day';
        btn.textContent = String(d.getDate());
        btn.setAttribute('data-dt-day', val);
        btn.setAttribute('aria-label', dtFmtDate(val));
        if (d.getMonth() !== view.getMonth()) btn.classList.add('is-other');
        if (d.getTime() === today.getTime()) btn.classList.add('is-today');
        if (picked && d.getTime() === picked.getTime()) btn.classList.add('is-sel');
        if (closedDates[val] || closedWd[String(d.getDay())]) { btn.classList.add('is-closed'); btn.title = txt('closed-day', 'Band din'); }
        if ((minD && d < minD) || (maxD && d > maxD)) btn.disabled = true;
        grid.appendChild(btn);
      }
    }
    render();
    bd.querySelector('[data-dt-prev]').addEventListener('click', function () { view = new Date(view.getFullYear(), view.getMonth() - 1, 1); render(); });
    bd.querySelector('[data-dt-next]').addEventListener('click', function () { view = new Date(view.getFullYear(), view.getMonth() + 1, 1); render(); });
    grid.addEventListener('click', function (ev) {
      var b = ev.target.closest('[data-dt-day]');
      if (!b || b.disabled) return;
      dtSetValue(raw, display, b.getAttribute('data-dt-day'));
      dtClose();
    });
    bd.querySelector('[data-dt-done]').addEventListener('click', function () {
      if (picked) dtSetValue(raw, display, dtDateValue(picked));
      dtClose();
    });
    bd.querySelector('[data-dt-cancel]').addEventListener('click', dtClose);
    var clearBtn = bd.querySelector('[data-dt-clear]');
    if (clearBtn) clearBtn.addEventListener('click', function () { dtSetValue(raw, display, ''); dtClose(); });
    var doneBtn = bd.querySelector('[data-dt-done]');
    if (doneBtn) doneBtn.focus();
  }

  /* Q55: time picker = ghadi (analog clock) — pehle ghanta, phir minute.
     Grid wale 48 button hata diye; value wahi HH:MM rehti hai. */
  function dtOpenTime(raw, display) {
    dtClose();
    var current = (raw.value || '').slice(0, 5);
    var parts = current.split(':');
    var h24 = parts.length === 2 ? parseInt(parts[0], 10) : 10;
    var min = parts.length === 2 ? parseInt(parts[1], 10) : 0;
    if (isNaN(h24) || h24 < 0 || h24 > 23) h24 = 10;
    if (isNaN(min) || min < 0 || min > 59) min = 0;
    var mode = 'hour'; /* hour -> minute */
    var bd = document.createElement('div');
    bd.className = 'dt-backdrop';
    bd.innerHTML =
      '<div class="dt-sheet" role="dialog" aria-modal="true" aria-label="' + txt('pick-time', 'Samay chuno') + '">' +
        '<div class="dt-head"><div class="dt-title">' + txt('pick-time', 'Samay chuno') + '</div></div>' +
        '<div class="dt-clock-read" data-dt-read>' +
          '<button type="button" class="dt-seg" data-dt-mode="hour" aria-label="' + txt('pick-hour', 'Ghanta chuno') + '"></button>' +
          '<span class="dt-colon">:</span>' +
          '<button type="button" class="dt-seg" data-dt-mode="minute" aria-label="' + txt('pick-minute', 'Minute chuno') + '"></button>' +
          '<span class="dt-ampm">' +
            '<button type="button" data-dt-ampm="AM">AM</button>' +
            '<button type="button" data-dt-ampm="PM">PM</button>' +
          '</span>' +
        '</div>' +
        '<div class="dt-clock" data-dt-clock>' +
          '<div class="dt-hand" data-dt-hand></div>' +
          '<div class="dt-center"></div>' +
        '</div>' +
        '<div class="dt-foot">' +
          (raw.required ? '' : '<button type="button" class="btn-ghost" data-dt-clear>' + txt('clear', 'Khali karo') + '</button>') +
          '<button type="button" class="btn-ghost" data-dt-cancel>' + txt('close', 'Band karo') + '</button>' +
          '<button type="button" class="btn-primary" data-dt-done>' + txt('done', 'Pakka karo') + '</button>' +
        '</div>' +
      '</div>';
    document.body.appendChild(bd);
    dtState = { raw: raw, display: display };
    document.addEventListener('keydown', dtKeydown, true);
    bd.addEventListener('click', function (ev) { if (ev.target === bd) dtClose(); });
    var clock = bd.querySelector('[data-dt-clock]');
    var hand = bd.querySelector('[data-dt-hand]');
    var segH = bd.querySelector('[data-dt-mode="hour"]');
    var segM = bd.querySelector('[data-dt-mode="minute"]');

    function hour12() { var h = h24 % 12; return h === 0 ? 12 : h; }
    function render() {
      segH.textContent = String(hour12());
      segM.textContent = dtPad(min);
      segH.classList.toggle('is-active', mode === 'hour');
      segM.classList.toggle('is-active', mode === 'minute');
      bd.querySelectorAll('[data-dt-ampm]').forEach(function (b) {
        b.classList.toggle('is-sel', b.getAttribute('data-dt-ampm') === (h24 < 12 ? 'AM' : 'PM'));
      });
      var deg = mode === 'hour' ? (hour12() % 12) * 30 : min * 6;
      hand.style.transform = 'translateX(-50%) rotate(' + deg + 'deg)';
      clock.querySelectorAll('.dt-num').forEach(function (n) { n.remove(); });
      for (var i = 0; i < 12; i++) {
        var val = mode === 'hour' ? (i === 0 ? 12 : i) : i * 5;
        var ang = (i * 30 - 90) * Math.PI / 180;
        var btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'dt-num';
        btn.textContent = mode === 'hour' ? String(val) : dtPad(val);
        btn.style.left = (50 + 41 * Math.cos(ang)) + '%';
        btn.style.top = (50 + 41 * Math.sin(ang)) + '%';
        var isSel = mode === 'hour' ? val === hour12() : val === min;
        if (isSel) btn.classList.add('is-sel');
        btn.setAttribute('data-dt-num', String(val));
        clock.appendChild(btn);
      }
    }
    clock.addEventListener('click', function (ev) {
      var b = ev.target.closest('[data-dt-num]');
      if (!b) return;
      var val = parseInt(b.getAttribute('data-dt-num'), 10);
      if (mode === 'hour') {
        h24 = (val % 12) + (h24 >= 12 ? 12 : 0);
        mode = 'minute';
      } else {
        min = val;
      }
      render();
    });
    bd.querySelector('[data-dt-read]').addEventListener('click', function (ev) {
      var seg = ev.target.closest('[data-dt-mode]');
      if (seg) { mode = seg.getAttribute('data-dt-mode'); render(); return; }
      var ap = ev.target.closest('[data-dt-ampm]');
      if (ap) {
        var wantPM = ap.getAttribute('data-dt-ampm') === 'PM';
        if (wantPM && h24 < 12) h24 += 12;
        if (!wantPM && h24 >= 12) h24 -= 12;
        render();
      }
    });
    bd.querySelector('[data-dt-done]').addEventListener('click', function () {
      dtSetValue(raw, display, dtPad(h24) + ':' + dtPad(min));
      dtClose();
    });
    bd.querySelector('[data-dt-cancel]').addEventListener('click', dtClose);
    var clearBtn = bd.querySelector('[data-dt-clear]');
    if (clearBtn) clearBtn.addEventListener('click', function () { dtSetValue(raw, display, ''); dtClose(); });
    render();
    var doneBtn = bd.querySelector('[data-dt-done]');
    if (doneBtn) doneBtn.focus();
  }

  function initDateTimePickers() {
    document.querySelectorAll('input[type="date"], input[type="time"]').forEach(function (raw) {
      var kind = raw.type;
      raw.setAttribute('data-dt-kind', kind);
      raw.setAttribute('data-dt-raw', '1');
      var wasDisabled = raw.disabled;
      var wrap = document.createElement('span');
      wrap.className = 'dt-wrap';
      var display = document.createElement('input');
      display.type = 'text';
      display.readOnly = true;
      display.setAttribute('data-dt-display', '1');
      display.setAttribute('aria-haspopup', 'dialog');
      if (raw.id) { display.id = raw.id; raw.removeAttribute('id'); }
      if (raw.getAttribute('aria-label')) display.setAttribute('aria-label', raw.getAttribute('aria-label'));
      display.placeholder = kind === 'time' ? txt('pick-time', 'Samay chuno') : txt('pick-date', 'Tarikh chuno');
      display.value = kind === 'time' ? dtFmtTime(raw.value) : dtFmtDate(raw.value);
      display.disabled = wasDisabled;
      var btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'dt-btn';
      btn.disabled = wasDisabled;
      btn.setAttribute('aria-label', kind === 'time' ? txt('pick-time', 'Samay chuno') : txt('pick-date', 'Tarikh chuno'));
      btn.innerHTML = kind === 'time'
        ? '<svg viewBox="0 0 24 24" fill="none" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg>'
        : '<svg viewBox="0 0 24 24" fill="none" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="4" width="18" height="18" rx="2"/><path d="M16 2v4M8 2v4M3 10h18"/></svg>';
      raw.parentNode.insertBefore(wrap, raw);
      wrap.appendChild(display);
      wrap.appendChild(btn);
      wrap.appendChild(raw);
      raw.type = 'hidden';
      var open = function () {
        if (display.disabled) return;
        if (kind === 'time') dtOpenTime(raw, display); else dtOpenCalendar(raw, display);
      };
      display.addEventListener('click', open);
      btn.addEventListener('click', open);
    });
    /* Required date/time khali ho to submit roko aur picker kholo
       (hidden input par browser validation nahi chalti). */
    document.addEventListener('submit', function (ev) {
      var form = ev.target;
      if (!form || form.tagName !== 'FORM') return;
      var missing = null;
      form.querySelectorAll('[data-dt-raw]').forEach(function (raw) {
        if (!missing && raw.required && !raw.disabled && !raw.value) missing = raw;
      });
      if (missing) {
        ev.preventDefault();
        ev.stopPropagation();
        var disp = missing.closest('.dt-wrap') ? missing.closest('.dt-wrap').querySelector('[data-dt-display]') : null;
        if (disp) {
          if (missing.getAttribute('data-dt-kind') === 'time') dtOpenTime(missing, disp);
          else dtOpenCalendar(missing, disp);
        }
      }
    }, true);
  }


  /* ---------------- Bookings redesign (Q1-Q3): sheet + menu + strip ----
     Row tap -> bottom sheet; ⋯ -> chhota menu (Cancel/No-show par
     maujuda data-confirm modal hi pakka-step hai); strip ka calendar
     button P6 picker kholta hai, din chunte hi page us din par jata hai. */
  function initBookings() {
    var strip = document.querySelector('[data-bk-strip]');
    if (!strip && !document.querySelector('[data-bk-row]')) return;

    /* Strip: chuna hua din dikhai de (beech me lao) */
    var activeChip = strip ? strip.querySelector('[data-bk-chip-active]') : null;
    if (activeChip && activeChip.scrollIntoView) {
      var reduceMotion = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
      activeChip.scrollIntoView({ inline: 'center', block: 'nearest', behavior: reduceMotion ? 'auto' : 'smooth' });
    }

    /* Calendar form: picker se din chuna -> wahi GET form submit */
    var calForm = document.querySelector('[data-bk-cal-form]');
    if (calForm) {
      var calInput = calForm.querySelector('input[name="date_q"]');
      if (calInput) calInput.addEventListener('change', function () {
        if (calInput.value) calForm.submit();
      });
    }

    /* Sheet backdrop ko body me le jao — .container ka animation
       transform fixed bachchon ko container ke andar band kar deta
       hai (sheet bottom nav ke peeche kat jati thi). */
    document.querySelectorAll('.bk-sheet-backdrop').forEach(function (bd) {
      document.body.appendChild(bd);
    });

    var openBackdrop = null;
    var lastOpener = null;

    function closeSheet() {
      if (!openBackdrop) return;
      openBackdrop.hidden = true;
      openBackdrop = null;
      document.body.style.overflow = '';
      if (lastOpener && lastOpener.focus) lastOpener.focus();
      lastOpener = null;
    }

    function openSheet(id, opener, focusReschedule) {
      var bd = document.getElementById(id);
      if (!bd) return;
      closeMenus();
      if (openBackdrop && openBackdrop !== bd) openBackdrop.hidden = true;
      openBackdrop = bd;
      lastOpener = opener || null;
      bd.hidden = false;
      document.body.style.overflow = 'hidden';
      playSound('pop');
      var sheet = bd.querySelector('.bk-sheet');
      if (focusReschedule) {
        var disp = bd.querySelector('.bk-resched [data-dt-display]');
        if (disp) { disp.focus(); disp.scrollIntoView({ block: 'center' }); return; }
      }
      var closeBtn = bd.querySelector('[data-close-sheet]');
      if (closeBtn) closeBtn.focus();
      else if (sheet) { sheet.setAttribute('tabindex', '-1'); sheet.focus(); }
    }

    document.querySelectorAll('[data-open-sheet]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        openSheet(btn.getAttribute('data-open-sheet'), btn, btn.hasAttribute('data-menu-reschedule'));
      });
    });

    document.querySelectorAll('.bk-sheet-backdrop').forEach(function (bd) {
      bd.addEventListener('click', function (ev) {
        if (ev.target === bd) closeSheet();
      });
      var closeBtn = bd.querySelector('[data-close-sheet]');
      if (closeBtn) closeBtn.addEventListener('click', closeSheet);
    });

    /* ⋯ menu: ek samay par ek hi khula; bahar tap / Esc par band */
    function closeMenus() {
      document.querySelectorAll('[data-bk-menu]').forEach(function (m) { m.hidden = true; });
      document.querySelectorAll('[data-bk-menu-btn]').forEach(function (b) { b.setAttribute('aria-expanded', 'false'); });
    }

    document.querySelectorAll('[data-bk-menu-btn]').forEach(function (btn) {
      btn.addEventListener('click', function (ev) {
        ev.stopPropagation();
        var row = btn.closest('[data-bk-row]');
        var menu = row ? row.querySelector('[data-bk-menu]') : null;
        if (!menu) return;
        var willOpen = menu.hidden;
        closeMenus();
        if (willOpen) {
          menu.hidden = false;
          btn.setAttribute('aria-expanded', 'true');
          var first = menu.querySelector('.bk-menu-item');
          if (first) first.focus();
        }
      });
    });

    document.addEventListener('click', function (ev) {
      if (!ev.target.closest('[data-bk-menu]') && !ev.target.closest('[data-bk-menu-btn]')) closeMenus();
    });

    document.addEventListener('keydown', function (ev) {
      if (ev.key !== 'Escape') return;
      /* dt picker ya confirm modal khula ho to unka Esc pehle kaam kare */
      if (document.querySelector('.dt-backdrop')) return;
      var confirmBd = document.getElementById('confirm-modal');
      if (confirmBd && confirmBd.classList.contains('show')) return;
      closeMenus();
      closeSheet();
    });
  }


  /* P15: tap ripple + press class (pointerdown par shuru — click par page badal jata hai) */
  var PRESS_SEL = 'button, .btn-primary, .btn-ghost, .btn-text, .chip-btn, .mini-btn, nav.bottom-nav a, .sidebar a.side-link, .more-opt, .data-row, .notif-item, .row-item, .gear-btn, .bell, .type-card, a.stat, .bk-chip, .bk-main, .bk-done, .bk-dots, .bk-menu-item, .bk-sheet-close';
  document.addEventListener('pointerdown', function (ev) {
    var el = ev.target.closest(PRESS_SEL);
    if (!el || el.disabled) return;
    el.classList.add('tap-press');
    var r = el.getBoundingClientRect();
    var d = Math.max(r.width, r.height) * 2;
    var sp = document.createElement('span');
    sp.className = 'ripple';
    sp.style.width = sp.style.height = d + 'px';
    sp.style.left = (ev.clientX - r.left) + 'px';
    sp.style.top = (ev.clientY - r.top) + 'px';
    el.appendChild(sp);
    sp.addEventListener('animationend', function () { sp.remove(); });
  }, { passive: true });
  ['pointerup', 'pointercancel', 'pointerleave'].forEach(function (t) {
    document.addEventListener(t, function (ev) {
      var el = ev.target.closest && ev.target.closest(PRESS_SEL);
      if (el) el.classList.remove('tap-press');
    }, { passive: true });
  });

  window.WADashboard = {
    playSound: playSound,
    showToast: showToast,
    notify: notify,
    settings: settings,
    updatePendingBadges: updatePendingBadges
  };
})();

  /* P22: Evals run chal raha ho to status poll — khatm hote hi page taza */
  (function () {
    if (!document.querySelector('[data-eval-poll]')) return;
    var timer = setInterval(function () {
      fetch('/dashboard/api/evals-status', { headers: { 'Accept': 'application/json' } })
        .then(function (r) { return r.json(); })
        .then(function (d) {
          if (d && d.ok && !d.running) { clearInterval(timer); window.location.reload(); }
        })
        .catch(function () { /* agla poll phir try karega */ });
    }, 5000);
  })();

  /* Q17: Report custom-range toggle — band form kholo/band karo */
  (function () {
    var btn = document.querySelector('[data-range-toggle]');
    var form = document.getElementById('range-form');
    if (!btn || !form) return;
    btn.addEventListener('click', function () {
      var open = form.hidden;
      form.hidden = !open;
      btn.setAttribute('aria-expanded', open ? 'true' : 'false');
    });
  })();

  /* Q26: browser bar aane-jaane par bottom nav screen ke andar rakho */
  (function () {
    if (!window.visualViewport) return;
    var vv = window.visualViewport;
    function fixGap() {
      var gap = window.innerHeight - vv.height - vv.offsetTop;
      document.documentElement.style.setProperty('--vv-gap', Math.max(0, Math.round(gap)) + 'px');
    }
    vv.addEventListener('resize', fixGap);
    vv.addEventListener('scroll', fixGap);
    fixGap();
  })();
