"""Enwan meal V2: independent SQLite business rules; money is integer cents."""
import sqlite3
import json
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Shanghai")
# key: label, unit, fixed unit cents (None=actual cost), common-cost weight
CATS = {
    "meat": ("荤菜", "份", None, True),
    "veg": ("素菜", "份", None, True),
    "special": ("改善伙食", "份", None, True),
    "noodle": ("面食", "份", None, True),
    "rice": ("米饭", "碗", 200, False),
    "bun": ("馒头/花卷", "个", 50, False),
    "bread": ("大饼", "角", 100, False),
    "dumpling": ("饺子", "个", None, False),
    "bao": ("包子", "个", None, False),
    "soup": ("汤品", "份", None, False),
    "other": ("其他", "份", None, True),
}
SLOTS = {"lunch": "午餐", "dinner": "晚餐"}
SEED = {
    "meat": ["红烧鸡腿", "宫保鸡丁", "土豆炖牛肉", "红烧肉", "糖醋排骨"],
    "veg": ["清炒白菜", "酸辣土豆丝", "蒜蓉西兰花", "清炒时蔬"],
    "rice": ["米饭"], "bun": ["馒头", "花卷"], "bread": ["大饼"],
    "noodle": ["炸酱面", "家常炒面"], "bao": ["鲜肉包子"],
    "dumpling": ["鲜肉水饺"], "soup": ["紫菜蛋花汤", "小米粥"],
}
SCHEMA = """
CREATE TABLE IF NOT EXISTS people(id TEXT PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS dishes(category TEXT NOT NULL,name TEXT NOT NULL,
 PRIMARY KEY(category,name));
CREATE TABLE IF NOT EXISTS menus(day TEXT NOT NULL,slot TEXT NOT NULL,
 items TEXT NOT NULL, published INTEGER NOT NULL DEFAULT 0, closed INTEGER NOT NULL DEFAULT 0,
 PRIMARY KEY(day,slot));
CREATE TABLE IF NOT EXISTS orders(id INTEGER PRIMARY KEY, person TEXT NOT NULL REFERENCES people(id),
 day TEXT NOT NULL,slot TEXT NOT NULL,items TEXT NOT NULL,takeaway INTEGER NOT NULL DEFAULT 0,
 state TEXT NOT NULL CHECK(state IN ('booked','pending','cancelled')),
 updated TEXT NOT NULL, UNIQUE(person,day,slot));
CREATE TABLE IF NOT EXISTS preferences(person TEXT PRIMARY KEY REFERENCES people(id),items TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS receipts(id INTEGER PRIMARY KEY, day TEXT NOT NULL,
 amount INTEGER NOT NULL CHECK(amount>0), description TEXT NOT NULL,
 attachment TEXT, actor TEXT NOT NULL, created TEXT NOT NULL, void INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS costs(id INTEGER PRIMARY KEY, receipt INTEGER REFERENCES receipts(id),
 day TEXT NOT NULL,slot TEXT NOT NULL,category TEXT NOT NULL,
 amount INTEGER NOT NULL CHECK(amount>=0), note TEXT NOT NULL DEFAULT '',
 void INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS closings(month TEXT PRIMARY KEY,payload TEXT NOT NULL,
 actor TEXT NOT NULL,created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS bills(month TEXT NOT NULL REFERENCES closings(month),
 person TEXT NOT NULL REFERENCES people(id),name TEXT NOT NULL,food INTEGER NOT NULL,
 common INTEGER NOT NULL,total INTEGER NOT NULL,details TEXT NOT NULL,
 paid INTEGER NOT NULL DEFAULT 0,paid_by TEXT,paid_at TEXT,
 PRIMARY KEY(month,person));
CREATE TABLE IF NOT EXISTS feedback(id INTEGER PRIMARY KEY, person TEXT NOT NULL REFERENCES people(id),
 anonymous INTEGER NOT NULL, tags TEXT NOT NULL,body TEXT NOT NULL,created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS salary_ack(month TEXT PRIMARY KEY,amount INTEGER NOT NULL,actor TEXT NOT NULL,state TEXT NOT NULL,note TEXT NOT NULL,updated TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS salary_requests(month TEXT PRIMARY KEY,amount INTEGER NOT NULL CHECK(amount>=0),actor TEXT NOT NULL,updated TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS closing_history(id INTEGER PRIMARY KEY,month TEXT NOT NULL,payload TEXT NOT NULL,actor TEXT NOT NULL,reason TEXT NOT NULL,created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY,actor TEXT NOT NULL,action TEXT NOT NULL,
 detail TEXT NOT NULL,created TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS order_day ON orders(day,slot,state);
CREATE INDEX IF NOT EXISTS cost_day ON costs(day,slot,category);
"""
DEFAULTS = {"lunch_cutoff":"10:00","dinner_cutoff":"15:00","salary_cents":"400000",
            "rice_cents":"200","bun_cents":"50","bread_cents":"100","go_live":""}

