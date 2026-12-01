// MATS Dashboard — static constants (mirrors risk_constants.py + design)

import type { RiskConstantPair, PageMeta, PageId } from './types';

export const RISK_CONSTANTS: RiskConstantPair[] = [
  { k: 'MIN_CONFIDENCE_THRESHOLD', v: '48' },
  { k: 'MIN_TECHNICAL_CONFIDENCE', v: '50' },
  { k: 'MIN_ADX_FOR_TRADE', v: '10' },
  { k: 'MAX_CORRELATION_HARD_REJECT', v: '0.85' },
  { k: 'MTF_TIMEFRAMES', v: '4h · 1h · 15m' },
  { k: 'STOP_LOSS_ATR_MULTIPLIER', v: '2.0×' },
  { k: 'TAKE_PROFIT_ATR_MULTIPLIER', v: '3.0×' },
  { k: 'MIN_RISK_REWARD', v: '1.5' },
  { k: 'COOLDOWN_HOURS', v: '4' },
  { k: 'MAX_CAPITAL_EXPOSURE_PCT', v: '60%' },
  { k: 'MAX_CONCURRENT_POSITIONS', v: '20' },
  { k: 'DAILY_LOSS_CIRCUIT_BREAKER_PCT', v: '10%' },
];

export const PRINCIPLES: string[] = [
  'عزل الوكلاء أولاً — كل وكيل FastAPI مستقل، منفذ خاص، REST فقط عبر Orchestrator',
  'صفر تقييد بـ APIs مدفوعة — كل المكونات مجانية أو مفتوحة المصدر',
  'تسجيل كل شيء — تسجيل DB إلزامي بطوابع ISO 8601',
  'فشل آمن لا صامت — مهلة 30 ثانية، لا إعادة محاولة، حجب الصفقة عند أي فشل',
  'الامتثال الشرعي — وكيل الشريعة له حق النقض، الأصول غير المصنفة = محجوبة',
  'إدارة المخاطر مُقنَّنة — ثوابت مُسمَّاة، لا أرقام سحرية',
  'جودة الكود — PEP 8 عبر ruff، type hints إلزامية، pytest',
  'ترتيب الأولويات — البناء: شريعة ← مخاطر ← تحليل ← سرعة ← بساطة',
];

export const PAGE_META: Record<PageId, PageMeta> = {
  overview: { title: 'نظرة عامة', sub: 'حالة النظام والمحفظة الآن' },
  trades: { title: 'الصفقات', sub: 'كل الصفقات المفتوحة والمغلقة مع سلسلة القرار الكاملة' },
  watchlist: { title: 'المراقبة والشريعة', sub: 'الأصول المراقَبة وتصنيفها الشرعي' },
  performance: { title: 'الأداء', sub: 'العائد، معدل النجاح، ومنحنى حقوق المحفظة' },
  reports: { title: 'التقارير', sub: 'بث التحليل الفني والمشاعر والشريعة' },
  system: { title: 'الوكلاء وصحة النظام', sub: 'حالة 7 microservices والبنية التحتية' },
  broker: { title: 'الوسيط والتنفيذ الحي', sub: 'حالة بوابة IBKR وتدفق الأوامر الحقيقية وقاطع الأمان' },
  alerts: { title: 'التنبيهات', sub: 'تنبيهات النظام وحالة إشعارات Telegram' },
};

export const HEAT_CAP = 60;
export const MAX_POSITIONS = 20;
// Daily loss is 10% of initial capital (1000 * 0.10 = 100)
export const DAILY_LOSS_THRESHOLD = -100;
// Per-key Gemma daily limit (3 keys × 1400 = 4200 total)
export const GEMMA_LIMIT = 1400;
export const INITIAL_CAPITAL = 1000;

export const AGENT_META: Record<
  string,
  { icon: string; color: 'azure' | 'mint' | 'amber' | 'violet' | 'coral' | 'cyan'; role: string; port: number }
> = {
  Orchestrator: { icon: '🧠', color: 'azure', role: 'محرك القرار وبوابة API — يُنسّق كل خطوات سير العمل', port: 8000 },
  'Shariah Compliance': { icon: '☾', color: 'mint', role: 'بوابة تصنيف الأصول — لها حق النقض على أي صفقة', port: 8001 },
  'Shariah Agent': { icon: '☾', color: 'mint', role: 'بوابة تصنيف الأصول — لها حق النقض على أي صفقة', port: 8001 },
  'Technical Analysis': { icon: '📈', color: 'azure', role: 'مؤشرات فنية + أنماط شموع + فيبوناتشي', port: 8002 },
  'Technical Agent': { icon: '📈', color: 'azure', role: 'مؤشرات فنية + أنماط شموع + فيبوناتشي', port: 8002 },
  'News & Sentiment': { icon: '📰', color: 'amber', role: 'أخبار RSS + Binance + Yahoo + Reddit → مشاعر', port: 8003 },
  'News Sentiment Agent': { icon: '📰', color: 'amber', role: 'أخبار RSS + Binance + Yahoo + Reddit → مشاعر', port: 8003 },
  Monitoring: { icon: '🩺', color: 'violet', role: 'فحوصات صحة كل الوكلاء + مقاييس الأداء', port: 8004 },
  'Monitoring Agent': { icon: '🩺', color: 'violet', role: 'فحوصات صحة كل الوكلاء + مقاييس الأداء', port: 8004 },
  'Risk Management': { icon: '🛡️', color: 'coral', role: 'حجم ديناميكي · SL/TP · تبريد · خروج ذكي', port: 8005 },
  'Risk Agent': { icon: '🛡️', color: 'coral', role: 'حجم ديناميكي · SL/TP · تبريد · خروج ذكي', port: 8005 },
  'Broker Execution': { icon: '⚡', color: 'cyan', role: 'تنفيذ الأوامر الحقيقية عبر بوابة IBKR والمطابقة الدورية', port: 8006 },
  'Broker Agent': { icon: '⚡', color: 'cyan', role: 'تنفيذ الأوامر الحقيقية عبر بوابة IBKR والمطابقة الدورية', port: 8006 },
};

export function agentMetaFor(name: string): { icon: string; color: 'azure' | 'mint' | 'amber' | 'violet' | 'coral' | 'cyan'; role: string; port: number } {
  return (
    AGENT_META[name] ||
    AGENT_META[name.replace(' Agent', '')] ||
    AGENT_META[name.replace(' & ', ' ')] || {
      icon: '⚙️',
      color: 'azure',
      role: 'وكيل MATS',
      port: 0,
    }
  );
}
