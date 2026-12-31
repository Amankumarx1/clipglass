// ClipGlass Liquid Navigation & Sensory Engine
(function() {
  const VALID_THEMES = ['dark', 'light', 'system'];
  const PRESET_ACCENTS = {
    orange:  { canonical: 'orange', hex: '#FF5A1F', hex2: '#F51F36', label: 'Solar Orange' },
    amber:   { canonical: 'orange', hex: '#FF5A1F', hex2: '#F51F36', label: 'Solar Orange' },
    blue:    { canonical: 'blue',   hex: '#2165F7', hex2: '#8655FF', label: 'Royal Blue' },
    purple:  { canonical: 'purple', hex: '#8655FF', hex2: '#C23BE0', label: 'Cyber Purple' },
    violet:  { canonical: 'purple', hex: '#8655FF', hex2: '#C23BE0', label: 'Cyber Purple' },
    cyan:    { canonical: 'cyan',   hex: '#06B6D4', hex2: '#2165F7', label: 'Neon Cyan' },
    sky:     { canonical: 'cyan',   hex: '#06B6D4', hex2: '#2165F7', label: 'Neon Cyan' },
    pink:    { canonical: 'pink',   hex: '#FF2E74', hex2: '#C23BE0', label: 'Electric Pink' },
    crimson: { canonical: 'pink',   hex: '#FF2E74', hex2: '#C23BE0', label: 'Electric Pink' },
    green:   { canonical: 'green',  hex: '#10B981', hex2: '#06B6D4', label: 'Emerald Green' },
    emerald: { canonical: 'green',  hex: '#10B981', hex2: '#06B6D4', label: 'Emerald Green' },
  };

  function normalizeHex(raw) {
    if (!raw || typeof raw !== 'string') return null;
    let clean = raw.trim().replace(/^#/, '');
    if (/^[0-9a-fA-F]{3}$/.test(clean)) {
      clean = clean.split('').map(ch => ch + ch).join('');
    }
    if (!/^[0-9a-fA-F]{6}$/.test(clean)) return null;
    return `#${clean.toUpperCase()}`;
  }

  function hexToRgb(hex) {
    const norm = normalizeHex(hex) || '#FF5A1F';
    const num = parseInt(norm.slice(1), 16);
    return { r: (num >> 16) & 255, g: (num >> 8) & 255, b: num & 255 };
  }

  function rgbToHsv(r, g, b) {
    const rn = r / 255, gn = g / 255, bn = b / 255;
    const max = Math.max(rn, gn, bn), min = Math.min(rn, gn, bn);
    const d = max - min;
    let h = 0;
    if (d !== 0) {
      if (max === rn) h = ((gn - bn) / d) % 6;
      else if (max === gn) h = (bn - rn) / d + 2;
      else h = (rn - gn) / d + 4;
      h = Math.round(h * 60);
      if (h < 0) h += 360;
    }
    const s = max === 0 ? 0 : d / max;
    const v = max;
    return { h, s: s * 100, v: v * 100 };
  }

  function hsvToHex(h, s, v) {
    const hh = ((Number(h) % 360) + 360) % 360;
    const ss = Math.max(0, Math.min(100, Number(s))) / 100;
    const vv = Math.max(0, Math.min(100, Number(v))) / 100;
    const c = vv * ss;
    const x = c * (1 - Math.abs(((hh / 60) % 2) - 1));
    const m = vv - c;
    let r = 0, g = 0, b = 0;
    if (hh < 60) { r = c; g = x; }
    else if (hh < 120) { r = x; g = c; }
    else if (hh < 180) { g = c; b = x; }
    else if (hh < 240) { g = x; b = c; }
    else if (hh < 300) { r = x; b = c; }
    else { r = c; b = x; }
    const toHex = n => Math.round((n + m) * 255).toString(16).padStart(2, '0').toUpperCase();
    return `#${toHex(r)}${toHex(g)}${toHex(b)}`;
  }

  function deriveSecondaryHex(hex) {
    const { r, g, b } = hexToRgb(hex);
    const { h, s, v } = rgbToHsv(r, g, b);
    return hsvToHex((h + 24) % 360, Math.min(100, Math.max(35, s)), Math.max(60, Math.min(98, v)));
  }

  window.ClipGlassColorTools = { PRESET_ACCENTS, normalizeHex, hexToRgb, rgbToHsv, hsvToHex, deriveSecondaryHex };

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

  const ACCENT_VAR_PROPS = ['--accent', '--accent-2', '--accent-rgb', '--accent2-rgb', '--brand', '--studio', '--orange', '--grad-primary'];

  function applyClipGlassAccent(accent, persist = true) {
    const root = document.documentElement;
    let attrVal = 'orange';
    let hex = PRESET_ACCENTS.orange.hex;
    let hex2 = PRESET_ACCENTS.orange.hex2;

    const maybeHex = normalizeHex(accent);
    if (maybeHex) {
      attrVal = 'custom';
      hex = maybeHex;
      hex2 = deriveSecondaryHex(hex);
    } else if (accent === 'custom') {
      let storedHex = null;
      try { storedHex = normalizeHex(localStorage.getItem('clipglass_accent_hex')); } catch {}
      attrVal = 'custom';
      hex = storedHex || PRESET_ACCENTS.orange.hex;
      hex2 = deriveSecondaryHex(hex);
    } else {
      const preset = PRESET_ACCENTS[accent] || PRESET_ACCENTS.orange;
      attrVal = preset.canonical;
      hex = preset.hex;
      hex2 = preset.hex2;
    }

    root.setAttribute('data-accent', attrVal);
    const rgb1 = hexToRgb(hex);
    const rgb2 = hexToRgb(hex2);
    const rgb1Str = `${rgb1.r}, ${rgb1.g}, ${rgb1.b}`;
    const rgb2Str = `${rgb2.r}, ${rgb2.g}, ${rgb2.b}`;

    if (attrVal === 'custom') {
      root.style.setProperty('--accent', hex);
      root.style.setProperty('--accent-2', hex2);
      root.style.setProperty('--accent-rgb', rgb1Str);
      root.style.setProperty('--accent2-rgb', rgb2Str);
      root.style.setProperty('--brand', hex);
      root.style.setProperty('--studio', hex);
      root.style.setProperty('--orange', hex);
      root.style.setProperty('--grad-primary', `linear-gradient(135deg, ${hex} 0%, ${hex2} 100%)`);
    } else {
      ACCENT_VAR_PROPS.forEach(prop => root.style.removeProperty(prop));
    }

    if (persist) {
      try {
        localStorage.setItem('clipglass_accent', attrVal);
        localStorage.setItem('clipglass_accent_hex', hex);
        localStorage.setItem('clipglass_accent_hex2', hex2);
        localStorage.setItem('clipglass_accent_rgb', rgb1Str);
        localStorage.setItem('clipglass_accent_rgb2', rgb2Str);
      } catch {}
    }

    try {
      window.dispatchEvent(new CustomEvent('clipglass:accentchange', { detail: { accent: attrVal, hex, hex2 } }));
    } catch {}
    return attrVal === 'custom' ? hex : attrVal;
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
        const badges = document.querySelectorAll('#activeJobsBadge, [data-jobs-count]');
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

    // Mobile & Tablet Hamburger Menu Drawer
    const mobileBtn = document.getElementById('mobileMenuBtn');
    const mobileDrawer = document.getElementById('mobileMenuDrawer');
    const mobileCloseBtn = document.getElementById('mobileMenuCloseBtn');
    const mobileBackdrop = document.getElementById('mobileMenuBackdrop');

    function setMobileMenuOpen(open) {
      if (!mobileDrawer || !mobileBtn) return;
      mobileDrawer.classList.toggle('hidden', !open);
      mobileBtn.classList.toggle('is-open', open);
      mobileBtn.setAttribute('aria-expanded', open ? 'true' : 'false');
      document.body.classList.toggle('mobile-menu-open', open);
    }
    window.setMobileMenuOpen = setMobileMenuOpen;

    if (mobileBtn && mobileDrawer) {
      mobileBtn.addEventListener('click', () => {
        playGlassTick();
        const isClosed = mobileDrawer.classList.contains('hidden');
        setMobileMenuOpen(isClosed);
      });
      if (mobileCloseBtn) {
        mobileCloseBtn.addEventListener('click', () => {
          playGlassTick();
          setMobileMenuOpen(false);
        });
      }
      if (mobileBackdrop) {
        mobileBackdrop.addEventListener('click', () => setMobileMenuOpen(false));
      }
      mobileDrawer.querySelectorAll('.mobile-nav-link, .mobile-drawer-foot a').forEach(link => {
        link.addEventListener('click', () => setMobileMenuOpen(false));
      });
      document.addEventListener('keydown', (e) => {
        if (e.key === 'Escape' && !mobileDrawer.classList.contains('hidden')) {
          setMobileMenuOpen(false);
        }
      });
      window.addEventListener('resize', () => {
        if (window.innerWidth >= 1024 && !mobileDrawer.classList.contains('hidden')) {
          setMobileMenuOpen(false);
        }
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
    document.querySelectorAll('#sideDock a[href^="/"], #mobileMenuDrawer a[href^="/"], footer a[href^="/"]').forEach(a => {
      const path = a.getAttribute('href');
      if (!path) return;
      a.addEventListener('pointerenter', () => prefetchRoute(path), { once: true, passive: true });
      a.addEventListener('touchstart', () => prefetchRoute(path), { once: true, passive: true });
    });
  });
})();
