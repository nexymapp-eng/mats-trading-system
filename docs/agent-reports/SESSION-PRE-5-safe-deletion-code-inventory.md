# تقرير الجلسة PRE-5 — الحذف الآمن (غير الأسرار) + بناء جرد الكود code-inventory

| الحقل | القيمة |
|---|---|
| الجلسة | `PRE-5` (الرقم التسلسلي 05 من 53) |
| التاريخ | 2026-09-11 |
| يعتمد على | PRE-4 ✅ (commit `78e0565`) |
| الحالة | ✅ مكتملة (2026-09-11 — المعايير الثلاثة بأدلة، انحرافان موثقان عن التدقيق) |
| الوكيل | Buffy (Codebuff) — وكيل وحيد على الشجرة (قفل `.active-session` مفعّل) |

---

## 1 — ملخص السياق (المرحلة 1: البحث والتقصي — READ-ONLY)

**المصادر المقروءة في هذه الجلسة قبل أي تعديل:** الخطة v1.1 §0-§5 + مواصفة PRE-5 (سطر 645) · التدقيق §1-E و§5-ب و§13 و§14 و§19 · دليل البدء §3-الأربعاء (عمليات البحث الخمس) · `AGENT-MEMORY.md` كاملاً (MEM-001..014) · `INDEX.md` · `execution-log.md` · `progress.md` · حالة الشجرة الفعلية.

**حالة الشجرة عند الفتح (S0 evidence):**
- الفرع `clean-main` @ `78e0565` = إغلاق PRE-4 · `git status --porcelain` = 9 أسطر كلها untracked (وثائق الخطط في `go live phase/` + جذرية + اختبارات scripts) — متطابقة مع نهاية PRE-4، لا وكيل موازٍ (MEM-008 فحصت).
- الريموت: **لا يزال معطوباً (E-A قائم منذ PRE-1)** — هذا الجلسة لا تتضمن أي push (ولو سُمي، E-A يحجبه)؛ كل العمل commits محلية S2.

**المفاجآت الميدانية المكتشفة بالقراءة الفعلية (H1 — لا نسخ من التدقيق):**

| # | المفاجأة | الدليل | القرار (H5) |
|---|---|---|---|
| 1 | **ملفا الأسرار `.r1_key.tmp` و`.r22_status.env` غير موجودين على القرص أصلاً** — المالك حذفهما يدوياً بعد S0 (قائمة التسليم اليدوية في execution-log). | `test -e` → ABSENT لكليهما (exit 2) | E-2 يُرسل **محدَّثاً**: النصف الأول (الحذف) ✅ المنفذ؛ النصف الثاني (**تدوير المفاتيح المعنية**) لا يزال مؤكداً من المالك وحده. لا يُفترض تدوير إلا بدليل منه (MEM-014). |
| 2 | **`heatRingSVG` حيّة وليست ميتة** — مستوردة ومستخدمة في `frontend/src/components/dash/widgets.tsx:21,47` وwidgets.tsx نفسها حية (Dashboard.tsx:26 + pages.tsx:40). التدقيق عدّها ضمن الـ8 الميتة. | `git grep heatRingSVG` خارج helpers.ts → مطابقتان حيتان | تُستثنى من الحذف: **7 صادرات ميتة لا 8** (انحراف موثق عن §5-ب — المالك مُخطَر E-D). |
| 3 | **`New folder/` ليست فارغة** — تحوي 6 ملفات خطط/تدقيق قديمة (يونيو-يوليو) بينها `MATS_Audit_Report.pdf/html`. التدقيق قال «فارغة/مهملة». | `ls -la "New folder/"` → 6 ملفات (1.7MB) | الأقل حذفاً (H5): **أرشفة** إلى `docs/archive/old-plans/` نقلًا لا حذفًا (نفس منطق PRE-4)، مع ذكر القرار. `git ls-files` = 0 (غير متتبعة إطلاقاً). |
| 4 | **«سلسلة test-only ×3» فحصها الحاسم:** الملف الوحيد الذي يستورد السلسلة هو `frontend/tests/unit/components/WatchlistItem.test.tsx` (مسار نسبي `'../../../src/components/watchlist/WatchlistItem'`)؛ كل الظهورات الأخرى للاسم في الكود الحي هي `EnhancedWatchlistItem` (نوع مختلف) و`ShariahBadge` المحلية داخل `dash/widgets.tsx:34` (تصادم أسماء لا استيراد). | `git grep -n "components/watchlist/"` → سطر واحد فقط | الحذف = الملفات الأربعة (الثلاثة + اختبارها) كما في التدقيق؛ التوابل الحية (widgets.tsx) لا تُلمس. |
| 5 | لا ملف اختبارات في `frontend/src/**` إطلاقاً (كلها تحت `frontend/tests/`) — عمليات grep على src وحدها كانت كافية للحكم على الموت. | `find frontend/src -name "*.test.*"` → فارغ | — |
| 6 | `logout` route صفر مراجع فعلية (`git grep logout` في frontend/src = 0 حتى في الشيفرة) — الحذف كما في التدقيق. | grep أعلاه | — |

