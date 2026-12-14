"""Real browser regression, including common 375px and 390px phone viewports."""
import sys
import tempfile
import threading
from pathlib import Path
from datetime import datetime
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
import core, inventory
from app import create_app
from werkzeug.serving import make_server
from playwright.sync_api import sync_playwright

def seed(folder):
    app=create_app({"TESTING":True,"DEMO":True,"DATA_DIR":folder,"SECRET_KEY":"test-secret"})
    with core.connect(Path(folder)/"meal.db") as db:
        db.executemany("INSERT OR IGNORE INTO people VALUES(?,?)",[("demo-employee","演示员工"),("demo-manager","演示财务与管理")])
        core.confirm_salary(db,"2030-01",400000,"demo-manager")
        inventory.purchase(db,"seed","2030-01-07",[
           dict(name="猪肉",unit="斤",qty="5",amount=8000),dict(name="白菜",unit="斤",qty="4",amount=800),
           dict(name="大米",unit="斤",qty="10",amount=2500)],11300,None,"demo-chef")
        for slot,items in (("lunch",{"meat":"红烧肉","veg":"清炒白菜","rice":"米饭"}),("dinner",{"meat":"宫保鸡丁","veg":"酸辣土豆丝","bun":"馒头"})):
            core.save_menu(db,"2030-01-07",slot,items,False,True,"demo-chef")
        core.publish_week(db,"2030-01-07","demo-chef")
    return app

def visible_in_screen(page,selector):
    el=page.locator(selector).first
    box=el.bounding_box()
    assert box and box["y"]>=0 and box["y"]+box["height"]<=page.viewport_size["height"]-45, (selector,box,page.viewport_size)

def check(page,path,base):
    resp=page.goto(base+path)
    assert resp and resp.status==200, (path,resp.status if resp else None)
    page.wait_for_load_state("networkidle")
    assert page.locator("main").evaluate("(e)=>e.scrollWidth<=e.clientWidth+2"),path
    nav=page.locator(".bottom-nav").bounding_box()
    assert nav and nav["y"]>=0 and nav["y"]+nav["height"]<=page.viewport_size["height"]+1,path

