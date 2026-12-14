"""Private, read-only legacy history. No historical records enter live billing."""
import json
import sqlite3
from pathlib import Path
from contextlib import closing
import re

def available(folder):
    return (Path(folder)/"legacy"/"history.db").is_file()

def connect(folder):
    p=(Path(folder)/"legacy"/"history.db").resolve()
    if not p.is_file(): raise FileNotFoundError("历史数据尚未导入")
    c=sqlite3.connect(p.as_uri()+"?mode=ro",uri=True)
    c.row_factory=sqlite3.Row
    c.execute("PRAGMA query_only=ON")
    return c

def mapped_id(folder,uid):
    p=Path(folder)/"legacy"/"identity_map.json"
    if not p.is_file(): return None
    data=json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(data,dict): raise ValueError("历史身份映射文件格式错误")
    if any(not str(k).isdigit() or not isinstance(v,str) or (v and not re.fullmatch(r"[A-Za-z0-9_.:@-]{1,100}",v)) for k,v in data.items()):
        raise ValueError("历史身份映射格式错误")
    values=[v for v in data.values() if v]
    if len(values)!=len(set(values)): raise ValueError("历史身份映射重复，请财务核对")
    return next((int(k) for k,v in data.items() if v==uid),None)

def history(folder,month,uid,manager):
    emp=None if manager else mapped_id(folder,uid)
    with closing(connect(folder)) as db:
        names={r["id"]:r["name"] for r in db.execute("SELECT id,name FROM employees")}
        months=sorted({r[0] for r in db.execute("SELECT DISTINCT substr(meal_date,1,7) FROM meal_orders UNION SELECT month FROM month_closings UNION SELECT DISTINCT substr(pay_date,1,7) FROM payments UNION SELECT DISTINCT substr(purchase_date,1,7) FROM purchases")},reverse=True)
        if not manager and emp not in names: return dict(months=months,unmapped=True,settled=False,bills=[],orders=[],payments=[],purchases=[],menus=[],leftovers=[],special=[],eggs=[],marks=[])
        def records(table,day,person=None):
            sql=f"SELECT * FROM {table} WHERE substr({day},1,7)=?"
            args=[month]
            if not manager and person:
                sql+=f" AND {person}=?";args.append(emp)
            return [dict(r) for r in db.execute(sql+f" ORDER BY {day} DESC,id DESC",args)]
        closing_row=db.execute("SELECT payload FROM month_closings WHERE month=?",(month,)).fetchone()
        payload=json.loads(closing_row["payload"]) if closing_row else None
        bills=[r for r in (payload["rows"] if payload else []) if manager or r["emp_id"]==emp]
        orders=records("meal_orders","meal_date","emp_id")
        payments=records("payments","pay_date","emp_id")
        marks=records("meal_marks","meal_date","emp_id")
        purchases=records("purchases","purchase_date") if manager else []
        menus=[dict(r) for r in db.execute("""SELECT *,date(week_start,printf('+%d days',weekday-1)) day FROM menus
            WHERE substr(date(week_start,printf('+%d days',weekday-1)),1,7)=? ORDER BY day DESC,meal_slot""",(month,))] if manager else []
        leftovers=records("leftovers","record_date") if manager else []
        special=records("special_pools","pool_date") if manager else []
        eggs=records("egg_usage","usage_date") if manager else []
        return dict(months=months,unmapped=False,settled=bool(payload),bills=bills,orders=orders,payments=payments,purchases=purchases,menus=menus,leftovers=leftovers,special=special,eggs=eggs,marks=marks,names=names,
                    total=payload["grand_total"] if payload and manager else None)

def photo_allowed(folder,path,uid,manager):
    if not re.fullmatch(r"[0-9]{8}/[A-Za-z0-9_.-]+\.(?:jpg|jpeg|png|webp)",path,re.I): return False
    emp=None if manager else mapped_id(folder,uid)
    if not manager and emp is None: return False
    with closing(connect(folder)) as db:
        for table in (("purchases","payments","leftovers","special_pools") if manager else ("payments",)):
            sql=f"SELECT photo FROM {table}";args=()
            if not manager: sql+=" WHERE emp_id=?";args=(emp,)
            if any(path in [v.strip() for v in (r[0] or "").split(";")] for r in db.execute(sql,args)):return True
    return False
