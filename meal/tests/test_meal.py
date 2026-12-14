import base64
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
from app import create_app

def clock(day="2030-01-07",hour="08:00"):
    return datetime.fromisoformat(day+"T"+hour).replace(tzinfo=core.TZ)

class CoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.db=core.connect(Path(self.tmp.name)/"test.db")
        core.initialize(self.db)
        self.db.executemany("INSERT INTO people VALUES(?,?)",[("a","A"),("b","B"),("m","M")])
        self.db.execute("INSERT INTO settings VALUES('salary:2030-01','100')")
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(self.db.close)

    def test_allocation_exact(self):
        v,left=core.allocate(100,{"a":1,"b":1,"c":1})
        self.assertEqual((sum(v.values()),left),(100,0))
        self.assertEqual(v,{"a":34,"b":33,"c":33})
        self.assertEqual(core.allocate(500,{}),({},500))

    def test_validation(self):
        self.assertEqual(core.cents("12.34"),1234)
        self.assertEqual(core.half_units("1.5"),3)
        for bad in ["NaN","-1","1.001","1e999","Infinity"]:
            with self.assertRaises(ValueError): core.cents(bad)
        for bad in ["0.3","-1","NaN","31"]:
            with self.assertRaises(ValueError): core.half_units(bad)

    def test_menu_order_close(self):
        with patch("core.now",return_value=clock()):
            core.save_menu(self.db,"2030-01-07","lunch",{"meat":"鸡腿","rice":"米饭"},False,True,"m")
            with self.assertRaises(ValueError):
                core.order(self.db,"a","2030-01-07","lunch",{"meat":2},False,"a")
            core.publish_week(self.db,"2030-01-07","m")
            self.assertEqual(core.order(self.db,"a","2030-01-07","lunch",{"meat":1,"rice":2},False,"a"),"booked")
            core.order(self.db,"b","2030-01-07","lunch",{"meat":2},True,"b")
            with self.assertRaises(ValueError):
                core.save_menu(self.db,"2030-01-07","lunch",{"meat":"牛肉"},False,False,"m")
            self.db.execute("INSERT INTO costs(day,slot,category,amount) VALUES(?,?,?,?)",("2030-01-07","lunch","meat",100))
            p=core.preview(self.db,"2030-01")
            self.assertEqual(p["issues"],[])
            self.assertEqual(p["total"],400)
            self.assertEqual(sum(x["common"] for x in p["rows"]),100)
            self.assertEqual(len(p["rows"]),2)
            with self.assertRaises(ValueError): core.close_month(self.db,"2030-01","m")
        with patch("core.now",return_value=clock("2030-02-01")):
            p=core.close_month(self.db,"2030-01","m")
            self.assertEqual(p["total"],400)
            with self.assertRaises(ValueError): core.cancel(self.db,"a","2030-01-07","lunch","m",True)
            with self.assertRaises(ValueError): core.close_month(self.db,"2030-01","m")
            with self.assertRaises(ValueError): core.mark_paid(self.db,"2030-01","a","a",True)
            core.mark_paid(self.db,"2030-01","a","m",True)
            core.mark_paid(self.db,"2030-01","a","m",True)
            self.assertEqual(self.db.execute("SELECT COUNT(*) FROM audit WHERE action='bill.paid'").fetchone()[0],1)

    def test_midweek_launch_and_reopen(self):
        with patch("core.now",return_value=clock("2030-01-09")):
            self.db.execute("UPDATE settings SET value='2030-01-09' WHERE key='go_live'")
            core.save_menu(self.db,"2030-01-09","lunch",{"meat":"鸡腿"},False,True,"m")
            core.publish_week(self.db,"2030-01-07","m")
            core.order(self.db,"a","2030-01-09","lunch",{"meat":2},False,"a")
            core.save_menu(self.db,"2030-01-09","lunch",{"meat":"牛肉"},False,False,"m")
            self.db.execute("INSERT INTO costs(day,slot,category,amount) VALUES(?,?,?,?)",("2030-01-09","lunch","meat",100))
        with patch("core.now",return_value=clock("2030-02-01")):
            core.close_month(self.db,"2030-01","m")
            core.reopen_month(self.db,"2030-01","m","更正采购")
            self.assertEqual(self.db.execute("SELECT COUNT(*) FROM closing_history").fetchone()[0],1)
            core.close_month(self.db,"2030-01","m")
            core.mark_paid(self.db,"2030-01","a","m",True)
            with self.assertRaises(ValueError):
                core.reopen_month(self.db,"2030-01","m","已收款")

    def test_cost_breakdown_and_single_manager_payment(self):
        with patch("core.now",return_value=clock()):
            core.save_menu(self.db,"2030-01-07","lunch",{"meat":"鸡腿","rice":"米饭"},False,False,"m")
            core.publish_week(self.db,"2030-01-07","m")
            core.order(self.db,"a","2030-01-07","lunch",{"meat":2,"rice":2},False,"a")
            for slot,category,amount in [("lunch","meat",400),("monthly","record",150),("monthly","condiment",20),("monthly","gas",30),("monthly","equipment",40),("monthly","common",10)]:
                self.db.execute("INSERT INTO costs(day,slot,category,amount) VALUES(?,?,?,?)",("2030-01-07",slot,category,amount))
            p=core.preview(self.db,"2030-01")
            self.assertEqual(p["issues"],[])
            x=p["costs"]
            self.assertEqual(x["common_parts"],{"condiment":20,"gas":30,"equipment":40,"other":10})
            self.assertEqual(x["common"],200)
            self.assertEqual(x["actual_cost"],750)
            self.assertEqual(x["charge"],800)
            self.assertEqual(x["difference"],50)
        with patch("core.now",return_value=clock("2030-02-01")):
            core.close_month(self.db,"2030-01","m")
            with self.assertRaises(ValueError): core.mark_paid(self.db,"2030-01","a","a",True)
            core.mark_paid(self.db,"2030-01","a","a",True,"银行到账记录")
            self.assertEqual(self.db.execute("SELECT paid FROM bills WHERE person='a'").fetchone()[0],1)
            self.assertIn("本人确认",self.db.execute("SELECT detail FROM audit WHERE action='bill.paid'").fetchone()[0])

    def test_late_pending(self):
        with patch("core.now",return_value=clock()):
            core.save_menu(self.db,"2030-01-07","lunch",{"meat":"鸡腿"},False,False,"m")
            core.publish_week(self.db,"2030-01-07","m")
        with patch("core.now",return_value=clock(hour="10:00")):
            self.assertEqual(core.order(self.db,"a","2030-01-07","lunch",{"meat":2},False,"a"),"pending")
            oid=self.db.execute("SELECT id FROM orders").fetchone()[0]
            self.assertEqual(core.preview(self.db,"2030-01")["rows"],[])
            core.approve(self.db,oid,"m",True)
            with self.assertRaises(ValueError): core.cancel(self.db,"a","2030-01-07","lunch","a")
            core.cancel(self.db,"a","2030-01-07","lunch","m",True)

    def test_zero_cost_and_no_consumers(self):
        with patch("core.now",return_value=clock()):
            core.save_menu(self.db,"2030-01-07","lunch",{"meat":"鸡腿"},False,False,"m")
            core.publish_week(self.db,"2030-01-07","m")
            core.order(self.db,"a","2030-01-07","lunch",{"meat":2},False,"a")
            with patch("core.now",return_value=clock(hour="11:00")):
                self.assertTrue(core.preview(self.db,"2030-01")["issues"])
            self.db.execute("INSERT INTO costs(day,slot,category,amount,note) VALUES(?,?,?,?,?)",("2030-01-07","lunch","meat",0,"赠送"))
            self.assertEqual(core.preview(self.db,"2030-01")["issues"],[])
            self.db.execute("INSERT INTO costs(day,slot,category,amount) VALUES(?,?,?,?)",("2030-01-07","dinner","veg",100))
            self.assertTrue(core.preview(self.db,"2030-01")["issues"])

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

    def test_roles_and_pages(self):
        self.role("employee")
        for p in ("/","/menus","/ledger","/feedback"):
            self.assertEqual(self.client.get(p).status_code,200,p)
        for p in ("/manage","/kitchen","/purchases","/feedback/inbox","/manage/audit"):
            self.assertEqual(self.client.get(p).status_code,403,p)
        self.assertEqual(self.client.post("/feedback",data={"body":"test"}).status_code,403)
        self.assertEqual(self.post("/feedback",{"body":"清淡一点","anonymous":"1"}).status_code,200)
        self.role("chef")
        for p in ("/kitchen","/kitchen/menus","/purchases","/feedback/inbox","/costs","/api/costs"):
            self.assertEqual(self.client.get(p).status_code,200,p)
        self.assertIn("匿名员工",self.client.get("/feedback/inbox").get_data(as_text=True))
        self.role("finance")
        for p in ("/eat","/ledger","/manage","/purchases","/costs"):
            self.assertEqual(self.client.get(p).status_code,200,p)
        self.assertEqual(self.client.get("/manage/audit").status_code,200)
        self.role("manager")
        self.assertEqual(self.client.get("/manage/audit").status_code,200)

    def test_workspace_calendar_and_salary(self):
        with patch("core.now",return_value=clock()):
            self.role("chef")
            self.assertTrue(self.client.get("/").location.endswith("/kitchen"))
            page=self.client.get("/kitchen/menus").get_data(as_text=True)
            self.assertEqual(page.count('class="cal-day '),21)
            self.assertEqual(self.post("/costs/salary",{"month":"2030-01","amount":"4000"}).status_code,403)
            self.assertFalse(self.client.get("/api/costs?month=2030-01").json["costs"]["salary_confirmed"])
            self.role("finance")
            self.assertEqual(self.client.get("/").status_code,200)
            self.assertIn("管理后台",self.client.get("/").get_data(as_text=True))
            self.assertEqual(self.post("/costs/salary",{"month":"2030-01","amount":"4000"}).status_code,200)
            manager=self.client.get("/api/costs?month=2030-01").json
            self.assertEqual(manager["costs"]["salary"],400000)
            self.role("chef")
            self.assertEqual(self.client.get("/api/costs?month=2030-01").json,manager)
            self.assertEqual(self.post("/costs/salary/ack",{"month":"2030-01","expected":"400000","state":"accepted"}).status_code,200)
            self.assertEqual(self.client.get("/api/costs?month=2030-01").json["costs"]["salary_state"],"accepted")
            self.role("employee")
            self.assertEqual(self.client.get("/menus").get_data(as_text=True).count('class="cal-day '),21)
            self.assertEqual(self.client.get("/api/costs").status_code,403)
            self.assertEqual(self.post("/costs/salary",{"month":"2030-01","amount":"1"}).status_code,403)

    def test_web_order_flow(self):
        with patch("core.now",return_value=clock()):
            self.role("chef")
            form={"week":"2030-01-07","day":"2030-01-07","slot":"lunch"}
            self.assertEqual(self.post("/kitchen/menus",dict(form,action="save",meat="自定义鸡肉",rice="米饭",save_common="1")).status_code,200)
            self.assertEqual(self.post("/kitchen/menus",dict(form,action="publish")).status_code,200)
            self.role("employee")
            self.assertIn("自定义鸡肉",self.client.get("/").get_data(as_text=True))
            self.assertEqual(self.post("/order",{"day":"2030-01-07","slot":"lunch","q_meat":"1","q_rice":"1"}).status_code,200)
            self.role("chef")
            self.assertIn("演示员工",self.client.get("/kitchen").get_data(as_text=True))
            self.assertEqual(self.post("/purchases",{"action":"new","purchase_day":"2030-01-07","total":"12","description":"鸡肉","cost_day":"2030-01-07","slot":"lunch","category":"meat","cost_amount":"10","extra1_cost_day":"2030-01-07","extra1_slot":"lunch","extra1_category":"record","extra1_cost_amount":"2"}).status_code,200)
            self.role("employee")
            self.assertIn("自定义鸡肉",self.client.get("/ledger").get_data(as_text=True))

    def test_picker_trace_and_future_booking(self):
        with patch("core.now",return_value=clock()):
            self.role("chef")
            form={"week":"2030-01-07","day":"2030-01-08","slot":"lunch","action":"save","picker":"1","pick_meat":"__custom__","custom_meat":"酱香鸡腿","pick_veg":"","staple_1":"rice|米饭","staple_2":"bun|__custom__","staple_custom_2":"奶香馒头","save_common":"1"}
            self.assertEqual(self.post("/kitchen/menus",form).status_code,200)
            self.assertIn("酱香鸡腿",self.client.get("/kitchen/menus?day=2030-01-08").get_data(as_text=True))
            self.assertEqual(self.post("/kitchen/menus",{"week":"2030-01-07","day":"2030-01-08","slot":"lunch","action":"publish"}).status_code,200)
            self.role("employee")
            self.assertEqual(self.post("/order",{"day":"2030-01-08","slot":"lunch","q_meat":"1","q_rice":"1","q_bun":"1"}).status_code,200)
            self.role("manager")
            future=self.client.get("/manage?month=2030-01").get_data(as_text=True)
            self.assertIn("1 笔未来订餐",future)
            self.assertNotIn("缺少成本：2030-01-08",future)
            self.assertEqual(self.post("/costs/salary",{"month":"2030-01","amount":"4000"}).status_code,200)
        with patch("core.now",return_value=clock("2030-01-08","11:00")):
            self.role("chef")
            self.assertEqual(self.post("/purchases",{"action":"new","purchase_day":"2030-01-08","total":"10","description":"鸡腿","cost_day":"2030-01-08","slot":"lunch","category":"meat","cost_amount":"10"}).status_code,200)
            self.role("employee")
            ledger=self.client.get("/ledger?month=2030-01").get_data(as_text=True)
            self.assertIn("总成本 ¥10.00",ledger)
            self.assertIn("全员计费菜品份数",ledger)
            self.assertIn("酱香鸡腿",ledger)

    def test_production_identity(self):
        app=create_app({"TESTING":True,"DEMO":False,"DATA_DIR":self.tmp.name,
                        "SECRET_KEY":"x"*32,"GATEWAY_KEY":"y"*32})
        client=app.test_client()
        self.assertEqual(client.get("/").status_code,401)
        self.assertEqual(client.get("/demo/manager").status_code,401)
        info={"sub":"staff001","name":"测试员工","roles":[],"aud":"enwan-meal","active":True,"exp":int(time.time())+30}
        raw=base64.urlsafe_b64encode(json.dumps(info).encode()).decode().rstrip("=")
        signature=hmac.new(b"y"*32,raw.encode(),hashlib.sha256).hexdigest()
        headers={"X-Meal-Identity":raw,"X-Meal-Signature":signature}
        self.assertEqual(client.get("/",headers=headers).status_code,200)
        self.assertEqual(client.get("/manage",headers=headers).status_code,403)
        self.assertEqual(client.get("/",headers={"X-Meal-Identity":raw,"X-Meal-Signature":"0"*64}).status_code,401)

if __name__=="__main__":
    unittest.main()
