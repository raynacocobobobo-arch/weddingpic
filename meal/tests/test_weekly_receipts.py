import io
import json
import tempfile
import unittest
import zipfile
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
import core
import weekly_receipts as h
from app import create_app

class WeeklyReceiptTests(unittest.TestCase):
    def test_private_handoff_and_cleanup(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict("os.environ",{"MEAL_RECEIPT_RECIPIENTS":"demo-manager","MEAL_RECEIPT_RECOVERY_DIR":tmp+"/recovery"}):
            folder=Path(tmp)
            app=create_app({"TESTING":True,"DEMO":True,"DATA_DIR":tmp,"SECRET_KEY":"test-secret"})
            client=app.test_client()
            def post(path,data):
                with client.session_transaction() as s: data=dict(data,csrf=s["csrf"])
                return client.post(path,data=data,follow_redirects=True)
            at=lambda t: datetime.fromisoformat(t).replace(tzinfo=core.TZ)
            self.assertEqual(h.cutoff_for(at("2030-01-13T19:59")).isoformat(),"2030-01-13T20:00:00+08:00")
            self.assertEqual(h.cutoff_for(at("2030-01-13T20:00")).isoformat(),"2030-01-20T20:00:00+08:00")
            raw=b"\xff\xd8\xffsynthetic"
            with patch("core.now",return_value=at("2030-01-13T19:59")):
                client.get("/demo/chef",follow_redirects=True)
                form={"action":"purchase","op_token":"one","name":["猪肉"],"unit":["斤"],"qty":["2"],"amount":["50"],"attachment":(io.BytesIO(raw),"proof.jpg")}
                self.assertEqual(post("/purchases",form).status_code,200)
                self.assertEqual(client.get("/manage/receipt-handoff").status_code,403)
                form={"action":"purchase","op_token":"two","name":["面粉"],"unit":["斤"],"qty":["1"],"amount":["5"]}
                self.assertEqual(post("/purchases",form).status_code,200)
            with core.connect(folder/"meal.db") as c:
                r=c.execute("SELECT * FROM weekly_receipts WHERE name IS NOT NULL").fetchone()
                name=r["name"]; rid=r["receipt"]
                self.assertEqual(c.execute("SELECT COUNT(*) FROM weekly_receipts").fetchone()[0],2)
            primary,recovery=h.roots(folder)
            self.assertEqual((primary/name).read_bytes(),raw)
            self.assertEqual((recovery/name).read_bytes(),raw)
            h.run(folder,now=at("2030-01-13T19:59"))
            with core.connect(folder/"meal.db") as c:
                self.assertEqual(c.execute("SELECT COUNT(*) FROM weekly_batches").fetchone()[0],0)
            messages=[]
            def fail(payload):
                messages.append(payload);return False
            h.run(folder,fail,at("2030-01-13T20:00"))
            self.assertTrue((primary/name).exists())
            def success(payload):
                messages.append(payload);return True
            h.run(folder,success,at("2030-01-13T20:01"))
            h.run(folder,success,at("2030-01-13T20:02"))
            self.assertEqual(len(messages),2)
            self.assertEqual(messages[0]["key"],messages[1]["key"])
            self.assertEqual(messages[0]["person"],"demo-manager")
            with core.connect(folder/"meal.db") as c:
                b=c.execute("SELECT * FROM weekly_batches").fetchone()
                self.assertEqual(json.loads(b["summary"])["total"],5500)
                self.assertEqual(c.execute("SELECT COUNT(*) FROM weekly_batches").fetchone()[0],1)
                bid=b["id"]
            client.get("/demo/manager",follow_redirects=True)
            self.assertEqual(post("/manage/receipt-handoff/"+bid+"/ack",{"saved":"1"}).status_code,400)
            with patch.dict("os.environ",{"MEAL_RECEIPT_RECIPIENTS":"someone-else"}):
                self.assertEqual(client.get("/manage/receipt-handoff/"+bid+"/1").status_code,403)
            response=client.get("/manage/receipt-handoff/"+bid+"/1")
            self.assertEqual(response.status_code,200)
            with zipfile.ZipFile(io.BytesIO(response.data)) as z:
                images=[n for n in z.namelist() if n.endswith(".jpg")]
                self.assertEqual(len(images),1)
                self.assertTrue(images[0].startswith("2030-01-13/"))
                self.assertEqual(z.read(images[0]),raw)
                self.assertIn("采购及费用明细.csv",z.namelist())
            # Existing legacy attachments are outside the managed pending directory.
            old=folder/"uploads"/"old.jpg";old.write_bytes(raw)
            self.assertEqual(post("/manage/receipt-handoff/"+bid+"/ack",{"saved":"1"}).status_code,200)
            self.assertFalse((primary/name).exists())
            self.assertFalse((recovery/name).exists())
            self.assertTrue(old.exists())
            with core.connect(folder/"meal.db") as c:
                r=c.execute("SELECT * FROM receipts WHERE id=?",(rid,)).fetchone()
                self.assertEqual(r["amount"],5000)
                self.assertIsNone(r["attachment"])
                self.assertEqual(c.execute("SELECT purge FROM weekly_receipts WHERE receipt=?",(rid,)).fetchone()[0],"purged")
                self.assertTrue(c.execute("SELECT ack_at FROM weekly_batches").fetchone()[0])
            self.assertEqual(client.get("/manage/receipt-handoff/"+bid+"/1").status_code,400)