def run():
    out=Path("mobile-screens");out.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp, patch("core.now",return_value=datetime(2030,1,7,8,0,tzinfo=core.TZ)):
        app=seed(tmp)
        server=make_server("127.0.0.1",0,app,threaded=True)
        t=threading.Thread(target=server.serve_forever,daemon=True);t.start()
        base="http://127.0.0.1:"+str(server.server_port)
        try:
            with sync_playwright() as pw:
                browser=pw.chromium.launch(headless=True)
                for width,height in [(390,844),(375,667)]:
                    page=browser.new_page(viewport={"width":width,"height":height},is_mobile=True,has_touch=True,device_scale_factor=1)
                    errors=[];page.on("pageerror",lambda e:errors.append(str(e)))
                    check(page,"/demo/employee",base)
                    assert page.locator('[data-tab-panel="employee-meals"]:visible').count()==1
                    visible_in_screen(page,'[data-tab-panel="employee-meals"]:visible button[name=action]')
                    page.screenshot(path=str(out/f"{width}-employee.png"))
                    page.locator('[data-tabs="employee-meals"] [data-tab=dinner]').click()
                    assert page.locator('[data-tab-panel="employee-meals"][data-key=dinner]').is_visible()
                    check(page,"/menus",base)
                    assert page.locator(".cal-day").count()==21
                    page.screenshot(path=str(out/f"{width}-calendar.png"))
                    check(page,"/ledger",base)
                    check(page,"/demo/chef",base)
                    assert page.locator('[data-tab-panel="kitchen-meals"]:visible').count()==1
                    visible_in_screen(page,'[data-tab-panel="kitchen-meals"]:visible a.btn')
                    page.screenshot(path=str(out/f"{width}-chef.png"))
                    page.locator('[data-tabs="kitchen-meals"] [data-tab=dinner]').click()
                    assert page.locator('[data-tab-panel="kitchen-meals"][data-key=dinner] a.btn').is_visible()
                    check(page,"/stock",base)
                    page.screenshot(path=str(out/f"{width}-stock.png"))
                    check(page,"/stock/batch",base)
                    page.locator('input[name=name]').fill("手机配方"+str(width))
                    page.locator('input[name=output]').fill("20")
                    row=page.locator("[data-use-row]").first
                    row.locator("[data-raw-select]").select_option(label="猪肉")
                    row.locator('input[name=qty]').fill("2")
                    assert "库存 5斤 · 剩余 3斤" in row.locator("[data-balance]").inner_text()
                    page.locator('[data-add=batch]').click()
                    row=page.locator("[data-use-row]").nth(1)
                    row.locator("[data-raw-select]").select_option(label="面粉")
                    row.locator('input[name=qty]').fill("3")
                    assert "缺 3斤" in row.locator("[data-balance]").inner_text()
                    page.locator('[data-add=batch]').click()
                    row=page.locator("[data-use-row]").nth(2)
                    row.locator("[data-raw-select]").select_option("__custom__")
                    row.locator('input[name=raw_name]').fill("玉米面")
                    row.locator('input[name=qty]').fill("1")
                    visible_in_screen(page,'button[name=action][value=recipe]')
                    visible_in_screen(page,'button[name=action][value=produce]')
                    page.screenshot(path=str(out/f"{width}-batch.png"))
                    page.locator('button[name=action][value=recipe]').click()
                    page.wait_for_load_state("networkidle")
                    assert page.url.endswith("/stock"),page.url
                    check(page,"/stock/batch",base)
                    page.locator("[data-recipe-select]").select_option(label="手机配方"+str(width))
                    page.wait_for_load_state("networkidle")
                    assert page.locator('input[name=output]').input_value()=="20"
                    assert page.locator("[data-use-row]").count()==3
                    assert page.goto(base+"/costs").status==403
                    assert page.locator(".bottom-nav a").count()==4
                    check(page,"/purchases",base)
                    assert "运营采购" not in page.locator("main").inner_text()
                    page.locator('[data-purchase-item]').first.select_option("__custom__")
                    assert page.locator("[data-purchase-custom]").first.is_visible()
                    page.locator('[data-add=purchase]').click()
                    assert page.locator('[data-entries=purchase] [data-entry-row]').count()==2
                    check(page,"/kitchen/menus",base)
                    assert page.locator("[data-quick-form]").count()>=3
                    page.locator("[data-quick-form]").first.locator("select").select_option("__custom__")
                    page.locator("[data-quick-form]").first.locator("input[name=custom]").fill("手机新菜"+str(width))
                    page.locator("[data-quick-form]").first.locator("button").click()
                    page.wait_for_load_state("networkidle")
                    assert page.locator("[data-quick-form]").first.locator("select").input_value()=="手机新菜"+str(width)
                    page.screenshot(path=str(out/f"{width}-menu.png"))
                    check(page,"/kitchen/use?day=2030-01-07&slot=lunch",base)
                    check(page,"/demo/manager",base)
                    nav=page.locator(".bottom-nav").inner_text().split()
                    assert nav==["订餐","菜单","账单","日账","库存"],nav
                    check(page,"/ledger",base)
                    assert page.url.split("?")[0].endswith("/manage")
                    assert page.locator(".bottom-nav").inner_text().split()==nav
                    assert "结算前需处理" not in page.locator("main").inner_text()
                    check(page,"/manage/daily",base)
                    page.screenshot(path=str(out/f"{width}-daily.png"))
                    check(page,"/manage/expenses",base)
                    page.locator("[data-expense-type]").select_option("gas")
                    assert page.locator("[data-gas-months]").is_visible()
                    check(page,"/manage",base)
                    page.screenshot(path=str(out/f"{width}-manage.png"))
                    check(page,"/costs",base)
                    assert not errors,errors
                    page.close()
                browser.close()
        finally:
            server.shutdown()
    print("Mobile browser checks passed at 390x844 and 375x667.")

if __name__=="__main__": run()