**تحقق كل مرشح حذف بالاسم الحرفي (المرحلة 1):** كل بنود §13 موجودة فعلاً: `ZCode-3.11.2-win-x64.exe` (163MB، sha256 `4db76b67…717`) · `.tmp_{docker,find,git,where}.txt` · `.r22_{after_out,before_out,err,live_out}.txt` · `.r22_{inventory_probe,live_probe,after_probe}.sql` · `_audit_files.txt` (22KB) · `supabase/.temp/` + `supabase/.branches/` · `node_modules/` (9.9MB) + `package.json` (59B) + `package-lock.json` الجذر · `scripts/qa_*` (8) · كل الملفات الأموات التسعة موجودة بلا مستورد واحد (git grep بالاسم والمسار = صفر لكلٍّ). كلها **متجاهلة أو غير متتبعة** — لا بند واحد متتبع فيها (كل الحذف المتتبع في qa_* والفرونت فقط).

**خط الأساس الملتقط قبل أي تعديل:**
| البوابة | النتيجة |
|---|---|
| `pytest -q` | **656 passed / 0 failed** (44 deselected) — 32.13s |
| `pytest --collect-only -q` | 656/700، صفر أخطاء استيراد |
| `ruff check .` | All checks passed (0.15.10) |
| `vitest run` (frontend) | **39 passed / 0 failed** (8 ملفات) — 45.54s |
| `tsc --noEmit` (frontend) | صفر أخطاء، exit 0 |
| `pip show pytest pytest-asyncio` | pytest 9.0.3 / pytest-asyncio 1.3.0 (SK-03) |
| `git status --porcelain` و`git log --oneline -1` | 9 أسطر متوقعة · `78e0565` (SK-06) |

---

## 2 — الخطة المكتوبة (المرحلة 2: قبل أي كود)

### أ. الملفات التي ستُنشأ/تُعدَّل/تُحذف (مسارات كاملة)

**تُنشأ:**
1. `docs/code-inventory.md` — الجرد الموحد (المخرج المركزي للجلسة).
2. `docs/agent-artifacts/PRE-5/manifest.sha256` — بصمات ما قبل/بعد + أدلة الأوامر.
3. هذا التقرير + تحديثات `docs/agent-reports/INDEX.md` · `docs/progress.md` · `docs/execution-log.md` · `docs/agent-memory/AGENT-MEMORY.md`.

**تُحذف (المتتبع — عبر `git rm`):**
4. `scripts/qa_debug.py`, `scripts/qa_test_part1.py`, `scripts/qa_test_part2.py`, `scripts/qa_test_part3.py` (4 متتبعة) — المخرجات `.txt` الأربعة متجاهلة (حذف قرصي مع البقية).
5. `frontend/src/hooks/useRealtimePositions.ts` · `frontend/src/hooks/useTheme.ts` · `frontend/src/lib/utils/calculations.ts` · `frontend/src/lib/utils/preferences.ts` · `frontend/src/lib/supabase/server-client.ts` · `frontend/src/components/ui/Skeleton.tsx` · `frontend/src/components/ui/ErrorBoundary.tsx` · `frontend/src/components/layout/ReconnectingBanner.tsx` · `frontend/src/components/watchlist/AddAssetForm.tsx` (9).
6. `frontend/src/components/watchlist/WatchlistItem.tsx` · `frontend/src/components/watchlist/ShariahBadge.tsx` · `frontend/src/components/watchlist/RemoveAssetButton.tsx` · `frontend/tests/unit/components/WatchlistItem.test.tsx` (سلسلة test-only ×3 + اختبارها — الحذف المتزامن للثلاثة والاختبار واجب).
7. `frontend/src/app/api/auth/logout/route.ts` + `frontend/src/app/api/auth/logout/route.test.ts` (لو وُجد — يُفحص لحظة التنفيذ) — بند التدقيق «logout بلا زر».