def now():
    return datetime.now(TZ)

def today():
    return now().date().isoformat()

def stamp():
    return now().isoformat(timespec="seconds")

def dump(value):
    return json.dumps(value,ensure_ascii=False,separators=(",",":"))

def connect(path):
    db=sqlite3.connect(path, timeout=15)
    db.row_factory=sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA busy_timeout=15000")
    return db

def initialize(db):
    db.execute("PRAGMA journal_mode=WAL")
    db.executescript(SCHEMA)
    db.executemany("INSERT OR IGNORE INTO settings VALUES (?,?)",DEFAULTS.items())
    if not db.execute("SELECT 1 FROM settings WHERE key='v23_salary_default'").fetchone():
        db.execute("UPDATE settings SET value='400000' WHERE key='salary_cents' AND value='0'")
        db.execute("INSERT OR IGNORE INTO settings VALUES('v23_salary_default','1')")
    if not db.execute("SELECT 1 FROM settings WHERE key='dishes_seeded'").fetchone():
        db.executemany("INSERT OR IGNORE INTO dishes VALUES (?,?)",[(k,n) for k,ns in SEED.items() for n in ns])
        db.execute("INSERT OR IGNORE INTO settings VALUES('dishes_seeded','1')")
    import inventory
    inventory.initialize(db)
    db.commit()

def setting(db,key):
    return db.execute("SELECT value FROM settings WHERE key=?",(key,)).fetchone()[0]

def valid_day(s):
    try:
        if date.fromisoformat(s).isoformat()!=s: raise ValueError()
    except (ValueError,TypeError):
        raise ValueError("日期格式错误")
    return s

def valid_month(s):
    if not isinstance(s,str) or len(s)!=7: raise ValueError("月份格式错误")
    valid_day(s+"-01")
    return s

def month_days(month):
    a=date.fromisoformat(valid_month(month)+"-01")
    b=(a.replace(day=28)+timedelta(days=4)).replace(day=1)
    return a.isoformat(),b.isoformat()

def cents(s):
    try:
        d=Decimal(str(s))
        if not d.is_finite() or d<0 or d>1000000 or d!=d.quantize(Decimal(".01")):
            raise ValueError()
        return int(d*100)
    except (InvalidOperation,ValueError):
        raise ValueError("请输入0至100万元、最多两位小数的金额")

def half_units(s):
    try:
        d=Decimal(str(s))
        if not d.is_finite() or d<0 or d>30 or d*2!=(d*2).to_integral_value():
            raise ValueError()
        return int(d*2)
    except (InvalidOperation,ValueError):
        raise ValueError("餐量必须为0至30之间的整数或半份")

def money(n):
    return format(Decimal(n)/100,".2f")

def quantity(n):
    return format(Decimal(n)/2,"g")

def check_open(db,day):
    valid_day(day)
    live=setting(db,"go_live")
    if live and day<live: raise ValueError("早于新版启用日期")
    if db.execute("SELECT 1 FROM closings WHERE month=?",(day[:7],)).fetchone():
        raise ValueError("该月已经结算锁定")

def cutoff(db,day,slot):
    if slot not in SLOTS: raise ValueError("餐次错误")
    return datetime.fromisoformat(day+"T"+setting(db,slot+"_cutoff")).replace(tzinfo=TZ)

def record(db,actor,action,detail):
    db.execute("INSERT INTO audit(actor,action,detail,created) VALUES(?,?,?,?)",
               (actor,action,str(detail),stamp()))

