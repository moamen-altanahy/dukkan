"""Drive the running app in a real browser, record a video with Arabic captions and save screenshots.

    python screens/record.py https://your-host.example /downloads/out

Needs: pip install playwright, and Google Chrome installed. Creates a throwaway account.
"""
import sys, os, time, uuid, json
from playwright.sync_api import sync_playwright

BASE = sys.argv[1].rstrip("/")
OUT = sys.argv[2]
os.makedirs(OUT, exist_ok=True)
USER = "review" + uuid.uuid4().hex[:6]
PW = "review-pass-2026"
LOG = {}

CAP_JS = """
(() => {
  let d = document.getElementById('cap');
  if (!d) {
    d = document.createElement('div'); d.id = 'cap';
    d.style.cssText = 'position:fixed;left:5%;right:5%;bottom:70px;z-index:99999;background:rgba(15,23,42,.92);color:#fff;font:600 26px "Noto Kufi Arabic",system-ui;padding:14px 22px;border-radius:12px;text-align:center;direction:rtl;line-height:1.6;pointer-events:none';
    document.body.appendChild(d);
  }
  return d;
})()
"""

def cap(page, text, ms=3200):
    page.evaluate("t => { const d = %s; d.textContent = t; d.style.display = t ? 'block' : 'none'; }" % CAP_JS, text)
    page.wait_for_timeout(ms)

with sync_playwright() as p:
    b = p.chromium.launch(channel="chrome", args=["--lang=ar"])
    ctx = b.new_context(viewport={"width": 1280, "height": 720}, locale="ar-EG", record_video_dir=OUT, record_video_size={"width": 1280, "height": 720})
    page = ctx.new_page()
    page.goto(BASE + "/")
    page.wait_for_selector("#login:not(.hidden)")
    cap(page, "ده «دكان»: نظام إدارة محل بقاله. كل مستخدم له محله وبياناته الخاصة.", 4000)
    page.screenshot(path=f"{OUT}/01-login.png")
    cap(page, "هعمل حساب جديد من هنا.", 1500)
    page.click("#lg-toggle")
    page.fill("#lg-user", USER)
    page.fill("#lg-pass", PW)
    page.wait_for_timeout(800)
    page.click("#lg-go")
    page.wait_for_selector("#empty:not(.hidden)")
    cap(page, "دخلت. المحل فاضي. هحمّل كتالوج تجريبي: أصناف وأسعار افتراضية، من غير أي فواتير.", 4200)
    page.click("#starter-btn")
    page.wait_for_selector("#products .card")
    page.wait_for_timeout(600)
    page.screenshot(path=f"{OUT}/02-shop-empty-catalog.png")
    def stock_of(name):
        return page.evaluate("""n => { const c=[...document.querySelectorAll('#products .card')].find(c=>c.textContent.includes(n)); return c? c.querySelector('.muted:nth-of-type(2)').textContent : null }""", name)
    before = stock_of("RICE5"); LOG["rice_stock_before"] = before
    cap(page, f"الأرز 5 كجم قبل البيع: {before.replace('المخزون:', 'المخزون')}.", 3200)
    rice = page.locator("#products .card", has_text="RICE5").locator("button")
    oil = page.locator("#products .card", has_text="OIL1").locator("button")
    cap(page, "هضيف 2 أرز و1 زيت للسلة وأبيع.", 1800)
    rice.click(); rice.click(); oil.click()
    page.fill("#customer", "عميل تجريبي")
    page.wait_for_timeout(600)
    page.click("#checkout")
    page.wait_for_selector("#msg .ok")
    inv_txt = page.inner_text("#msg"); LOG["invoice_msg"] = inv_txt
    page.wait_for_timeout(500)
    page.screenshot(path=f"{OUT}/03-invoice-created.png")
    cap(page, f"اتعملت الفاتورة. {inv_txt}", 3800)
    after = stock_of("RICE5"); LOG["rice_stock_after_sale"] = after
    cap(page, f"المخزون نزل: الأرز بقى {after.replace('المخزون:', '')}.", 3200)
    page.click("nav button[data-tab=ops]")
    page.wait_for_selector("#invs tr td")
    page.wait_for_timeout(500)
    cap(page, "في تبويب المرتجعات: آخر فاتورة ظاهرة هنا. العميل رجّع كيس أرز.", 3600)
    inv_id = page.inner_text("#invs tr:nth-child(2) td:first-child")
    page.fill("#ret-inv", inv_id)
    page.select_option("#ret-sku", "RICE5")
    page.fill("#ret-qty", "1")
    page.click("#ret-go")
    page.wait_for_selector("#ret-msg .ok")
    LOG["return_msg"] = page.inner_text("#ret-msg")
    cap(page, "اتسجل المرتجع واتردت الفلوس بالضريبة. والكيس رجع المخزون.", 3600)
    page.select_option("#adj-sku", "MILK1")
    page.fill("#adj-delta", "-2")
    page.fill("#adj-why", "لبن منتهي")
    cap(page, "كمان: جرد وتسوية مخزون. شلت 2 لبن منتهي.", 2200)
    page.click("#adj-form button[type=submit]")
    page.wait_for_selector("#adj-msg .ok")
    page.wait_for_timeout(800)
    page.evaluate("document.getElementById('stock').scrollIntoView()")
    page.wait_for_timeout(500)
    page.screenshot(path=f"{OUT}/04-returns-stock.png")
    cap(page, "جدول المخزون بيتحدّث، وكل حركة بتتسجل في الدفاتر.", 3400)
    page.click("nav button[data-tab=reports]")
    page.wait_for_selector("#tb tr td")
    page.wait_for_timeout(600)
    page.screenshot(path=f"{OUT}/05-reports.png")
    cap(page, "التقارير: قائمة الدخل وميزان المراجعة، مجموع المدين بيساوي مجموع الدائن.", 4200)
    cap(page, "وكل ده بيشتغل على API متوثّق وعليه اختبارات.", 2500)
    page.goto(BASE + "/docs")
    page.wait_for_selector(".swagger-ui", timeout=30000)
    page.wait_for_timeout(1500)
    page.screenshot(path=f"{OUT}/06-api-docs.png")
    cap(page, "ده توثيق الـAPI على /docs.", 2500)
    ctx.close()
    vid = page.video.path()
    b.close()
os.replace(vid, f"{OUT}/dukkan-walkthrough.webm")
json.dump({"user": USER, **LOG}, open(f"{OUT}/run-log.json", "w"), ensure_ascii=False, indent=2)
print(json.dumps(LOG, ensure_ascii=False))
