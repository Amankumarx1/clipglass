// ClipGlass Core Web Application Logic
(function() {
  // Session & Local storage helper - persistent real user history
  function getRecentHistory() {
    try {
      const sess = JSON.parse(sessionStorage.getItem('clipglass-history') || '[]');
      const loc = JSON.parse(localStorage.getItem('clipglass-history') || '[]');
      const combined = [...sess];
      const seen = new Set(sess.map(i => (i.title || '') + (i.date || '')));
      for (const item of loc) {
        const key = (item.title || '') + (item.date || '');
        if (!seen.has(key)) {
          combined.push(item);
          seen.add(key);
        }
      }
      return combined;
    } catch {
      return [];
    }
  }
  window.getRecentHistory = getRecentHistory;

  function saveToSessionHistory(item) {
    try {
      const history = getRecentHistory();
      const expiresAt = Date.now() + 24 * 60 * 60 * 1000; // 24 hours
      history.unshift({ ...item, expiresAt });
      sessionStorage.setItem('clipglass-history', JSON.stringify(history));
      localStorage.setItem('clipglass-history', JSON.stringify(history));
      if (window.updateRecentBadge) window.updateRecentBadge();
    } catch {}
  }
  window.saveToSessionHistory = saveToSessionHistory;

  // Global Media URL validation (YouTube + Instagram Reels/Posts/TV)
  function isValidMediaUrl(url) {
    if (!url) return false;
    const val = String(url).trim();
    const withScheme = /^https?:\/\//i.test(val) ? val : ('https://' + val);
    try {
      const u = new URL(withScheme);
      const host = u.hostname.toLowerCase();
      if (u.username || u.password) return false;
      if (u.port && u.port !== '80' && u.port !== '443') return false;
      if (['youtube.com', 'www.youtube.com', 'm.youtube.com', 'music.youtube.com', 'youtu.be'].includes(host)) {
        let vid = '';
        if (host === 'youtu.be') vid = u.pathname.replace(/^\/+/, '').split('/')[0] || '';
        else if (u.pathname.startsWith('/watch')) vid = u.searchParams.get('v') || '';
        else if (u.pathname.startsWith('/shorts/')) vid = (u.pathname.split('/shorts/')[1] || '').split('/')[0] || '';
        else if (u.pathname.startsWith('/live/')) vid = (u.pathname.split('/live/')[1] || '').split('/')[0] || '';
        else if (u.pathname.startsWith('/embed/')) vid = (u.pathname.split('/embed/')[1] || '').split('/')[0] || '';
        return /^[a-zA-Z0-9_-]{11}$/.test(vid);
      }
      if (['instagram.com', 'www.instagram.com', 'm.instagram.com', 'instagr.am', 'www.instagr.am'].includes(host)) {
        if (u.pathname.includes('..') || u.pathname.includes('\\')) return false;
        const m = u.pathname.match(/^\/(?:([A-Za-z0-9._]{1,30})\/)?(reel|reels|p|tv)\/([A-Za-z0-9_-]{5,64})(?:\/embed\/?|\/?)$/);
        if (!m) return false;
        const reserved = ['share', 'accounts', 'explore', 'stories', 'direct', 'api', 'developer', 'legal', 'about', 'privacy', 'terms', 'reels', 'audio'];
        if (m[1] && reserved.includes(m[1].toLowerCase())) return false;
        if (reserved.includes(m[3].toLowerCase())) return false;
        return true;
      }
      return false;
    } catch {
      return false;
    }
  }
  window.isValidMediaUrl = isValidMediaUrl;
  window.isValidYouTubeUrl = isValidMediaUrl;

  // Safe HTML escaping helper to prevent XSS when rendering untrusted video/job metadata
  function escapeHtml(val) {
    return String(val ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }
  window.escapeHtml = escapeHtml;

  // Format seconds to mm:ss
  function formatDuration(sec) {
    if (!sec || isNaN(sec)) return '00:00';
    const m = Math.floor(sec / 60);
    const s = Math.floor(sec % 60);
    return `${m.toString().padStart(2, '0')}:${s.toString().padStart(2, '0')}`;
  }
  window.formatDuration = formatDuration;

  // Pop-Up Style Notification System (Auto-dismisses cleanly across every route, including /)
  function dismissToast() {
    if (window.__cgToastTimer) {
      clearTimeout(window.__cgToastTimer);
      window.__cgToastTimer = null;
    }
    const existing = document.getElementById('globalPopupNotification');
    if (existing) existing.remove();
  }
  window.dismissToast = dismissToast;

  function showToast(message, type = 'info', durationMs = null) {
    dismissToast();

    if (window.playGlassTick) window.playGlassTick();

    const normalizedType = ['fetching', 'loading'].includes(type)
      ? 'fetching'
      : ['success', 'error', 'warning', 'info'].includes(type)
        ? type
        : 'info';

    const iconMap = { fetching: '⚡', success: '✓', error: '✕', warning: '!', info: 'ℹ' };
    const titleMap = {
      fetching: 'FETCHING MEDIA',
      success: 'SUCCESS',
      error: 'ERROR',
      warning: 'NOTICE',
      info: 'NOTIFICATION',
    };

    const toast = document.createElement('div');
    toast.id = 'globalPopupNotification';
    toast.setAttribute('role', normalizedType === 'error' ? 'alert' : 'status');
    toast.className = `cg-popup-toast type-${normalizedType}`;

    toast.innerHTML = `
      <div class="cg-toast-main">
        <span class="cg-toast-badge">${iconMap[normalizedType]}</span>
        <div class="cg-toast-copy">
          <span class="cg-toast-kicker">${titleMap[normalizedType]}</span>
          <span class="cg-toast-msg">${escapeHtml(message)}</span>
        </div>
      </div>
      <button type="button" class="cg-toast-close" aria-label="Dismiss notification" title="Dismiss">✕</button>
      <span class="cg-toast-progress" aria-hidden="true"></span>
    `;

    document.body.appendChild(toast);

    const totalMs = Number.isFinite(durationMs) && durationMs > 0
      ? durationMs
      : (normalizedType === 'fetching' ? 4200 : 3400);

    const bar = toast.querySelector('.cg-toast-progress');
    const closeBtn = toast.querySelector('.cg-toast-close');

    function dismissNow() {
      if (window.__cgToastTimer) {
        clearTimeout(window.__cgToastTimer);
        window.__cgToastTimer = null;
      }
      toast.classList.remove('is-visible');
      toast.classList.add('is-leaving');
      setTimeout(() => toast.remove(), 290);
    }

    function scheduleDismiss(delay) {
      if (window.__cgToastTimer) clearTimeout(window.__cgToastTimer);
      if (bar) {
        bar.style.transition = `transform ${delay}ms linear`;
        requestAnimationFrame(() => {
          bar.style.transform = 'scaleX(0)';
        });
      }
      window.__cgToastTimer = setTimeout(dismissNow, delay);
    }

    if (closeBtn) closeBtn.addEventListener('click', dismissNow);

    toast.addEventListener('mouseenter', () => {
      if (window.__cgToastTimer) {
        clearTimeout(window.__cgToastTimer);
        window.__cgToastTimer = null;
      }
      if (bar) {
        bar.style.transition = 'none';
      }
    });

    toast.addEventListener('mouseleave', () => {
      scheduleDismiss(Math.min(1600, totalMs));
    });

    requestAnimationFrame(() => {
      toast.classList.add('is-visible');
      scheduleDismiss(totalMs);
    });
  }
  window.showToast = showToast;

  function notifyLinkFetching(customMsg) {
    showToast(customMsg || 'Fetching media stream from link...', 'fetching');
  }
  window.notifyLinkFetching = notifyLinkFetching;

  function hideFloatingBanner(bannerId, timerKey) {
    const tKey = timerKey || `__cgBannerTimer_${bannerId}`;
    if (window[tKey]) {
      clearTimeout(window[tKey]);
      window[tKey] = null;
    }
    const banner = document.getElementById(bannerId);
    if (!banner) return;
    if (banner.__cgHideTimer) {
      clearTimeout(banner.__cgHideTimer);
      banner.__cgHideTimer = null;
    }
    banner.classList.remove('is-visible');
    banner.classList.add('is-leaving');
    banner.__cgHideTimer = setTimeout(() => {
      banner.classList.add('hidden');
      banner.classList.remove('is-leaving');
      banner.__cgHideTimer = null;
    }, 260);
  }
  window.hideFloatingBanner = hideFloatingBanner;

  function showFloatingBanner(bannerId, options = {}) {
    const banner = document.getElementById(bannerId);
    if (!banner) return;
    dismissToast();

    const durationMs = Number.isFinite(options.durationMs) && options.durationMs > 0
      ? options.durationMs
      : 4500;
    const timerKey = options.timerKey || `__cgBannerTimer_${bannerId}`;
    banner.dataset.cgTimerKey = timerKey;
    banner.dataset.cgDurationMs = String(durationMs);

    if (banner.__cgHideTimer) {
      clearTimeout(banner.__cgHideTimer);
      banner.__cgHideTimer = null;
    }
    if (window[timerKey]) {
      clearTimeout(window[timerKey]);
      window[timerKey] = null;
    }

    const startProgressAndTimer = (delay) => {
      const tk = banner.dataset.cgTimerKey || timerKey;
      if (window[tk]) clearTimeout(window[tk]);
      const bar = banner.querySelector('.cg-toast-progress');
      if (bar) {
        bar.style.transition = 'none';
        bar.style.transform = 'scaleX(1)';
        void bar.offsetWidth;
        bar.style.transition = `transform ${delay}ms linear`;
        requestAnimationFrame(() => {
          bar.style.transform = 'scaleX(0)';
        });
      }
      window[tk] = setTimeout(() => hideFloatingBanner(bannerId, tk), delay);
    };

    if (!banner.dataset.cgPopupBound) {
      banner.dataset.cgPopupBound = '1';
      banner.addEventListener('mouseenter', () => {
        const tk = banner.dataset.cgTimerKey;
        if (tk && window[tk]) {
          clearTimeout(window[tk]);
          window[tk] = null;
        }
        const bar = banner.querySelector('.cg-toast-progress');
        if (bar) bar.style.transition = 'none';
      });
      banner.addEventListener('mouseleave', () => {
        if (banner.classList.contains('hidden')) return;
        const origDur = parseInt(banner.dataset.cgDurationMs || '4500', 10) || 4500;
        startProgressAndTimer(Math.min(1800, origDur));
      });
    }

    banner.classList.remove('hidden', 'is-leaving');
    requestAnimationFrame(() => {
      requestAnimationFrame(() => {
        banner.classList.add('is-visible');
        startProgressAndTimer(durationMs);
      });
    });
  }
  window.showFloatingBanner = showFloatingBanner;

  async function downloadFileToPc(url, title) {
    if (window.playGlassPop) window.playGlassPop();
    const ext = url.includes('.zip') ? '.zip' : (url.includes('.mp3') ? '.mp3' : (url.includes('.wav') ? '.wav' : '.mp4'));
    const safeName = `${(title || 'clipglass_download').replace(/[^a-zA-Z0-9_\-\s]/g, '').trim().replace(/\s+/g, '_')}${title && title.includes('.') ? '' : ext}`;
    if (window.showToast) window.showToast(`Downloading "${safeName}" to your PC...`, 'info');
    try {
      const res = await fetch(url);
      if (!res.ok) {
        let errDesc = `Download failed (status ${res.status})`;
        try {
          const errData = await res.json();
          errDesc = errData.detail?.explanation || errData.detail?.title || errData.detail || errDesc;
        } catch (_) {}
        throw new Error(errDesc);
      }
      const blob = await res.blob();
      const blobUrl = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = blobUrl;
      a.download = safeName;
      document.body.appendChild(a);
      a.click();
      setTimeout(() => {
        a.remove();
        URL.revokeObjectURL(blobUrl);
      }, 1500);
      if (window.showToast) window.showToast(`Downloaded "${safeName}" to PC!`, 'success');
    } catch (err) {
      console.warn('Download error:', err);
      if (window.showToast) window.showToast('Could not download file: ' + err.message, 'error');
      else alert('Could not download file: ' + err.message);
    }
  }
  window.downloadFileToPc = downloadFileToPc;

  // Session Drawer Functions (Section 24)
  function renderSessionDrawer() {
    const list = document.getElementById('sessionDrawerList');
    if (!list) return;
    const history = getRecentHistory();
    if (!history.length) {
      list.innerHTML = `<div class="p-6 text-center text-xs text-slate-400 font-medium">No files in this session yet.</div>`;
      return;
    }

    list.innerHTML = history.map((item, idx) => {
      const isAudio = !item.type || item.type === 'audio' || (item.format && (item.format.includes('MP3') || item.format.includes('FLAC') || item.format.includes('WAV') || item.format.includes('M4A')));
      const icon = isAudio ? '♫' : '🎬';
      const color = isAudio ? 'bg-purple-500/15 text-purple-500' : 'bg-emerald-500/15 text-emerald-500';
      const fileUrl = item.fileUrl || (item.jobId ? `/api/v1/jobs/${item.jobId}/file` : '');

      return `
        <div class="p-3 rounded-2xl glass glass-rim border border-slate-200/40 dark:border-white/5 flex flex-col gap-2">
          <div class="flex items-start justify-between gap-2">
            <div class="flex items-center gap-2.5 min-w-0">
              <div class="w-8 h-8 rounded-xl ${color} flex items-center justify-center font-bold text-xs shrink-0">${icon}</div>
              <div class="min-w-0">
                <p class="text-xs font-bold text-slate-900 dark:text-white truncate">${escapeHtml(item.title)}</p>
                <p class="text-[10px] text-slate-400">${escapeHtml(item.format || 'Media')} · ${escapeHtml(item.size || 'Saved')}</p>
              </div>
            </div>
            <span class="text-[9px] font-mono font-bold text-amber-500 bg-amber-500/10 px-1.5 py-0.5 rounded-full shrink-0">15m</span>
          </div>
          <div class="flex items-center justify-between gap-1.5 pt-1.5 border-t border-slate-200/30 dark:border-white/5">
            <a href="/studio?title=${encodeURIComponent(item.title || '')}${item.jobId ? '&jobId=' + encodeURIComponent(item.jobId) : ''}${fileUrl ? '&fileUrl=' + encodeURIComponent(fileUrl) : ''}" 
               class="px-2.5 py-1 rounded-lg bg-purple-500/10 hover:bg-purple-500/20 text-purple-600 dark:text-purple-400 text-[10px] font-bold flex items-center gap-1 transition-all">
              <span>♫</span>
              <span>Open in Studio</span>
            </a>
            ${fileUrl ? `
              <button type="button" data-drawer-dl="${idx}" class="px-2.5 py-1 rounded-lg btn-blue text-white text-[10px] font-bold flex items-center gap-1 shadow-sm cursor-pointer">
                <span>↓</span>
                <span>Download</span>
              </button>
            ` : ''}
          </div>
        </div>
      `;
    }).join('');
    list.querySelectorAll('[data-drawer-dl]').forEach(btn => {
      btn.addEventListener('click', () => {
        const i = Number(btn.getAttribute('data-drawer-dl'));
        const item = history[i];
        if (!item) return;
        const url = item.fileUrl || (item.jobId ? `/api/v1/jobs/${item.jobId}/file` : '');
        if (url && window.downloadFileToPc) window.downloadFileToPc(url, item.title || 'download');
      });
    });
  }
  window.renderSessionDrawer = renderSessionDrawer;

  function toggleSessionDrawer() {
    const drawer = document.getElementById('sessionHistoryDrawer');
    if (!drawer) return;
    const isHidden = drawer.classList.contains('hidden');
    if (isHidden) {
      renderSessionDrawer();
      drawer.classList.remove('hidden');
    } else {
      drawer.classList.add('hidden');
    }
  }
  window.toggleSessionDrawer = toggleSessionDrawer;

  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
      const drawer = document.getElementById('sessionHistoryDrawer');
      if (drawer && !drawer.classList.contains('hidden')) {
        toggleSessionDrawer();
      }
    }
  });

  function clearSessionHistory() {
    sessionStorage.removeItem('clipglass-history');
    localStorage.removeItem('clipglass-history');
    renderSessionDrawer();
    if (window.updateRecentBadge) window.updateRecentBadge();
    showToast('Session history cleared', 'info');
  }
  window.clearSessionHistory = clearSessionHistory;

  function updateRecentBadge() {
    const badges = document.querySelectorAll('[data-history-count]');
    const count = getRecentHistory().length;
    badges.forEach(b => {
      b.textContent = count;
      if (count > 0) b.classList.remove('hidden');
      else b.classList.add('hidden');
    });
  }
  window.updateRecentBadge = updateRecentBadge;

  // 3D Tilt & Cursor Spotlight for Cards across all workstations (matching landing page)
  function initCardTilt() {
    const cards = document.querySelectorAll('.card, .glass-card, .glass-interactive');
    cards.forEach(c => {
      c.addEventListener('pointermove', e => {
        const r = c.getBoundingClientRect();
        const x = e.clientX - r.left, y = e.clientY - r.top;
        c.style.setProperty('--mx', x + 'px');
        c.style.setProperty('--my', y + 'px');
        const rx = ((y / r.height) - 0.5) * -6;
        const ry = ((x / r.width) - 0.5) * 6;
        c.style.transform = `perspective(800px) rotateX(${rx}deg) rotateY(${ry}deg) translateZ(2px)`;
      });
      c.addEventListener('pointerleave', () => {
        c.style.transform = '';
      });
    });
  }
  window.initCardTilt = initCardTilt;

  document.addEventListener('DOMContentLoaded', () => {
    updateRecentBadge();
    initCardTilt();
  });
})();
