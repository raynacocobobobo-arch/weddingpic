import base64
import io
from types import SimpleNamespace
import hashlib
import hmac
import json
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
import core
import inventory
from app import create_app

def clock(day="2030-01-07",hour="08:00"):
    return datetime.fromisoformat(day+"T"+hour).replace(tzinfo=core.TZ)

class CoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.db=core.connect(Path(self.tmp.name)/"test.db")
        core.initialize(self.db)
        self.db.executemany("INSERT INTO people VALUES(?,?)",[("a","A"),("b","B"),("m","M")])
        with patch("core.now",return_value=clock()):
            core.confirm_salary(self.db,"2030-01",400000,"m")
        self.db.commit()
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(self.db.close)

    def test_exact_cents(self):
        self.assertEqual(core.allocate(100,{"a":1,"b":1,"c":1}),({"a":34,"b":33,"c":33},0))
        self.assertEqual(inventory.qty("1.25","公斤"),2500)
        for bad in ("NaN","-1","0","0.0001"):
            with self.assertRaises(ValueError): inventory.qty(bad,"斤")
        with self.assertRaises(ValueError): inventory.qty("1.5","个")

    def purchase(self,token,name,q,amount,unit="斤"):
        inventory.purchase(self.db,token,core.today(),[dict(name=name,unit=unit,qty=q,amount=amount)],amount,None,"m")
        return self.db.execute("SELECT id FROM stock_items WHERE name=?",(name,)).fetchone()[0]

    def menu(self,day,slot,items):
        core.save_menu(self.db,day,slot,items,False,True,"m")
        core.publish_week(self.db,day,"m")

    def test_weighted_average_and_two_meals(self):
        with patch("core.now",return_value=clock()):
            pork=self.purchase("p1","猪肉","4",6000)
            self.purchase("p2","猪肉","6",10800)
            self.menu("2030-01-07","lunch",{"meat":"红烧肉"})
            self.menu("2030-01-07","dinner",{"meat":"炒肉"})
            core.order(self.db,"a","2030-01-07","lunch",{"meat":2},False,"a")
            core.order(self.db,"b","2030-01-07","lunch",{"meat":4},False,"b")
            core.order(self.db,"a","2030-01-07","dinner",{"meat":2},False,"a")
            self.assertEqual(core.preview(self.db,"2030-01")["rows"],[])
        with patch("core.now",return_value=clock(hour="12:00")):
            inventory.finish_meal(self.db,"l","2030-01-07","lunch",[dict(item=pork,qty="3",category="meat")],{},"","m")
            r=inventory.get_item(self.db,pork)
            self.assertEqual((r["quantity"],r["value"]),(7000,11760))
            p=core.preview(self.db,"2030-01")
            self.assertEqual(p["costs"]["actual_food"],5040)
            self.assertEqual(p["total"],5040)
            self.assertEqual(sum(x["common"] for x in p["rows"]),0)
            with self.assertRaises(ValueError): core.cancel(self.db,"a","2030-01-07","lunch","m",True)
        with patch("core.now",return_value=clock(hour="18:00")):
            inventory.finish_meal(self.db,"d","2030-01-07","dinner",[dict(item=pork,qty="2",category="meat")],{"meat":2},"","m")
            p=core.preview(self.db,"2030-01")
            self.assertEqual(p["costs"]["free_food"],1680)
            self.assertEqual(p["costs"]["actual_food"],8400)
            self.assertEqual(p["costs"]["carry"],8400)
            self.assertEqual(p["issues"],[])
            daily=inventory.daily(self.db,"2030-01-07")
            self.assertEqual((daily["purchase"],daily["lunch"],daily["dinner"],daily["closing"]),(16800,5040,3360,8400))
        with patch("core.now",return_value=clock("2030-02-01")):
            p=core.close_month(self.db,"2030-01","m")
            self.assertEqual(p["costs"]["public_rate"],133893)
            self.assertEqual(p["costs"]["public_charge"],401680)
            self.assertEqual(p["costs"]["public_unallocated"],0)
            self.assertEqual(p["total"],p["costs"]["actual_cost"])
            self.assertEqual({r["person"]:r["common"] for r in p["rows"]},{"a":267787,"b":133893})
            self.assertEqual(inventory.daily(self.db,"2030-02-01")["opening"],8400)
            with self.assertRaises(ValueError): core.mark_paid(self.db,"2030-01","a","a",True)
            core.mark_paid(self.db,"2030-01","a","a",True,"转账到账")
            with self.assertRaises(ValueError): core.reopen_month(self.db,"2030-01","m","有误")

    def test_batch_carry_and_exact_value(self):
        with patch("core.now",return_value=clock()):
            flour=self.purchase("p","面粉","10",1001)
            inventory.make_batch(self.db,"b","2030-01-07","包子","个","3",[dict(item=flour,qty="10")],True,"m")
            item=self.db.execute("SELECT id FROM stock_items WHERE name='包子'").fetchone()[0]
            self.assertEqual(inventory.get_item(self.db,item)["value"],1001)
            self.assertEqual(inventory.daily(self.db,core.today())["closing"],1001)
            self.menu("2030-01-07","lunch",{"bao":"包子"})
            core.order(self.db,"a","2030-01-07","lunch",{"bao":2},False,"a")
        with patch("core.now",return_value=clock(hour="12:00")):
            inventory.finish_meal(self.db,"l",core.today(),"lunch",[dict(item=item,qty="1",category="bao")],{},"","m")
            self.assertEqual(inventory.get_item(self.db,item)["value"],667)
            self.assertEqual(core.preview(self.db,"2030-01")["total"],334)
        with patch("core.now",return_value=clock("2030-02-01")):
            core.close_month(self.db,"2030-01","m")
            core.confirm_salary(self.db,"2030-02",400000,"m")
            self.menu(core.today(),"lunch",{"bao":"包子"})
            core.order(self.db,"b",core.today(),"lunch",{"bao":4},False,"b")
        with patch("core.now",return_value=clock("2030-02-01","12:00")):
            inventory.finish_meal(self.db,"l2",core.today(),"lunch",[dict(item=item,qty="2",category="bao")],{},"","m")
            self.assertEqual(inventory.get_item(self.db,item)["value"],0)
            p=core.preview(self.db,"2030-02")
            self.assertEqual(p["costs"]["actual_food"],667)
            self.assertEqual(p["costs"]["opening"],667)
            self.assertEqual(p["issues"],[])

    def test_expenses_and_reversal(self):
        with patch("core.now",return_value=clock()):
            item=self.purchase("p","米","10",1000)
            inventory.discard(self.db,"w",core.today(),item,"2","不宜使用","m")
            self.assertEqual(inventory.get_item(self.db,item)["value"],800)
            inventory.reverse_latest(self.db,"rev",2,"登记错误","m")
            self.assertEqual(inventory.get_item(self.db,item)["value"],1000)
            inventory.expense(self.db,"gas",core.today(),"gas",301,2,"燃气",None,"m")
            inventory.expense(self.db,"eq",core.today(),"equipment",200,1,"设备",None,"m")
            self.assertEqual(core.preview(self.db,"2030-01")["costs"]["common"],400351)
            self.assertEqual(core.preview(self.db,"2030-02")["costs"]["common"],400150)
            self.assertEqual(inventory.daily(self.db,core.today())["operating"],501)
            self.assertEqual(inventory.daily(self.db,core.today())["closing"],1000)

    def test_no_meals_blocks_close(self):
        with patch("core.now",return_value=clock("2030-02-01")):
            p=core.preview(self.db,"2030-01")
            self.assertEqual(p["rows"],[])
            self.assertEqual(p["costs"]["public_unallocated"],400000)
            with self.assertRaisesRegex(ValueError,"无计费用餐"): core.close_month(self.db,"2030-01","m")
            self.assertEqual(self.db.execute("SELECT COUNT(*) FROM closings").fetchone()[0],0)

    def test_no_duplicate_or_negative_stock(self):
        with patch("core.now",return_value=clock()):
            item=self.purchase("p","米","1",100)
            self.db.commit()
            with self.assertRaises(ValueError):
                with self.db: self.purchase("p","米","1",100)
            with self.assertRaises(ValueError):
                with self.db: inventory.discard(self.db,"bad",core.today(),item,"2","误差","m")
            self.assertEqual(inventory.get_item(self.db,item)["quantity"],1000)
            self.assertEqual(self.db.execute("SELECT COUNT(*) FROM receipts").fetchone()[0],1)

    def test_uniform_meal_rate_and_verified_loss(self):
        with patch("core.now",return_value=clock()):
            item=self.purchase("p","米","10",1000)
            inventory.discard(self.db,"loss",core.today(),item,"1","核实正常损耗","m")
            self.menu(core.today(),"lunch",{"rice":"米饭","meat":"肉"})
            core.order(self.db,"a",core.today(),"lunch",{"rice":2},False,"a")
            core.order(self.db,"b",core.today(),"lunch",{"rice":4},False,"b")
            self.menu(core.today(),"dinner",{"rice":"米饭"})
            core.order(self.db,"b",core.today(),"dinner",{"rice":2},False,"b")
            core.confirm_salary(self.db,"2030-01",200,"m","测试")
        with patch("core.now",return_value=clock(hour="12:00")):
            with self.assertRaisesRegex(ValueError,"没有员工或厨师"):
                inventory.finish_meal(self.db,"bad",core.today(),"lunch",[dict(item=item,qty="1",category="meat")],{},"","m")
            inventory.finish_meal(self.db,"l",core.today(),"lunch",[dict(item=item,qty="3",category="rice")],{},"","m")
        with patch("core.now",return_value=clock(hour="18:00")):
            inventory.finish_meal(self.db,"d",core.today(),"dinner",[dict(item=item,qty="1",category="rice")],{},"","m")
        with patch("core.now",return_value=clock("2030-02-01")):
            p=core.close_month(self.db,"2030-01","m")
            self.assertEqual(p["costs"]["common"],300)
            self.assertEqual({r["person"]:r["common"] for r in p["rows"]},{"a":100,"b":200})
            self.assertEqual({r["person"]:r["food"] for r in p["rows"]},{"a":100,"b":300})
            self.assertEqual(p["total"],700)
            self.assertEqual(p["costs"]["difference"],0)

    def test_historical_meal_replay_and_correction(self):
        with patch("core.now",return_value=clock()):
            item=self.purchase("p1","猪肉","10",10000)
            self.menu(core.today(),"lunch",{"meat":"红烧肉"})
            core.order(self.db,"a",core.today(),"lunch",{"meat":2},False,"a")
            self.menu("2030-01-08","lunch",{"meat":"红烧肉"})
            core.order(self.db,"b","2030-01-08","lunch",{"meat":2},False,"b")
        with patch("core.now",return_value=clock("2030-01-08")):
            self.purchase("p2","猪肉","10",20000)
        with patch("core.now",return_value=clock("2030-01-08","12:00")):
            inventory.finish_meal(self.db,"l2",core.today(),"lunch",[dict(item=item,qty="6",category="meat")],{},"","m")
            self.assertEqual(inventory.get_item(self.db,item)["value"],21000)
            self.db.commit()
            with self.assertRaises(ValueError):
                with self.db: inventory.finish_meal(self.db,"too-much","2030-01-07","lunch",[dict(item=item,qty="11",category="meat")],{},"漏登","m",historical=True)
            self.assertEqual(inventory.get_item(self.db,item)["value"],21000)
            self.assertFalse(self.db.execute("SELECT 1 FROM stock_events WHERE token='too-much'").fetchone())
            inventory.finish_meal(self.db,"l1","2030-01-07","lunch",[dict(item=item,qty="5",category="meat")],{},"漏登","m",historical=True)
            self.assertEqual(inventory.get_item(self.db,item)["quantity"],9000)
            self.assertEqual(inventory.get_item(self.db,item)["value"],15000)
            self.assertEqual(inventory.daily(self.db,"2030-01-07")["lunch"],5000)
            self.assertEqual(inventory.daily(self.db,"2030-01-08")["lunch"],10000)
            self.assertEqual(core.preview(self.db,"2030-01")["issues"],[])
            inventory.reopen_meal(self.db,"2030-01-07","lunch","undo","用量有误","m")
            self.assertEqual(inventory.get_item(self.db,item)["value"],21000)
            self.assertEqual(inventory.daily(self.db,"2030-01-07")["lunch"],0)
            oid=self.db.execute("SELECT id FROM orders WHERE person='a'").fetchone()[0]
            core.correct_order(self.db,oid,{"meat":4},"实际两份","m")
            inventory.finish_meal(self.db,"l1b","2030-01-07","lunch",[dict(item=item,qty="4",category="meat")],{},"更正后补录","m",historical=True)
            self.assertEqual(core.preview(self.db,"2030-01")["issues"],[])
            self.assertEqual(self.db.execute("SELECT COUNT(*) FROM stock_revisions").fetchone()[0],3)
        with patch("core.now",return_value=clock("2030-02-01")):
            p=core.close_month(self.db,"2030-01","m")
            self.assertEqual(p["total"],p["costs"]["actual_cost"])
            with self.assertRaises(ValueError): inventory.reopen_meal(self.db,"2030-01-07","lunch","locked","测试","m")

    def test_base_salary_auto_at_close(self):
        with patch("core.now",return_value=clock()):
            self.db.execute("DELETE FROM settings WHERE key='salary:2030-01'")
            item=self.purchase("auto-p","米","1",100)
            self.menu(core.today(),"lunch",{"rice":"米饭"})
            core.order(self.db,"a",core.today(),"lunch",{"rice":2},False,"a")
            self.assertNotIn("财务尚未核定工资",core.preview(self.db,"2030-01")["issues"])
        with patch("core.now",return_value=clock(hour="12:00")):
            inventory.finish_meal(self.db,"auto-l",core.today(),"lunch",[dict(item=item,qty="1",category="rice")],{},"","m")
        with patch("core.now",return_value=clock("2030-02-01")):
            p=core.close_month(self.db,"2030-01","m")
            self.assertEqual(p["total"],400100)
            self.assertEqual(self.db.execute("SELECT value FROM settings WHERE key='salary:2030-01'").fetchone()[0],"400000")

    def test_missing_ingredient_not_bypassed_by_note(self):
        with patch("core.now",return_value=clock()):
            self.menu(core.today(),"lunch",{"meat":"红烧肉"})
            core.order(self.db,"a",core.today(),"lunch",{"meat":2},False,"a")
        with patch("core.now",return_value=clock(hour="12:00")):
            with self.assertRaisesRegex(ValueError,"缺少食材"):
                inventory.finish_meal(self.db,"l",core.today(),"lunch",[],{},"随意说明","m")

    def test_salary_baseline_and_reversal(self):
        self.db.execute("INSERT INTO settings VALUES('salary_base:2030-02','420000')")
        self.assertEqual(core.salary_base(self.db,"2030-01"),400000)
        self.assertEqual(core.salary_base(self.db,"2030-03"),420000)
        with self.assertRaisesRegex(ValueError,"撤销收款"):
            core.mark_paid(self.db,"2030-01","a","m",False)

    def test_salary_ack(self):
        with patch("core.now",return_value=clock()):
            core.acknowledge_salary(self.db,"2030-01","chef",400000,"disputed","请核对")
            self.assertIn("厨师对工资有异议",core.preview(self.db,"2030-01")["issues"])
            with self.assertRaises(ValueError): core.confirm_salary(self.db,"2030-01",390000,"m")
            core.confirm_salary(self.db,"2030-01",390000,"m","已核定调整")
            core.acknowledge_salary(self.db,"2030-01","chef",390000,"accepted")
            self.assertEqual(core.preview(self.db,"2030-01")["costs"]["salary_state"],"accepted")

class WebTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.app=create_app({"TESTING":True,"DEMO":True,"DATA_DIR":self.tmp.name,"SECRET_KEY":"test-secret"})
        self.client=self.app.test_client()
    def post(self,path,data):
        with self.client.session_transaction() as s: data=dict(data,csrf=s["csrf"])
        return self.client.post(path,data=data,follow_redirects=True)
    def role(self,role):
        self.assertEqual(self.client.get("/demo/"+role,follow_redirects=True).status_code,200)
    def test_transient_receipt_ocr(self):
        self.role("chef")
        with self.client.session_transaction() as session:
            headers={"X-CSRF-Token":session["csrf"]}
        img=b"\xff\xd8\xfftest"
        with patch("app.subprocess.run",return_value=SimpleNamespace(stdout="猪肉\n合计 60.00\n".encode())) as run:
            r=self.client.post("/receipt/recognize",data=img,content_type="image/jpeg",headers=headers)
            self.assertEqual(r.status_code,200)
            self.assertEqual(r.json["total"],"60.00")
            self.assertEqual(run.call_args.kwargs["input"],img)
            self.assertEqual(list((Path(self.tmp.name)/"uploads").iterdir()),[])
        self.assertEqual(self.client.post("/receipt/recognize",data=img,content_type="image/jpeg").status_code,403)
        self.assertEqual(self.post("/purchases",{"attachment":(io.BytesIO(img),"receipt.jpg"),"op_token":"old","total":"60"}).status_code,400)
        self.assertEqual(list((Path(self.tmp.name)/"uploads").iterdir()),[])
        self.assertFalse(list((Path(self.tmp.name)/"receipt_pending").glob("*")))
        self.role("employee")
        with self.client.session_transaction() as session:
            headers={"X-CSRF-Token":session["csrf"]}
        self.assertEqual(self.client.post("/receipt/recognize",data=img,content_type="image/jpeg",headers=headers).status_code,403)

    def test_pages_roles(self):
        with patch("core.now",return_value=clock()):
            self.role("employee")
            for p in ("/","/menus","/ledger"): self.assertEqual(self.client.get(p).status_code,200,p)
            for p in ("/stock","/manage","/purchases","/manage/daily","/api/costs"): self.assertEqual(self.client.get(p).status_code,403,p)
            self.role("chef")
            for p in ("/kitchen","/kitchen/menus","/purchases","/stock","/stock/batch"): self.assertEqual(self.client.get(p).status_code,200,p)
            self.assertTrue(self.client.get("/").location.endswith("/kitchen"))
            self.assertEqual(self.post("/costs/salary",{"month":"2030-01","amount":"4000"}).status_code,403)
            self.role("finance")
            for p in ("/","/manage","/manage/daily","/stock","/costs","/manage/audit"): self.assertEqual(self.client.get(p).status_code,200,p)
            self.assertNotIn("管理后台",self.client.get("/").get_data(as_text=True))
            self.assertEqual(self.client.get("/ledger").status_code,302)
            self.assertIn("/manage",self.client.get("/ledger").location)
            self.assertEqual(self.client.get("/feedback").status_code,404)
            self.assertNotIn("结算前需处理",self.client.get("/manage").get_data(as_text=True))

    def test_quick_menu_and_salary_boundary(self):
        with patch("core.now",return_value=clock()):
            self.role("chef")
            base={"week":"2030-01-07","day":"2030-01-07","slot":"lunch","action":"item"}
            self.assertEqual(self.post("/kitchen/menus",dict(base,category="meat",choice="__custom__",custom="测试炖肉")).status_code,200)
            self.assertEqual(self.post("/kitchen/menus",dict(base,category="veg",choice="清炒白菜")).status_code,200)
            self.assertEqual(self.post("/kitchen/menus",dict(base,category="staple",choice="rice|米饭")).status_code,200)
            with core.connect(Path(self.tmp.name)/"meal.db") as c:
                m=core.get_menu(c,"2030-01-07","lunch")
                self.assertEqual(m["items"],{"meat":"测试炖肉","veg":"清炒白菜","rice":"米饭"})
                self.assertEqual(m["published"],1)
                self.assertTrue(c.execute("SELECT 1 FROM dishes WHERE name='测试炖肉'").fetchone())
            self.assertEqual(self.client.get("/costs").status_code,403)
            self.role("employee")
            self.assertIn("测试炖肉",self.client.get("/eat").get_data(as_text=True))
            self.assertEqual(self.post("/order",{"day":"2030-01-07","slot":"lunch","q_meat":"1"}).status_code,200)
            self.role("chef")
            self.assertEqual(self.post("/kitchen/menus",dict(base,category="meat",choice="")).status_code,400)
            self.assertEqual(self.post("/kitchen/menus",dict(base,category="veg",choice="")).status_code,200)
            with core.connect(Path(self.tmp.name)/"meal.db") as c:
                self.assertEqual(core.get_menu(c,"2030-01-07","lunch")["items"],{"meat":"测试炖肉","rice":"米饭"})

    def test_full_web_flow(self):
        with patch("core.now",return_value=clock()):
            self.role("manager")
            self.assertEqual(self.post("/manage/policy",{"public_cap":"9","confirm":"1"}).status_code,404)
            self.assertEqual(self.post("/costs/salary",{"month":"2030-01","amount":"4000"}).status_code,200)
            self.role("chef")
            self.assertEqual(self.post("/costs/salary/ack",{"month":"2030-01","expected":"400000","state":"accepted"}).status_code,404)
            form={"week":"2030-01-07","day":"2030-01-07","slot":"lunch","action":"save","picker":"1","pick_meat":"__custom__","custom_meat":"酱香鸡腿","staple_1":"rice|米饭","save_common":"1"}
            self.assertEqual(self.post("/kitchen/menus",form).status_code,200)
            self.assertEqual(self.post("/kitchen/menus",dict(form,action="publish")).status_code,200)
            self.assertEqual(self.post("/purchases",{"action":"purchase","op_token":"purchase","total":"12","name":["鸡腿","大米"],"unit":["斤","斤"],"qty":["1","2"],"amount":["10","2"]}).status_code,200)
            self.assertIn("鸡腿",self.client.get("/stock").get_data(as_text=True))
            self.role("employee")
            self.assertEqual(self.post("/order",{"day":"2030-01-07","slot":"lunch","q_meat":"1","q_rice":"1"}).status_code,200)
            self.assertIn("酱香鸡腿",self.client.get("/").get_data(as_text=True))
        with patch("core.now",return_value=clock(hour="12:00")):
            self.role("chef")
            self.assertEqual(self.client.get("/kitchen/use?day=2030-01-07&slot=lunch").status_code,200)
            with core.connect(Path(self.tmp.name)/"meal.db") as conn:
                ids=[str(conn.execute("SELECT id FROM stock_items WHERE name=?",(n,)).fetchone()[0]) for n in ("鸡腿","大米")]
            self.assertEqual(self.post("/kitchen/use",{"day":"2030-01-07","slot":"lunch","op_token":"meal","item":ids,"qty":["1","1"],"category":["meat","rice"],"free_checked":"1"}).status_code,200)
            self.role("employee")
            self.assertIn("本餐已结束",self.client.get("/eat?slot=lunch").get_data(as_text=True))
            self.assertNotIn("申请补餐",self.client.get("/eat?slot=lunch").get_data(as_text=True).split('data-key="dinner"')[0])
            ledger=self.client.get("/ledger").get_data(as_text=True)
            self.assertIn("酱香鸡腿",ledger)
            self.assertIn("11.00",ledger)
            self.assertIn("月底统一计算",ledger)
            self.role("manager")
            self.assertIn("11.00",self.client.get("/manage/daily").get_data(as_text=True))
        with patch("core.now",return_value=clock("2030-02-01")):
            self.assertEqual(self.post("/manage/close",{"month":"2030-01","confirm":"1"}).status_code,200)
            self.role("employee")
            self.assertIn("4011.00",self.client.get("/ledger?month=2030-01").get_data(as_text=True))

    def test_chef_recipe_and_finance_boundary(self):
        with patch("core.now",return_value=clock()):
            self.role("chef")
            purchases=self.client.get("/purchases").get_data(as_text=True)
            self.assertNotIn("设备维修",purchases)
            self.assertNotIn("运营费用",purchases)
            self.assertEqual(self.client.get("/manage/expenses").status_code,403)
            self.assertEqual(self.client.get("/api/costs").status_code,403)
            self.assertEqual(self.post("/purchases",{"action":"expense","op_token":"bad","total":"10"}).status_code,403)
            self.assertEqual(self.client.get("/costs").status_code,403)
            salary=self.client.get("/costs").get_data(as_text=True)
            self.assertNotIn("待核对事项",salary)
            self.assertNotIn("当月费用核算",salary)
            self.assertNotIn("财务尚未核定工资",salary)
            batch=self.client.get("/stock/batch").get_data(as_text=True)
            self.assertIn("面粉",batch)
            self.assertIn("自定义食材",batch)
            with core.connect(Path(self.tmp.name)/"meal.db") as conn:
                ids={n:str(conn.execute("SELECT id FROM stock_items WHERE name=?",(n,)).fetchone()[0]) for n in ("猪肉","面粉")}
            recipe={"op_token":"recipe","name":"猪肉玉米包","unit":"个","output":"20","item":[ids["猪肉"],ids["面粉"],"__custom__"],"qty":["2","3","1"],"raw_name":["","","玉米面"],"raw_unit":["斤","斤","斤"],"buy_qty":["","",""],"buy_amount":["","",""],"action":"recipe"}
            self.assertEqual(self.post("/stock/batch",recipe).status_code,200)
            with core.connect(Path(self.tmp.name)/"meal.db") as conn:
                rid=conn.execute("SELECT id FROM stock_items WHERE name='猪肉玉米包'").fetchone()[0]
                corn=str(conn.execute("SELECT id FROM stock_items WHERE name='玉米面'").fetchone()[0])
                self.assertEqual(conn.execute("SELECT SUM(quantity) FROM stock_items").fetchone()[0],0)
            self.assertIn("玉米面",self.client.get("/stock/batch?recipe="+str(rid)).get_data(as_text=True))
            actual=dict(recipe,op_token="produce",action="produce",item=[ids["猪肉"],ids["面粉"],corn],buy_qty=["4","5","2"],buy_amount=["60","15","8"],remember="1")
            self.assertEqual(self.post("/stock/batch",actual).status_code,200)
            with core.connect(Path(self.tmp.name)/"meal.db") as conn:
                self.assertEqual(conn.execute("SELECT quantity,value FROM stock_items WHERE id=?",(rid,)).fetchone()[:],(20000,4300))
                self.assertEqual(conn.execute("SELECT SUM(value) FROM stock_items").fetchone()[0],8300)
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM receipts").fetchone()[0],1)
            self.assertEqual(self.post("/stock/batch",actual).status_code,400)
            self.role("manager")
            self.assertEqual(self.client.get("/manage/expenses").status_code,200)
            self.assertEqual(self.post("/manage/expenses",{"month":"2030-01","pay_day":"2030-01-02","op_token":"gas","expense_category":"gas","description":"燃气","total":"100.01","months":"2"}).status_code,200)
            with core.connect(Path(self.tmp.name)/"meal.db") as conn:
                ev=conn.execute("SELECT id,receipt FROM stock_events WHERE token='gas'").fetchone()
                self.assertEqual(conn.execute("SELECT SUM(amount) FROM operating_expenses WHERE receipt=?",(ev["receipt"],)).fetchone()[0],10001)
            self.assertEqual(self.post("/manage/expenses",{"month":"2030-01","action":"void","event":ev["id"],"reason":"重复录入"}).status_code,200)
            self.role("chef")
            self.assertEqual(self.client.get("/receipt/"+str(ev["receipt"])).status_code,403)

    def test_production_identity(self):
        app=create_app({"TESTING":True,"DEMO":False,"DATA_DIR":self.tmp.name,"SECRET_KEY":"x"*32,"GATEWAY_KEY":"y"*32})
        client=app.test_client()
        self.assertEqual(client.get("/").status_code,401)
        info={"sub":"staff001","name":"测试员工","roles":[],"aud":"enwan-meal","active":True,"exp":int(time.time())+30}
        raw=base64.urlsafe_b64encode(json.dumps(info).encode()).decode().rstrip("=")
        signature=hmac.new(b"y"*32,raw.encode(),hashlib.sha256).hexdigest()
        headers={"X-Meal-Identity":raw,"X-Meal-Signature":signature}
        self.assertEqual(client.get("/",headers=headers).status_code,200)
        self.assertEqual(client.get("/manage",headers=headers).status_code,403)

if __name__=="__main__":
    unittest.main()