def get_menu(db,day,slot):
    r=db.execute("SELECT * FROM menus WHERE day=? AND slot=?",(day,slot)).fetchone()
    return dict(r,items=json.loads(r["items"])) if r else None

def save_menu(db,day,slot,items,closed,save_common,actor):
    check_open(db,day)
    if slot not in SLOTS: raise ValueError("餐次错误")
    if day<today(): raise ValueError("不能更改历史菜单")
    if now()>=cutoff(db,day,slot): raise ValueError("订餐已截止，不能修改菜单")
    cleaned={k:v.strip() for k,v in items.items() if k in CATS and v.strip()}
    if any(len(x)>160 for x in cleaned.values()): raise ValueError("菜名过长")
    old=get_menu(db,day,slot)
    booked=db.execute("SELECT items FROM orders WHERE day=? AND slot=? AND state IN ('booked','pending')",(day,slot)).fetchall()
    if booked:
        if closed: raise ValueError("已有订单，请先处理取消后再停餐")
        for order in booked:
            if set(json.loads(order["items"]))-set(cleaned):
                raise ValueError("已有员工订购该类别，不能删除")
        # Existing order quantities and original dish labels remain snapshots.
        # Same-category name changes are allowed before cutoff; show a notice to booked employees.
    if not cleaned and not closed: raise ValueError("请至少填写一道菜，或设置停餐")
    db.execute("""INSERT INTO menus VALUES(?,?,?,?,?)
        ON CONFLICT(day,slot) DO UPDATE SET items=excluded.items,closed=excluded.closed,
        published=excluded.published""",(day,slot,dump(cleaned),int(bool(old and old["published"])),int(closed)))
    if save_common:
        for k,v in cleaned.items():
            for name in v.replace("、","/").replace("，","/").split("/"):
                if name.strip(): db.execute("INSERT OR IGNORE INTO dishes VALUES(?,?)",(k,name.strip()))
    record(db,actor,"menu.save",day+" "+slot)

def save_menu_item(db,day,slot,category,name,actor,previous=None,stop=None):
    check_open(db,day)
    if slot not in SLOTS or day<today() or now()>=cutoff(db,day,slot): raise ValueError("该餐已截止，不能修改菜单")
    if db.execute("SELECT 1 FROM meal_actual WHERE day=? AND slot=?",(day,slot)).fetchone(): raise ValueError("该餐已核算")
    old=get_menu(db,day,slot)
    items=dict(old["items"]) if old else {}
    if stop is not None:
        if stop:
            save_menu(db,day,slot,{},True,False,actor)
            db.execute("UPDATE menus SET published=1 WHERE day=? AND slot=?",(day,slot))
        elif old and old["closed"]:
            db.execute("DELETE FROM menus WHERE day=? AND slot=?",(day,slot))
        record(db,actor,"menu.stop",day+" "+slot+" "+str(stop))
        return
    if old and old["closed"]: raise ValueError("请先取消停餐")
    if category not in CATS or (previous and previous not in CATS): raise ValueError("菜品类别错误")
    name=name.strip()
    if previous and previous!=category:
        if category in items: raise ValueError("该主食类别已安排，请直接修改该项")
        items.pop(previous,None)
    if name: items[category]=name
    else: items.pop(category,None)
    if not items:
        if db.execute("SELECT 1 FROM orders WHERE day=? AND slot=? AND state IN ('booked','pending')",(day,slot)).fetchone(): raise ValueError("已有订餐，不能清空菜单")
        db.execute("DELETE FROM menus WHERE day=? AND slot=?",(day,slot))
        record(db,actor,"menu.clear",day+" "+slot)
        return
    save_menu(db,day,slot,items,False,False,actor)
    if name: db.execute("INSERT OR IGNORE INTO dishes VALUES(?,?)",(category,name))
    db.execute("UPDATE menus SET published=1 WHERE day=? AND slot=?",(day,slot))
    record(db,actor,"menu.item",day+" "+slot+" "+category+" "+name)

