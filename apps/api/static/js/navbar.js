// ClipGlass Liquid Navigation & Sensory Engine
(function() {
  const VALID_THEMES = ['dark', 'light', 'system'];
  const VALID_ACCENTS = ['orange', 'amber', 'blue', 'purple', 'violet', 'cyan', 'sky', 'pink', 'crimson', 'green', 'emerald'];

  function resolveTheme(pref) {
    if (pref === 'system') {
      return (window.matchMedia && window.matchMedia('(prefers-color-scheme: light)').matches) ? 'light' : 'dark';
    }
    return pref === 'light' ? 'light' : 'dark';
  }

  function applyClipGlassTheme(pref, persist = true) {
    const cleanPref = VALID_THEMES.includes(pref) ? pref : 'dark';
    const resolved = resolveTheme(cleanPref);
    document.documentElement.classList.remove('dark', 'light');
    document.documentElement.classList.add(resolved);
    document.documentElement.setAttribute('data-theme', resolved);
    document.documentElement.setAttribute('data-theme-pref', cleanPref);

    if (persist) {
      try {
        localStorage.setItem('clipglass-theme', cleanPref);
        localStorage.setItem('cg_theme', cleanPref);
        localStorage.setItem('clipglass_theme', cleanPref);
      } catch {}
    }

    document.querySelectorAll('[data-theme-icon]').forEach(el => {
      el.textContent = resolved === 'light' ? '☀️' : '🌙';
    });

    try {
      window.dispatchEvent(new CustomEvent('clipglass:themechange', { detail: { pref: cleanPref, theme: resolved } }));
    } catch {}
    return resolved;
  }

  function applyClipGlassAccent(accent, persist = true) {
    const cleanAccent = VALID_ACCENTS.includes(accent) ? accent : 'orange';
    document.documentElement.setAttribute('data-accent', cleanAccent);
    if (persist) {
      try {
        localStorage.setItem('clipglass_accent', cleanAccent);
      } catch {}
    }
    try {
      window.dispatchEvent(new CustomEvent('clipglass:accentchange', { detail: { accent: cleanAccent } }));
    } catch {}
    return cleanAccent;
  }

  function toggleClipGlassTheme() {
    const cur = document.documentElement.getAttribute('data-theme') === 'light' ? 'dark' : 'light';
    applyClipGlassTheme(cur, true);
    if (window.showToast) window.showToast(`Theme switched to ${cur.toUpperCase()} mode`, 'info');
    return cur;
  }

  function initThemeAndAccent() {
    let savedPref = 'dark';
    let savedAccent = 'orange';
    try {
      savedPref = localStorage.getItem('clipglass_theme') || localStorage.getItem('clipglass-theme') || localStorage.getItem('cg_theme') || 'dark';
      savedAccent = localStorage.getItem('clipglass_accent') || 'orange';
    } catch {}
    applyClipGlassTheme(savedPref, false);
    applyClipGlassAccent(savedAccent, false);
  }

  window.resolveClipGlassTheme = resolveTheme;
  window.applyClipGlassTheme = applyClipGlassTheme;
  window.applyClipGlassAccent = applyClipGlassAccent;
  window.toggleClipGlassTheme = toggleClipGlassTheme;

  initThemeAndAccent();

  try {
    if (window.matchMedia) {
      window.matchMedia('(prefers-color-scheme: light)').addEventListener('change', () => {
        const pref = document.documentElement.getAttribute('data-theme-pref') || 'dark';
        if (pref === 'system') applyClipGlassTheme('system', false);
      });
    }
  } catch {}

  // Web Audio Sensory Chimes
  let audioCtx = null;
  function getAudioCtx() {
    if (!audioCtx && (window.AudioContext || window.webkitAudioContext)) {
      audioCtx = new (window.AudioContext || window.webkitAudioContext)();
    }
    return audioCtx;
  }

  function playGlassTick() {
    if (localStorage.getItem('clipglass-sound') === 'false') return;
    try {
      const ctx = getAudioCtx();
      if (!ctx) return;
      if (ctx.state === 'suspended') ctx.resume();
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = 'sine';
      osc.frequency.setValueAtTime(2400, ctx.currentTime);
      osc.frequency.exponentialRampToValueAtTime(800, ctx.currentTime + 0.04);
      gain.gain.setValueAtTime(0.08, ctx.currentTime);
      gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + 0.04);
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start();
      osc.stop(ctx.currentTime + 0.04);
    } catch {}
  }

  function playGlassPop() {
    if (localStorage.getItem('clipglass-sound') === 'false') return;
    try {
      const ctx = getAudioCtx();
      if (!ctx) return;
      if (ctx.state === 'suspended') ctx.resume();
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = 'triangle';
      osc.frequency.setValueAtTime(450, ctx.currentTime);
      osc.frequency.exponentialRampToValueAtTime(1100, ctx.currentTime + 0.08);
      gain.gain.setValueAtTime(0.12, ctx.currentTime);
      gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + 0.08);
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start();
      osc.stop(ctx.currentTime + 0.08);
    } catch {}
  }

  window.playGlassTick = playGlassTick;
  window.playGlassPop = playGlassPop;

  document.addEventListener('DOMContentLoaded', () => {
    // Sound Toggle
    const soundBtns = document.querySelectorAll('[data-toggle-sound]');
    soundBtns.forEach(btn => {
      btn.addEventListener('click', () => {
        const current = localStorage.getItem('clipglass-sound') !== 'false';
        localStorage.setItem('clipglass-sound', (!current).toString());
        playGlassTick();
        updateSoundIcons();
      });
    });

    function updateSoundIcons() {
      const soundEnabled = localStorage.getItem('clipglass-sound') !== 'false';
      document.querySelectorAll('[data-sound-icon]').forEach(el => {
        el.style.opacity = soundEnabled ? '1' : '0.4';
      });
    }
    updateSoundIcons();

    // Global Geometric Intro Shutter (Removed)
    window.dismissGlobalIntro = function() {};

    // Session History Count & Active Jobs Badges
    function updateRecentBadge() {
      try {
        const history = window.getRecentHistory ? window.getRecentHistory() : JSON.parse(localStorage.getItem('clipglass-history') || sessionStorage.getItem('clipglass-history') || localStorage.getItem('clipglass-session-history') || '[]');
        const badges = document.querySelectorAll('[data-history-count]');
        badges.forEach(b => {
          if (history && history.length > 0) {
            b.textContent = history.length;
            b.classList.add('has-count');
            b.style.display = 'flex';
          } else {
            b.textContent = '0';
            b.classList.remove('has-count');
            b.style.display = 'none';
          }
        });
      } catch {}
    }

    function updateJobsBadge() {
      try {
        const activeJobs = JSON.parse(localStorage.getItem('clipglass-active-jobs') || '[]');
        const badges = document.querySelectorAll('#activeJobsBadge');
        badges.forEach(b => {
          if (activeJobs && activeJobs.length > 0) {
            b.textContent = activeJobs.length;
            b.classList.add('has-count');
            b.style.display = 'flex';
          } else {
            b.textContent = '0';
            b.classList.remove('has-count');
            b.style.display = 'none';
          }
        });
      } catch {}
    }

    window.updateRecentBadge = updateRecentBadge;
    window.updateJobsBadge = updateJobsBadge;
    updateRecentBadge();
    updateJobsBadge();

    // Dropdown Logic
    const dropdownWrappers = document.querySelectorAll('.nav-dropdown');
    dropdownWrappers.forEach(wrap => {
      const trigger = wrap.querySelector('.dropdown-trigger');
      const menu = wrap.querySelector('.dropdown-menu');
      if (!trigger || !menu) return;

      let timeout = null;
      function open() {
        if (timeout) clearTimeout(timeout);
        // Close others
        dropdownWrappers.forEach(other => {
          if (other !== wrap) {
            const m = other.querySelector('.dropdown-menu');
            if (m) m.classList.add('hidden');
          }
        });
        menu.classList.remove('hidden');
      }
      function close() {
        timeout = setTimeout(() => {
          menu.classList.add('hidden');
        }, 140);
      }

      wrap.addEventListener('mouseenter', open);
      wrap.addEventListener('mouseleave', close);
      trigger.addEventListener('click', (e) => {
        if (trigger.tagName.toLowerCase() === 'button') {
          e.preventDefault();
          playGlassTick();
          menu.classList.toggle('hidden');
        }
      });
    });

    // Outside click closes dropdowns
    document.addEventListener('click', (e) => {
      if (!e.target.closest('.nav-dropdown')) {
        document.querySelectorAll('.dropdown-menu').forEach(m => m.classList.add('hidden'));
      }
    });

    // Universal Sidebar Dock Indicator
    function updateDockIndicator() {
      const activeItem = document.querySelector('.dock-item.active');
      const indicator = document.getElementById('dockIndicator');
      if (activeItem && indicator && window.innerWidth >= 1024) {
        const dock = document.getElementById('sideDock');
        if (dock) {
          const dockRect = dock.getBoundingClientRect();
          const itemRect = activeItem.getBoundingClientRect();
          indicator.style.top = (itemRect.top - dockRect.top + (itemRect.height - 34) / 2) + 'px';
          indicator.style.opacity = '1';
        }
      } else if (indicator) {
        indicator.style.opacity = '0';
      }
    }
    window.updateDockIndicator = updateDockIndicator;
    updateDockIndicator();
    setTimeout(updateDockIndicator, 150);
    window.addEventListener('resize', updateDockIndicator);

    // Dock active item glide on click
    document.querySelectorAll('.dock-item').forEach(item => {
      item.addEventListener('click', () => {
        document.querySelectorAll('.dock-item').forEach(x => x.classList.remove('active'));
        item.classList.add('active');
        updateDockIndicator();
      });
    });

    // Mobile Hamburger Menu
    const mobileBtn = document.getElementById('mobileMenuBtn');
    const mobileDrawer = document.getElementById('mobileMenuDrawer');
    if (mobileBtn && mobileDrawer) {
      mobileBtn.addEventListener('click', () => {
        playGlassTick();
        mobileDrawer.classList.toggle('hidden');
      });
    }

    // Hover / touch prefetch for internal navigation links to make page transitions near-instant
    const prefetched = new Set();
    function prefetchRoute(urlPath) {
      if (!urlPath || prefetched.has(urlPath) || urlPath === location.pathname) return;
      prefetched.add(urlPath);
      try {
        const link = document.createElement('link');
        link.rel = 'prefetch';
        link.as = 'document';
        link.href = urlPath;
        document.head.appendChild(link);
      } catch {}
    }
    document.querySelectorAll('#sideDock a[href^="/"], footer a[href^="/"]').forEach(a => {
      const path = a.getAttribute('href');
      if (!path) return;
      a.addEventListener('pointerenter', () => prefetchRoute(path), { once: true, passive: true });
      a.addEventListener('touchstart', () => prefetchRoute(path), { once: true, passive: true });
    });
  });
})();