**تُعدَّل:**
8. `frontend/src/lib/dashboard/helpers.ts` — حذف **7** صادرات ميتة بالاسم الحرفي (longShortBadge :47، regimeLabel :123، directionLabel :139، smartExitColor :144، smartExitBarColor :149، smartExitActionLabel :154، timeStr :224) — **مع استثناء heatRingSVG :234** (حيّة — انحراف موثق).

**تُحذف (غير المتتبع — عبر `git clean -fX` الأنماط المسمّاة حصراً):**
9. `ZCode-3.11.2-win-x64.exe` · `.tmp_*.txt` (4) · `.r22_*_out.txt` + `.r22_*.sql` (7) · `_audit_files.txt` · `supabase/.temp/` · `supabase/.branches/` · `node_modules/` الجذر · `package.json` · `package-lock.json` الجذر (جميعها متجاهلة — لا قيمة سرية في أيٍّ منها، فحص PRE-2 وأُعيد التحقق).
10. `"New folder/"` — **بعد أرشفة محتوياتها الستة** إلى `docs/archive/old-plans/`.

**ممنوع حذفها أو قراءتها (E-2):** `.r1_key.tmp` و`.r22_status.env` — **غير موجودين أصلاً**؛ يوثَّق ذلك فقط.

### ب. اختبارات القبول التي ستُشغَّل والنتيجة المتوقعة

| # | الاختبار/الفحص | المتوقع |
|---|---|---|
| 1 | `pytest -q --tb=no` (بعد كل commit متتبع) | 656 passed — **بلا تغيير** (لا شيء محذوف يمس الباك‌إند) |
| 2 | `pytest frontend/tests` عبر vitest: `npx vitest run` | 39→**36 passed / 0 failed** (فقدان 3 اختبارات WatchlistItem المحذوفة عمداً) |
| 3 | `npx tsc --noEmit` | صفر أخطاء (إثبات أن الحذف لم يكسر أي استيراد) |
| 4 | `ruff check .` | نظيف |
| 5 | `git grep` بالأسماء المحذوفة | صفر نتائج (إثبات الصفر المرجعي بعد الحذف) |
| 6 | عمليات البحث الخمس للجرد | جدول ملف:سطر لكل معرف، مقروء هذه الجلسة |
| 7 | `git status` النهائي | نظيف أو محسوم (untracked الخاص بالوثائق الحاكمة فقط) |

### ج. المخاطر وكيف أتحقق أنها لم تقع

| الخطر | كيف أتحقق |
|---|---|
| حذف ملف حي بالاشتباه | تحقق H1 أعلاه + `tsc --noEmit` + vitest بعد الحذف (اختبار كاشف أي استيراد مكسور) |
| حذف شيء خارج القوائم المعتمدة (H7) | `git clean` بأنماط مسماة حصراً (-X فقط المتجاهل) وليس `-fdx`؛ كل حذف متتبع عبر `git rm` بالاسم الحرفي؛ diff المسرح يُفحص قبل كل commit |
| كسر helpers.ts أثناء حذف الصادرات | tsc + vitest فوراً بعد التعديل |
| فقدان بيانات من `New folder/` | الأرشفة قبل الحذف + sha256 قبل/بعد |
| تعارض مع وكيل موازٍ | قفل `.active-session` + فحص HEAD قبل كل commit (MEM-008/011) |

### د. نقاط التراجع

- المتتبع: `git revert` أو `git restore --source=78e0565 -- <path>` — نقطة البداية `78e0565` موثقة.
- غير المتتبع: ZCode exe هو مثبّت قابل لإعادة التنزيل؛ البقية مخرجات أوامر مؤقتة بلا قيمة (موثقة بالأحجام في §1)؛ `New folder/` مؤرشفة لا محذوفة.
- حزمة رجوع PRE-1 لا تزال محفوظة خارج المستودع (شرط PRE-5 المسبق ✅).