def publish_week(db,start,actor):
    valid_day(start)
    end=(date.fromisoformat(start)+timedelta(days=7)).isoformat()
    rs=db.execute("SELECT * FROM menus WHERE day>=? AND day<? AND day>=?",(start,end,today())).fetchall()
    live=setting(db,"go_live")
    ready=[r for r in rs if (not live or r["day"]>=live) and now()<cutoff(db,r["day"],r["slot"])]
    if not ready: raise ValueError("本周尚无可发布菜单")
    for r in ready:
        check_open(db,r["day"])
        db.execute("UPDATE menus SET published=1 WHERE day=? AND slot=?",(r["day"],r["slot"]))
    record(db,actor,"menu.publish",start)

def order(db,person,day,slot,amounts,takeaway,actor):
    check_open(db,day)
    if day<today(): raise ValueError("不能补订过去日期")
    if db.execute("SELECT 1 FROM meal_actual WHERE day=? AND slot=?",(day,slot)).fetchone(): raise ValueError("该餐已完成核算")
    menu=get_menu(db,day,slot)
    if not menu or not menu["published"] or menu["closed"]: raise ValueError("该餐次未开放")
    if set(amounts)-set(menu["items"]): raise ValueError("菜品已更新，请刷新")
    items={}
    for k,q in amounts.items():
        if not isinstance(q,int) or not 0<=q<=60: raise ValueError("餐量错误")
        if k in ("bun","bread","dumpling","bao") and q%2: raise ValueError("该主食按整数个/角订购")
        if q:
            price=None  # All dishes, including staples, use actual cost without caps.
            items[k]={"q":q,"name":menu["items"][k],"price":price}
    if not items: raise ValueError("请选择至少一种餐量")
    old=db.execute("SELECT * FROM orders WHERE person=? AND day=? AND slot=?",(person,day,slot)).fetchone()
    late=now()>=cutoff(db,day,slot)
    if late and old and old["state"]=="booked":
        raise ValueError("已截止，修改请联系厨师")
    state="pending" if late else "booked"
    db.execute("""INSERT INTO orders(person,day,slot,items,takeaway,state,updated) VALUES(?,?,?,?,?,?,?)
      ON CONFLICT(person,day,slot) DO UPDATE SET items=excluded.items,takeaway=excluded.takeaway,
      state=excluded.state,updated=excluded.updated""",(person,day,slot,dump(items),int(takeaway),state,stamp()))
    db.execute("INSERT INTO preferences VALUES(?,?) ON CONFLICT(person) DO UPDATE SET items=excluded.items",
               (person,dump({k:v["q"] for k,v in items.items()})))
    record(db,actor,"order."+state,person+" "+day+" "+slot)
    return state

def cancel(db,person,day,slot,actor,staff=False):
    check_open(db,day)
    if db.execute("SELECT 1 FROM meal_actual WHERE day=? AND slot=?",(day,slot)).fetchone(): raise ValueError("该餐已完成核算，请财务处理更正")
    r=db.execute("SELECT * FROM orders WHERE person=? AND day=? AND slot=?",(person,day,slot)).fetchone()
    if not r or r["state"]=="cancelled": return
    if not staff and r["state"]=="booked" and now()>=cutoff(db,day,slot):
        raise ValueError("已截止，请联系厨师取消")
    db.execute("UPDATE orders SET state='cancelled',updated=? WHERE id=?",(stamp(),r["id"]))
    record(db,actor,"order.cancel",r["id"])

def correct_order(db,order_id,amounts,reason,actor):
    r=db.execute("SELECT * FROM orders WHERE id=? AND state='booked'",(order_id,)).fetchone()
    if not r or not reason.strip() or len(reason)>200: raise ValueError("请填写有效的餐量更正原因")
    check_open(db,r["day"])
    if db.execute("SELECT 1 FROM meal_actual WHERE day=? AND slot=?",(r["day"],r["slot"])).fetchone(): raise ValueError("已核算餐次须由财务先撤回")
    menu=get_menu(db,r["day"],r["slot"])
    if not menu or not menu["published"] or menu["closed"] or set(amounts)-set(menu["items"]): raise ValueError("菜单不匹配")
    items={}
    for k,q in amounts.items():
        if type(q)!=int or not 0<=q<=60 or (k in ("bun","bread","dumpling","bao") and q%2): raise ValueError("餐量错误")
        if q: items[k]={"q":q,"name":menu["items"][k],"price":None}
    record(db,actor,"order.correct",dump({"id":order_id,"before":json.loads(r["items"]),"after":items,"reason":reason}))
    db.execute("UPDATE orders SET items=?,state=?,updated=? WHERE id=?",(dump(items),"booked" if items else "cancelled",stamp(),order_id))

