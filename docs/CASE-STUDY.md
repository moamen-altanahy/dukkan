# Case study: Dukkan, a neighbourhood shop with one set of books

**Live.** https://dukkan-tan.vercel.app · **API docs.** https://dukkan-tan.vercel.app/docs ·
**Code.** https://github.com/moamen-altanahy/dukkan

Numbers below come from `status.json` (19 December 2026).

## The problem

A neighbourhood shop keeps three notebooks: the till, the stock and the books. At the end of the month nobody can say what the shop
earned, because the three disagree and nobody wrote down why. Off-the-shelf systems are priced for a chain.

## What was built

A shop system where the sale is the unit of work: checkout writes a tax-inclusive invoice, decrements stock and posts a balanced
journal entry in one transaction, or changes nothing. Returns put stock back and credit the invoice, with their own entry. The P&L,
trial balance, stock valuation and an analytics summary are derived from the postings. There are real accounts (signup, login,
password change) so the audit trail knows who did what, and a documented API with a guided demo.

## How it is put together

Python with a small routing layer, the accounting rules in `ledger.py` and `analytics.py`, one data layer in `db.py` and `sql.py`,
server-rendered pages plus a JSON API at `/docs`. Detail in `docs/ARCHITECTURE.md`; the reasoning in `docs/DECISIONS.md`.

## The hard parts, and what was done about them

**A sale that cannot half-happen.** The invoice, its lines, the stock decrement and the journal entry are one transaction; an order
that would oversell fails and leaves nothing behind.

**Books that can be audited.** Double entry with a derived trial balance means a mistake is a reversing entry, not an edit. The trial
balance endpoint answers `balanced` directly, the first thing to check in an incident.

**Returns linked to the invoice they credit.** A return has to name the invoice, so "what came back and what did it cost" is
answerable months later.

**Real accounts.** Signup and login exist because the books belong to a shop with staff, and an audit trail is worthless if everyone
shares one login.

## Numbers, measured

| Measure | Number | Where it came from |
| --- | --- | --- |
| Tests | 86 (78 unit, 8 end-to-end), 0 failed | `status.json`, 19 December 2026 |
| Coverage | 85.59% statements, branches, functions and lines | the coverage summary of that run |
| Response time | p95 23.5 ms over 200 requests, 0 errors | the load test in that run |

## What is deliberately not there

No payroll, no supplier purchase orders and no multi-branch support: the shop is one counter. A restore drill runs and its report is committed at `docs/restore-drill.json`.

---

# دراسة حالة: دكان — محل حارة بدفتر واحد

**النسخة الشغالة.** https://dukkan-tan.vercel.app · **توثيق الـAPI.** https://dukkan-tan.vercel.app/docs ·
**الكود.** https://github.com/moamen-altanahy/dukkan

الأرقام تحت من `status.json` (19 ديسمبر 2026).

## المشكلة

محل حارة بيحتفظ بتلات دفاتر: الكاشير، والمخزون، والحسابات. آخر الشهر محدش يقدر يقول المحل كسب كام، لأن التلاتة مختلفين ومحدش كتب
ليه. والأنظمة الجاهزة مسعّرة لسلسلة مش لمحل.

## إيه اللي اتبنى

نظام محل البيع فيه وحدة الشغل: الكاشير بيكتب فاتورة شاملة الضريبة، وينقّص المخزون، ويرحّل قيد مزدوج متوازن في transaction واحدة،
أو مفيش حاجة بتحصل. والمرتجعات بترجّع المخزون وتخصم من الفاتورة بقيد لوحده. والأرباح والخسائر وميزان المراجعة وتقييم المخزون
وملخص تحليلي كلهم مشتقين من القيود. وفيه حسابات حقيقية (تسجيل، دخول، تغيير كلمة سر) عشان سجل التدقيق يعرف مين عمل إيه، وAPI
موثّق مع ديمو موجّه.

## إزاي مبني

Python بطبقة routing صغيرة، وقواعد المحاسبة في `ledger.py` و`analytics.py`، وطبقة بيانات واحدة في `db.py` و`sql.py`، وصفحات من
السيرفر وJSON API على `/docs`. التفاصيل في `docs/ARCHITECTURE.md` والقرارات في `docs/DECISIONS.md`.

## أصعب الحاجات، وإيه اللي اتعمل فيها

**بيعة مستحيل تحصل نصها.** الفاتورة وسطورها ونقصان المخزون والقيد في transaction واحدة؛ والطلب اللي هيبيع زيادة بيفشل ومبيسيبش
حاجة.

**دفاتر قابلة للتدقيق.** قيد مزدوج وميزان مراجعة مشتق معناه إن الغلطة بتتصحح بقيد عكسي مش بتعديل. وendpoint ميزان المراجعة بيرد
`balanced` على طول، وده أول حاجة تتشيك في أي حادثة.

**مرتجعات مربوطة بالفاتورة اللي بتخصم منها.** المرتجع لازم يسمّي الفاتورة، فسؤال "إيه اللي رجع وكلّفني كام" بيتجاوب بعد شهور.

**حسابات حقيقية.** التسجيل والدخول موجودين لأن الدفاتر بتاعة محل فيه موظفين، وسجل التدقيق مالوش قيمة لو الكل بيستخدم حساب واحد.

## الأرقام، مقاسة

| المقياس | الرقم | مصدره |
| --- | --- | --- |
| الاختبارات | 86 (78 unit و8 end-to-end)، صفر فاشل | `status.json`، 19 ديسمبر 2026 |
| التغطية | 85.59% في statements وbranches وfunctions وlines | ملخص التغطية لنفس التشغيل |
| زمن الاستجابة | p95 = 23.5 مللي على 200 طلب، صفر أخطاء | اختبار الضغط في نفس التشغيل |

## اللي مش موجود بالقصد

مفيش مرتبات ولا أوامر شراء موردين ولا فروع متعددة: المحل كاونتر واحد. مفيش اختبار استعادة مسجل، ومفيش بيئة staging بقاعدة بيانات
خاصة.