## 3 — المراجعة والتدقيق المسبق (المرحلة 3)

- كل بند نجاح من مواصفة PRE-5 يقابله نشاط: (الحذف كل بند في commit مستقل → §4 التنفيذ) · (الجرد 25 معرفاً بملف:سطر → `docs/code-inventory.md`) · (E-2 مرسل ومؤرخ → §5) · (INDEX/ذاكرة → §6).
- خارج النطاق المحصور: لا push (E-A)، لا حذف فروع، لا تعديل كود باك‌إند، لا لمس migrations.
- المهارات SK-03/SK-06 مثبتة أعلاه بأدلة.
- **النتيجة: جاهز للتنفيذ.**

---

## 4 — التنفيذ (المرحلة 4)

| # | العملية | الدليل | commit |
|---|---|---|---|
| 1 | حذف 13 ملفاً مؤقتاً/probes + `ZCode-3.11.2-win-x64.exe` (163MB) + `_audit_files.txt` عبر `git clean -fX` بأنماط مسماة؛ `supabase/.temp/` + `.branches/` عبر `git clean -fdX` | مخرجات clean: "Removing …" ×15 (exit 0) — sha256 ما قبل الحذف للأثر الكامل في artifacts | — (كلها ignored — بلا أثر git أصلاً) |
| 2 | حذف الجذر الشارد: `node_modules/` (9.9MB) + `package.json` (59B) + `package-lock.json` — `git rm --cached` كشف أنهما **غير مفهرسين أصلاً** ("pathspec did not match") ثم rm قرصي | sha256 package.json قبل الحذف: `01611639…92c3` | — (ignored) |
| 3 | حذف `scripts/qa_*` الثمانية (rm قرصي) | `git check-ignore -v` أثبت تجاهلها بـ .gitignore:90-91 — ليست متتبعة (مفارقة عن صياغة «المتتبعة» في الخطة؛ الحذف منفذ كاملاً) | — (ignored) |
| 4 | حذف كود الفرونت الميت §5-ب: 14 ملفاً عبر `git rm` (9 ملفات معزولة + سلسلة test-only الثلاثة + اختبارها + logout route) | `git diff --cached --stat`: **14 files, 842 deletions** | `4d05185` |
| 5 | حذف **7** صادرات ميتة من helpers.ts بالاسم الحرفي (استثناء `heatRingSVG` — حية) | diff: 55 deletions؛ grep الـ7 = صفر؛ tsc exit 0؛ vitest خضراء | `ec6b47d` |
| 6 | توسيع `.gitignore`: `!docs/code-inventory.md` (المخرج المركزي — نفس مستوى execution-log) | `git check-ignore` → غير متجاهلة | `917b9ec` |
| 7 | أرشفة `"New folder/"` (6 ملفات خطط قديمة — ليست فارغة خلافاً للتدقيق) إلى `docs/archive/old-plans/` نقلًا + sha256 **6/6 متطابقة** ثم حذف المجلد | قبل/بعد في artifacts؛ add -f وفق تقليد PRE-4 (docs/* مُتجاهلة بقائمة سماح) | `488e68c` |
| 8 | بناء `docs/code-inventory.md` — عمليات البحث الخمس + جدول الـ25 معرفاً | الأوامر ومخرجاتها موثقة في التقرير §1 والـartifacts | commit الإغلاق |

## 5 — E-2 (إلزامي) — مرسل ومؤرخ 2026-09-11

> **تحديث جوهري**: التصعيد لا يتعلق بالحذف — الملفان **غير موجودين على القرص أصلاً** (المالك حذفهما يدوياً بعد جلسة S0 وفق قائمة التسليم اليدوية في execution-log). **النصف الأول من E-2 (الحذف اليدوي) ✅ منفذ بيد المالك**.

```
[تصعيد E-2 — PRE-5 — 2026-09-11]
الموقف: ملفا الأسرار (.r1_key.tmp و.r22_status.env) غير موجودين على القرص (حذف المالك بعد S0)؛ تأكيد تدوير المفاتيح المعنية غير موثق بعد.
لماذا يحجب: إغلاق E-2 نهائياً يتطلب دليلاً من المالك بأن التدوير تم — لا يفترض الوكيل ذلك (قاعدة MEM-014: لا ادعاء عن بيئة خارج الشجرة بلا دليل منها).
ما أنجزته حتى الآن: توثيق غياب الملفين بأمر test -e (exit 2)؛ لا سرّ في أي ملف حُذف هذه الجلسة (إعادة فحص PRE-2 الأربعة طبقات تُعتمد).
الخيارات: (1) يؤكد المالك «تم التدوير» → يُغلق E-2 في الذاكرة واللوحة — الأسرع · (2) يكتشف المالك أن تدويراً ناقصاً → يحدد ما تبقى ويتصرف (يد المالك وحدها).
توصيتي: (1) لأن S0 صنّف الملفين محليين (MAILPIT/STUDIO نمط supabase stack) والمكدس المحلي يُبطَل بإعادة بنائه على أي حال.
ما أحتاجه منك بالضبط: سطر واحد: «تم التدوير» (أو تحديد ما تبقى من تدوير).
```

## 6 — الإغلاق (المرحلة 5)

### قائمة معايير النجاح — الحكم النهائي

| # | المعيار | الحالة | الدليل |
|---|---|---|---|
| 1 | كل بند حذف من §13/§5-ب منفذ أو مستبعد بمبرر | ✅ | §4 أعلاه: كل بنود §13 منفذة · §5-ب: 14 ملفاً + 7 صادرات محذوفة، **heatRingSVG مستثناة بمبرر موثق** (حيّة — widgets.tsx:21,47) · الملفان السريان: غير موجودين أصلاً |
| 2 | الجرد يغطي 100% من معرفات FIX بملف:سطر مقروء هذه الجلسة | ✅ | `docs/code-inventory.md`: **25/25 معرفاً** بأمثلة حية + عمليات البحث الخمس منفذة حرفياً (لا نسخ من التدقيق — كل موقع فُحص بـgrep/قراءة في هذه الجلسة، وانحرف عنها في موضعين موثقين) |
| 3 | E-2 مرسل ومؤرخ؛ `git status` نظيف | ✅ | §5 أعلاه (2026-09-11) · status: صفر تعديلات متتبعة؛ المتبقي untracked = أصول المالك ما قبل الجلسة (وثائق الخطط + scripts/test_*.py — موثقة في §1 ولا يملكها هذا الجلسة) |

### الفحص الشامل النهائي (بعد كل الحذف)

| البوابة | قبل | بعد | الحكم |
|---|---|---|---|
| pytest | 656/0 | **656/0** | لا انحدار — الباك‌إند لم يُلمس |
| ruff check . | نظيف | **نظيف** | ✅ |
| vitest (frontend) | 39/0 (8 ملفات) | **35/0 (7 ملفات)** | الفقدان المقصود: WatchlistItem.test.tsx (4 اختبارات) المحذوف مع سلسلته الميتة |
| tsc --noEmit | 0 | **0** | صفر استيراد مكسور |
| grep المعرّفات المحذوفة | — | **صفر** | ZERO-REF-PROOF |

**ملاحظات انضباط صريحة (الصدق الكامل §6.2-3):**
1. محاولة commit واحدة فشلت (`cd ..` تجاوز الجذر) — أُعيدت من الجذر فوراً؛ لا أثر جانبي.
2. `frontend/.next/types/.../logout/route.ts` المولَّد القديم أربك tsc مؤقتاً بعد حذف الـroute — ملف مولَّد (غير متتبع) حُذف وأُعيد الفحص: نظيف.
3. `scripts/qa_*.py` كانت متجاهلة لا متتبعة — خلافاً لصياغة الخطة؛ الحذف قرصي موثق بالأدلة.
4. انحرافان عن التدقيق (heatRingSVG حية، New folder غير فارغة) — كلاهما أُصلح لصالح الأمان (الاستثناء/الأرشفة) والمالك مُخطَر E-D.
5. مهارة مسجّل الجلسات الخارجية (`pac-session draft/finalize`) علّقت حتى timeout (120 ثانية) مرتين متتاليتين دون إنتاج ملف جلسة — أداة منزلية خارج نطاق الجلسة؛ كل سجلات الجلسة الإلزامية (التقرير/الأدلة/INDEX/log/الذاكرة) مكتملة في المستودع، والمهارة تُعالج في جلسة لاحقة (قائمة «لاحقاً»).