def approve(db,order_id,actor,accept):
    r=db.execute("SELECT * FROM orders WHERE id=?",(order_id,)).fetchone()
    if not r or r["state"]!="pending": raise ValueError("该补餐已处理")
    check_open(db,r["day"])
    if db.execute("SELECT 1 FROM meal_actual WHERE day=? AND slot=?",(r["day"],r["slot"])).fetchone(): raise ValueError("该餐已完成核算")
    db.execute("UPDATE orders SET state=?,updated=? WHERE id=?",
               ("booked" if accept else "cancelled",stamp(),order_id))
    record(db,actor,"order.review",order_id)

def allocate(total,weights):
    """Largest remainder; deterministic; exact cents, never silently lose costs."""
    weights={k:v for k,v in weights.items() if v>0}
    denom=sum(weights.values())
    if not denom:
        return {},total
    values={k:total*v//denom for k,v in weights.items()}
    left=total-sum(values.values())
    for k in sorted(weights,key=lambda k:(-(total*weights[k]%denom),k))[:left]:
        values[k]+=1
    return values,0

def preview(db,month):
    import inventory
    return inventory.preview(db,month)

def close_month(db,month,actor):
    valid_month(month)
    if month>=today()[:7]: raise ValueError("只能结算已结束的月份")
    check_open(db,month+"-01" if not setting(db,"go_live").startswith(month) else setting(db,"go_live"))
    if db.execute("SELECT 1 FROM stock_events WHERE day<? AND substr(day,1,7) NOT IN (SELECT month FROM closings) LIMIT 1",(month+"-01",)).fetchone() or db.execute("SELECT 1 FROM orders WHERE day<? AND state IN ('booked','pending') AND substr(day,1,7) NOT IN (SELECT month FROM closings) LIMIT 1",(month+"-01",)).fetchone(): raise ValueError("请先结算更早有业务的月份")
    result=preview(db,month)
    if result["issues"]: raise ValueError("请先核对："+"；".join(result["issues"]))
    # Default monthly salary is included automatically; a finance override remains optional.
    if not db.execute("SELECT 1 FROM settings WHERE key=?",("salary:"+month,)).fetchone():
        db.execute("INSERT OR IGNORE INTO settings VALUES(?,?)",("salary_base:"+month,str(result["costs"]["salary_base"])))
        db.execute("INSERT INTO settings VALUES(?,?)",("salary:"+month,str(result["costs"]["salary"])))
        record(db,actor,"salary.auto",month+" "+money(result["costs"]["salary"]))
    db.execute("INSERT INTO closings VALUES(?,?,?,?)",(month,dump(result),actor,stamp()))
    for p in result["rows"]:
        db.execute("""INSERT INTO bills(month,person,name,food,common,total,details)
                    VALUES(?,?,?,?,?,?,?)""",(month,p["person"],p["name"],p["food"],p["common"],p["total"],dump(p["details"])))
    record(db,actor,"month.close",month)
    return result

def mark_paid(db,month,person,actor,paid,reason=""):
    reason=reason.strip()
    if (person==actor or not paid) and not reason: raise ValueError("本人收款确认或撤销收款须填写真实依据")
    if len(reason)>200: raise ValueError("收款备注过长")
    r=db.execute("SELECT * FROM bills WHERE month=? AND person=?",(month,person)).fetchone()
    if not r: raise ValueError("账单不存在")
    if bool(r["paid"])==bool(paid): return
    db.execute("UPDATE bills SET paid=?,paid_by=?,paid_at=? WHERE month=? AND person=?",
               (int(paid),actor,stamp(),month,person))
    record(db,actor,"bill.paid" if paid else "bill.undo",month+" "+person+(" 依据："+reason if reason else ""))


def reopen_month(db,month,actor,reason):
    valid_month(month)
    r=db.execute("SELECT * FROM closings WHERE month=?",(month,)).fetchone()
    if not r: raise ValueError("该月尚未结算")
    if json.loads(r["payload"]).get("billing_version")!="2.4": raise ValueError("旧算法已结账快照保持不变，不允许用新版重新计算")
    if db.execute("SELECT 1 FROM closings WHERE month>?",(month,)).fetchone(): raise ValueError("已有后续月份结算，不允许撤销本月")
    if db.execute("SELECT 1 FROM bills WHERE month=? AND paid=1",(month,)).fetchone():
        raise ValueError("已存在收款，不能直接撤销月结")
    reason=reason.strip()
    if not reason or len(reason)>200: raise ValueError("请说明撤销原因")
    db.execute("INSERT INTO closing_history(month,payload,actor,reason,created) VALUES(?,?,?,?,?)",
               (month,r["payload"],actor,reason,stamp()))
    db.execute("DELETE FROM bills WHERE month=?",(month,))
    db.execute("DELETE FROM closings WHERE month=?",(month,))
    record(db,actor,"month.reopen",month+" "+reason)


def month_result(db,month):
    valid_month(month)
    r=db.execute("SELECT payload FROM closings WHERE month=?",(month,)).fetchone()
    if r:
        result=json.loads(r["payload"])
        if "costs" not in result: result["costs"]=None
        return result,True
    return preview(db,month),False

def salary_base(db,month):
    valid_month(month)
    r=db.execute("SELECT value FROM settings WHERE key=?",("salary_base:"+month,)).fetchone()
    if r: return int(r[0])
    r=db.execute("SELECT value FROM settings WHERE key LIKE 'salary_base:%' AND key<=? ORDER BY key DESC LIMIT 1",("salary_base:"+month,)).fetchone()
    return int(r[0]) if r else int(setting(db,"salary_cents"))

def confirm_salary(db,month,amount,actor,reason=""):
    valid_month(month)
    if month>today()[:7]: raise ValueError("不能确认未来月份工资")
    live=setting(db,"go_live")
    check_open(db,live if live.startswith(month) else month+"-01")
    base=salary_base(db,month)
    reason=reason.strip()
    if len(reason)>200 or (amount!=base and not reason):
        raise ValueError("实际工资不同于基本工资时，请说明调整依据")
    db.execute("INSERT OR IGNORE INTO settings VALUES(?,?)",("salary_base:"+month,str(base)))
    old=db.execute("SELECT value FROM settings WHERE key=?",("salary:"+month,)).fetchone()
    db.execute("INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
               ("salary:"+month,str(amount)))
    db.execute("INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
               ("salary_reason:"+month,reason))
    ack=db.execute("SELECT * FROM salary_ack WHERE month=?",(month,)).fetchone()
    if ack and ack["state"]=="disputed":
        if not reason: raise ValueError("此前工资存在异议，请财务填写核对依据")
        record(db,actor,"salary.resolve",dump({"month":month,"previous":dict(ack),"reason":reason}))
        db.execute("DELETE FROM salary_ack WHERE month=?",(month,))
    elif not old or int(old[0])!=amount:
        db.execute("DELETE FROM salary_ack WHERE month=?",(month,))
    record(db,actor,"salary.confirm",month+" "+money(amount)+" "+reason)

def acknowledge_salary(db,month,actor,expected,state,note=""):
    valid_month(month)
    if month>today()[:7]: raise ValueError("月份错误")
    live=setting(db,"go_live")
    check_open(db,live if live.startswith(month) else month+"-01")
    r=db.execute("SELECT value FROM settings WHERE key=?",("salary:"+month,)).fetchone()
    if not r or int(r[0])!=expected: raise ValueError("工资金额已变化，请刷新后确认")
    note=note.strip()
    if state not in ("accepted","disputed") or len(note)>200 or (state=="disputed" and not note):
        raise ValueError("如有异议，请说明原因")
    db.execute("""INSERT INTO salary_ack VALUES(?,?,?,?,?,?) ON CONFLICT(month) DO UPDATE SET
        amount=excluded.amount,actor=excluded.actor,state=excluded.state,note=excluded.note,updated=excluded.updated""",
        (month,expected,actor,state,note,stamp()))
    record(db,actor,"salary."+state,month+" "+note)
