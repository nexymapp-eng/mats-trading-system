// MATS Dashboard — formatters, badges, labels, SVG widgets
// Ported verbatim from claude/mats-dashboard (1).html helpers (lines 822-937)

/* eslint-disable @typescript-eslint/no-explicit-any */

export function money(n: number | null | undefined): string {
  if (n === null || n === undefined || isNaN(n as number)) return '—';
  const abs = Math.abs(n);
  const dec = abs < 1 ? 4 : abs < 100 ? 2 : 0;
  return (n < 0 ? '-$' : '$') + abs.toLocaleString('en-US', { minimumFractionDigits: dec, maximumFractionDigits: dec });
}

export function fmtPrice(n: number | null | undefined): string {
  if (!n) return '—';
  const abs = Math.abs(n);
  if (abs >= 1000) return '$' + abs.toLocaleString('en-US', { maximumFractionDigits: 0 });
  if (abs >= 1) return '$' + abs.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  return '$' + abs.toFixed(4);
}

export function pct(n: number | null | undefined, dec = 1): string {
  if (n === null || n === undefined || isNaN(n as number)) return '—';
  return (n > 0 ? '+' : '') + n.toFixed(dec) + '%';
}

export function pnlClass(n: number | null | undefined): string {
  if (n === null || n === undefined) return 'neutral';
  return n > 0 ? 'up' : n < 0 ? 'down' : 'neutral';
}

export function symbolInitials(sym: string): string {
  return sym.replace('USDT', '').slice(0, 4);
}

export function shariahBadge(status: string): string {
  if (status === 'halal') return `<span class="badge badge-mint">✓ حلال</span>`;
  if (status === 'haram') return `<span class="badge badge-coral">✗ حرام</span>`;
  return `<span class="badge badge-amber">⏳ غير مصنف</span>`;
}

export function directionBadge(dir: string): string {
  return dir === 'buy'
    ? `<span class="badge badge-mint">شراء</span>`
    : `<span class="badge badge-coral">بيع</span>`;
}

export function statusBadge(status: string): string {
  const map: Record<string, string> = { open: 'badge-azure', closed: 'badge-gray', cancelled: 'badge-coral' };
  const label: Record<string, string> = { open: 'مفتوحة', closed: 'مغلقة', cancelled: 'ملغاة' };
  // Fail-safe for unknown statuses: the raw value flows into an HTML string
  // injected via dangerouslySetInnerHTML (StatusBadge). Escaping it here
  // prevents a stored-XSS payload from reaching the DOM (SESSION 14).
  const css = map[status] || 'badge-gray';
  const text = label[status] || _escapeHtml(status);
  return `<span class="badge ${css}">${text}</span>`;
}

