import json,sqlite3,tempfile,unittest
from pathlib import Path
import legacy

class LegacyTests(unittest.TestCase):
    def test_history_scope_and_original_bills(self):
        with tempfile.TemporaryDirectory() as tmp:
            d=Path(tmp)/"legacy";d.mkdir()
            (d/"identity_map.json").write_text(json.dumps({"1":"staff-a","2":"staff-b"}))
            with sqlite3.connect(d/"history.db") as c:
                c.executescript("""
                CREATE TABLE employees(id INTEGER,name TEXT);
                INSERT INTO employees VALUES(1,'A'),(2,'B');
                CREATE TABLE meal_orders(id INTEGER,emp_id INTEGER,meal_date TEXT);
                INSERT INTO meal_orders VALUES(1,1,'2026-10-01'),(2,2,'2026-10-02');
                CREATE TABLE meal_marks(id INTEGER,emp_id INTEGER,meal_date TEXT);
                CREATE TABLE payments(id INTEGER,emp_id INTEGER,pay_date TEXT,photo TEXT);
                INSERT INTO payments VALUES(1,1,'2026-10-01','20261001/a.jpg'),(2,2,'2026-10-02','20261002/b.jpg');
                CREATE TABLE purchases(id INTEGER,purchase_date TEXT,photo TEXT);
                INSERT INTO purchases VALUES(1,'2026-10-01','20261001/p.jpg');
                CREATE TABLE leftovers(id INTEGER,record_date TEXT,photo TEXT);
                CREATE TABLE special_pools(id INTEGER,pool_date TEXT,photo TEXT);
                CREATE TABLE egg_usage(id INTEGER,usage_date TEXT);
                CREATE TABLE menus(id INTEGER,week_start TEXT,weekday INTEGER,meal_slot TEXT);
                CREATE TABLE month_closings(month TEXT,payload TEXT);
                """)
                c.execute("INSERT INTO month_closings VALUES(?,?)",("2026-10",json.dumps({"grand_total":300,"rows":[{"emp_id":1,"total":100},{"emp_id":2,"total":200}]})))
            a=legacy.history(tmp,"2026-10","staff-a",False)
            self.assertEqual([r["total"] for r in a["bills"]],[100])
            self.assertEqual(len(a["orders"]),1)
            self.assertEqual(len(a["payments"]),1)
            self.assertEqual(a["purchases"],[])
            self.assertTrue(legacy.history(tmp,"2026-10","unknown",False)["unmapped"])
            m=legacy.history(tmp,"2026-10","manager",True)
            self.assertEqual(m["total"],300)
            self.assertEqual(len(m["bills"]),2)
            self.assertEqual(len(m["purchases"]),1)
            self.assertTrue(legacy.photo_allowed(tmp,"20261001/a.jpg","staff-a",False))
            self.assertFalse(legacy.photo_allowed(tmp,"20261002/b.jpg","staff-a",False))
            self.assertFalse(legacy.photo_allowed(tmp,"20261001/p.jpg","staff-a",False))
            self.assertTrue(legacy.photo_allowed(tmp,"20261001/p.jpg","manager",True))
            self.assertFalse(legacy.photo_allowed(tmp,"../history.db","manager",True))
            with legacy.connect(tmp) as c:
                with self.assertRaises(sqlite3.OperationalError): c.execute("DELETE FROM employees")
            (d/"identity_map.json").write_text(json.dumps({"1":"staff-a","2":"staff-a"}))
            with self.assertRaises(ValueError): legacy.mapped_id(tmp,"staff-a")