// Minimal HTML escaping for values interpolated into badge HTML strings.
// Used by statusBadge's unknown-status fallback (SESSION 14 XSS hardening).
function _escapeHtml(value: string): string {
  return value
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

export function closeReasonLabel(r: string | null | undefined): string {
  if (!r) return '—';
  const labels: Record<string, string> = {
    full_tp: 'هدف الربح 🎯',
    tp3_full_exit: 'هدف الربح 🎯',
    take_profit: 'هدف الربح 🎯',
    stop_loss: 'وقف الخسارة 🛑',
    trailing: 'وقف متحرك 📉',
    trailing_stop: 'وقف متحرك 📉',
    breakeven: 'تعادل مع السعر ⚖️',
    manual: 'إغلاق يدوي ✋',
    manual_close: 'إغلاق يدوي ✋',
    smart_exit: 'خروج ذكي 🧠',
    broker_submit_failed: 'فشل تنفيذ الوسيط ❌',
  };
  return labels[r] || r;
}

export function agentStatusDot(status: string): string {
  const map: Record<string, string> = {
    running: 'dot-mint dot-pulse',
    degraded: 'dot-amber',
    stopped: 'dot-coral',
    error: 'dot-coral',
  };
  return `<span class="dot ${map[status] || 'dot-mint'}"></span>`;
}

export function agentStatusLabel(status: string): string {
  return ({ running: 'يعمل', degraded: 'بطيء', stopped: 'متوقف', error: 'خطأ' } as Record<string, string>)[status] || status;
}

export function kindLabel(k: string): string {
  return ({ technical: 'فني', sentiment: 'مشاعر', shariah: 'شريعة' } as Record<string, string>)[k] || k;
}

export function sentimentLabel(l: string): string {
  return (
    {
      very_bullish: 'صاعد جداً',
      bullish: 'صاعد',
      neutral: 'محايد',
      bearish: 'هابط',
      very_bearish: 'هابط جداً',
    } as Record<string, string>
  )[l] || l;
}

export function alertIcon(cat: string): string {
  return (
    {
      trade: '💰',
      smart_exit: '🧠',
      agent_down: '⚠️',
      cooldown: '🧊',
      trade_filter: '🛡️',
      circuit_breaker: '⛔',
      risk_management: '🔥',
      system: '⚙️',
    } as Record<string, string>
  )[cat] || '🔔';
}

export function severityColor(sev: string): string {
  return ({ critical: 'coral', error: 'coral', warning: 'amber', info: 'azure' } as Record<string, string>)[sev] || 'azure';
}

export function categoryLabel(c: string): string {
  return (
    {
      trade: 'صفقة',
      smart_exit: 'خروج ذكي',
      agent_down: 'وكيل',
      cooldown: 'تبريد',
      trade_filter: 'فلتر',
      circuit_breaker: 'قاطع الدائرة',
      risk_management: 'مخاطر',
      system: 'نظام',
    } as Record<string, string>
  )[c] || c;
}

// ── Relative time (Arabic) ───────────────────────────────────────
export function timeAgo(iso: string | null | undefined, now: Date = new Date()): string {
  if (!iso) return '—';
  const d = new Date(iso);
  if (isNaN(d.getTime())) return '—';
  const diffMs = now.getTime() - d.getTime();
  const sec = Math.floor(diffMs / 1000);
  if (sec < 0) return 'الآن';
  if (sec < 60) return `منذ ${sec}ث`;
  const min = Math.floor(sec / 60);
  if (min < 60) return `منذ ${min}د`;
  const hr = Math.floor(min / 60);
  if (hr < 24) return `منذ ${hr}س ${min % 60}د`;
  const day = Math.floor(hr / 24);
  // Same calendar day = yesterday
  const yest = new Date(now);
  yest.setDate(now.getDate() - 1);
  if (day === 1 && d.getDate() === yest.getDate()) {
    const hh = String(d.getHours()).padStart(2, '0');
    const mm = String(d.getMinutes()).padStart(2, '0');
    return `أمس ${hh}:${mm}`;
  }
  if (day < 30) return `قبل ${day} ${day <= 10 ? 'أيام' : 'يوماً'}`;
  const mon = Math.floor(day / 30);
  return `قبل ${mon} ${mon === 1 ? 'شهر' : 'شهراً'}`;
}

// ── Heat ring SVG gauge ──────────────────────────────────────────
export function heatRingSVG(pctVal: number, cap: number, size = 96, stroke = 9): string {
  const r = (size - stroke) / 2;
  const c = 2 * Math.PI * r;
  const ratio = Math.min(pctVal / 100, 1);
  const color = pctVal < cap * 0.6 ? '#2fd9a6' : pctVal < cap * 0.9 ? '#ffb84d' : '#ff6b6b';
  return `<div class="ring-wrap">
    <svg width="${size}" height="${size}" viewBox="0 0 ${size} ${size}">
      <circle cx="${size / 2}" cy="${size / 2}" r="${r}" fill="none" stroke="rgba(140,145,165,0.28)" stroke-width="${stroke}"/>
      <circle cx="${size / 2}" cy="${size / 2}" r="${r}" fill="none" stroke="${color}" stroke-width="${stroke}"
        stroke-dasharray="${(ratio * c).toFixed(1)} ${c.toFixed(1)}" stroke-linecap="round"
        transform="rotate(-90 ${size / 2} ${size / 2})"/>
    </svg>
    <div class="ring-val"><b>${pctVal}%</b><span>حد ${cap}%</span></div>
  </div>`;
}
