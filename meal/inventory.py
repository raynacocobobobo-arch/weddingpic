"""V2.6 quantity ledger and full-cost billing. All money is integer cents.
Mutations must be called in a BEGIN IMMEDIATE transaction.
"""
from decimal import Decimal, InvalidOperation
from datetime import date, timedelta
import json
import core

SCHEMA = """
CREATE TABLE IF NOT EXISTS stock_items(
 id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, unit TEXT NOT NULL,
 kind TEXT NOT NULL CHECK(kind IN ('raw','finished')),
 quantity INTEGER NOT NULL DEFAULT 0 CHECK(quantity>=0),
 value INTEGER NOT NULL DEFAULT 0 CHECK(value>=0));
CREATE TABLE IF NOT EXISTS stock_events(
 id INTEGER PRIMARY KEY, token TEXT NOT NULL UNIQUE, day TEXT NOT NULL,
 kind TEXT NOT NULL, slot TEXT, actor TEXT NOT NULL, note TEXT NOT NULL,
 receipt INTEGER REFERENCES receipts(id), created TEXT NOT NULL,
 reversed INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS stock_moves(
 id INTEGER PRIMARY KEY, event INTEGER NOT NULL REFERENCES stock_events(id),
 item INTEGER NOT NULL REFERENCES stock_items(id), dq INTEGER NOT NULL, dv INTEGER NOT NULL,
 category TEXT, batch INTEGER, note TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS stock_batches(
 id INTEGER PRIMARY KEY, item INTEGER NOT NULL REFERENCES stock_items(id),
 event INTEGER NOT NULL REFERENCES stock_events(id), qty INTEGER NOT NULL CHECK(qty>=0),
 value INTEGER NOT NULL CHECK(value>=0));
CREATE TABLE IF NOT EXISTS stock_event_order(event INTEGER PRIMARY KEY REFERENCES stock_events(id), position INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS stock_revisions(id INTEGER PRIMARY KEY, day TEXT NOT NULL, actor TEXT NOT NULL, reason TEXT NOT NULL, payload TEXT NOT NULL, created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS recipes(item INTEGER PRIMARY KEY REFERENCES stock_items(id), ingredients TEXT NOT NULL, output INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS meal_actual(
 day TEXT NOT NULL, slot TEXT NOT NULL, event INTEGER NOT NULL REFERENCES stock_events(id),
 free_qty TEXT NOT NULL, reason TEXT NOT NULL, PRIMARY KEY(day,slot));
CREATE TABLE IF NOT EXISTS operating_expenses(id INTEGER PRIMARY KEY, receipt INTEGER NOT NULL REFERENCES receipts(id), month TEXT NOT NULL, category TEXT NOT NULL, amount INTEGER NOT NULL CHECK(amount>=0));
CREATE INDEX IF NOT EXISTS stock_events_day ON stock_events(day,id);
CREATE INDEX IF NOT EXISTS stock_moves_event ON stock_moves(event);
"""
UNITS={"斤":"斤","公斤":"斤","克":"斤","个":"个","袋":"袋","瓶":"瓶","桶":"桶","角":"角","碗":"碗","份":"份"}
FACTORS={"斤":Decimal(1),"公斤":Decimal(2),"克":Decimal("0.002")}
OPERATING={"condiment":"油盐调料","gas":"燃气","equipment":"设备维修","other":"其他公共费用"}

def initialize(db):
    db.executescript(SCHEMA)
    # Name catalog only: quantities and values remain zero until a real purchase.
    db.executemany("INSERT OR IGNORE INTO stock_items(name,unit,kind) VALUES(?,?,'raw')",[(n,"斤") for n in ("猪肉","牛肉","羊肉","鸡肉","鸡腿","面粉","大米","白菜","土豆","胡萝卜","洋葱","大葱","西红柿","黄瓜","青菜","韭菜","豆腐")] + [("鸡蛋","个")])
    # Empty V2.3 database only; never silently mix V2.2 monetary purchases with quantity stock.
    db.commit()

def qty(value, unit):
    try:
        d=Decimal(str(value))*FACTORS.get(unit,Decimal(1))*1000
        if unit not in UNITS or not d.is_finite() or d<=0 or d>1000000000 or d!=d.to_integral_value(): raise ValueError()
        if UNITS[unit] in ("个","袋","瓶","桶","角") and d%1000: raise ValueError()
        return int(d)
    except (InvalidOperation,ValueError,TypeError):
        raise ValueError("数量须为正数，重量最多精确至0.001斤，按个计须为整数")

def show_qty(n):
    return format(Decimal(n)/1000,"f").rstrip("0").rstrip(".") if n%1000 else str(n//1000)

def part(value, q, total):
    if not 0<=q<=total or total<=0: raise ValueError("库存数量错误")
    return (value*q*2+total)//(total*2)

def stock(db):
    return [dict(r) for r in db.execute("SELECT * FROM stock_items WHERE quantity>0 ORDER BY kind,name")]

def get_item(db, item):
    r=db.execute("SELECT * FROM stock_items WHERE id=?",(item,)).fetchone()
    if not r: raise ValueError("食材不存在")
    return r

def ensure_item(db,name,unit,kind):
    name=name.strip()
    if not name or len(name)>80 or unit not in UNITS or kind not in ("raw","finished"): raise ValueError("食材名称或单位错误")
    unit=UNITS[unit]
    db.execute("INSERT OR IGNORE INTO stock_items(name,unit,kind) VALUES(?,?,?)",(name,unit,kind))
    r=db.execute("SELECT * FROM stock_items WHERE name=?",(name,)).fetchone()
    if r["unit"]!=unit or r["kind"]!=kind: raise ValueError("同一食材必须使用一致的计量类别，请区分原料和成品名称")
    return r["id"]

def event(db,token,day,kind,actor,slot=None,note="",receipt=None,historical=False):
    core.check_open(db,day)
    if day>core.today() or (kind!="expense" and day!=core.today() and not (historical and kind=="meal")): raise ValueError("库存按当天登记，运营采购不得填写未来付款日期")
    if not token or len(token)>100: raise ValueError("提交标识无效，请刷新页面")
    old=db.execute("SELECT * FROM stock_events WHERE token=?",(token,)).fetchone()
    if old: raise ValueError("该记录已提交，请勿重复操作")
    if len(note)>200: raise ValueError("备注过长")
    return db.execute("INSERT INTO stock_events(token,day,kind,slot,actor,note,receipt,created) VALUES(?,?,?,?,?,?,?,?)",(token,day,kind,slot,actor,note,receipt,core.stamp())).lastrowid

def move(db,ev,item,dq,dv,category=None,batch=None,note=""):
    r=get_item(db,item)
    nq=r["quantity"]+dq; nv=r["value"]+dv
    if nq<0 or nv<0 or (nq==0 and nv!=0): raise ValueError("库存不足或金额不一致")
    db.execute("UPDATE stock_items SET quantity=?,value=? WHERE id=?",(nq,nv,item))
    db.execute("INSERT INTO stock_moves(event,item,dq,dv,category,batch,note) VALUES(?,?,?,?,?,?,?)",(ev,item,dq,dv,category,batch,note))

def consume(db,ev,item,q,category=None):
    r=get_item(db,item)
    if q<=0 or q>r["quantity"]: raise ValueError(r["name"]+"库存不足")
    if r["unit"] in ("个","袋","瓶","桶","角") and q%1000: raise ValueError("此食材须按整数数量使用")
    if r["kind"]=="raw":
        v=part(r["value"],q,r["quantity"])
        move(db,ev,item,-q,-v,category)
        return v
    value=0; left=q
    for batch in db.execute("SELECT * FROM stock_batches WHERE item=? AND qty>0 ORDER BY id",(item,)).fetchall():
        take=min(left,batch["qty"]); v=part(batch["value"],take,batch["qty"])
        db.execute("UPDATE stock_batches SET qty=qty-?,value=value-? WHERE id=?",(take,v,batch["id"]))
        move(db,ev,item,-take,-v,category,batch["id"])
        value+=v;left-=take
        if not left: break
    if left: raise ValueError("成品批次余额不一致")
    return value

def receipt(db,day,amount,description,attachment,actor):
    if amount<=0 or not description or len(description)>200: raise ValueError("采购金额或说明错误")
    return db.execute("INSERT INTO receipts(day,amount,description,attachment,actor,created) VALUES(?,?,?,?,?,?)",(day,amount,description,attachment,actor,core.stamp())).lastrowid

def purchase(db,token,day,lines,total,attachment,actor):
    if not lines or len(lines)>30 or sum(x["amount"] for x in lines)!=total: raise ValueError("采购明细合计须等于实际付款金额")
    if any(x["amount"]<=0 for x in lines): raise ValueError("食材采购金额必须大于0")
    rid=receipt(db,day,total,"、".join(x["name"] for x in lines)[:200],attachment,actor)
    ev=event(db,token,day,"purchase",actor,receipt=rid)
    for x in lines:
        item=ensure_item(db,x["name"],x["unit"],"raw")
        move(db,ev,item,qty(x["qty"],x["unit"]),x["amount"])
    core.record(db,actor,"stock.purchase",ev)
    return ev

def expense(db,token,day,category,amount,months,description,attachment,actor):
    if category not in OPERATING or not 1<=months<=12 or (category!="gas" and months!=1): raise ValueError("费用类别或分摊周期错误")
    rid=receipt(db,day,amount,description,attachment,actor)
    ev=event(db,token,day,"expense",actor,receipt=rid,note=description)
    month=day[:7]
    for i in range(months):
        m=month
        core.check_open(db,day if i==0 else m+"-01")
        v=amount//months+(1 if i<amount%months else 0)
        db.execute("INSERT INTO operating_expenses(receipt,month,category,amount) VALUES(?,?,?,?)",(rid,m,category,v))
        month=core.month_days(m)[1][:7]
    core.record(db,actor,"stock.expense",ev)
    return ev

def void_expense(db,ev,reason,actor):
    r=db.execute("SELECT * FROM stock_events WHERE id=? AND kind='expense' AND reversed=0",(ev,)).fetchone()
    if not r or not reason.strip() or len(reason)>200: raise ValueError("请填写有效的费用更正原因")
    core.check_open(db,r["day"])
    for x in db.execute("SELECT month FROM operating_expenses WHERE receipt=?",(r["receipt"],)):
        m=x["month"]; live=core.setting(db,"go_live")
        core.check_open(db,live if live.startswith(m) else m+"-01")
    db.execute("UPDATE receipts SET void=1 WHERE id=?",(r["receipt"],))
    db.execute("UPDATE stock_events SET reversed=1 WHERE id=?",(ev,))
    core.record(db,actor,"expense.void",str(ev)+" "+reason.strip())

def save_recipe(db,name,unit,output,ingredients,actor):
    if unit not in ("个","碗","份","角") or not ingredients or len(ingredients)>30: raise ValueError("请填写成品名称、制作数量和原料")
    item=ensure_item(db,name,unit,"finished")
    out=qty(output,unit)
    seen=set(); clean=[]
    for x in ingredients:
        r=get_item(db,x["item"])
        if r["kind"]!="raw" or r["id"] in seen: raise ValueError("配方原料必须是不同的原材料")
        seen.add(r["id"])
        clean.append(dict(item=r["id"],qty=show_qty(qty(x["qty"],r["unit"]))))
    db.execute("INSERT INTO recipes VALUES(?,?,?) ON CONFLICT(item) DO UPDATE SET ingredients=excluded.ingredients,output=excluded.output",(item,core.dump(clean),out))
    core.record(db,actor,"recipe.save",item)
    return item

def make_batch(db,token,day,name,unit,output,ingredients,remember,actor):
    if unit not in ("个","碗","份","角"): raise ValueError("成品单位错误")
    if not ingredients or len(ingredients)>30: raise ValueError("请选择制作原料")
    item=ensure_item(db,name,unit,"finished")
    out=qty(output,unit)
    ev=event(db,token,day,"batch",actor,note=name)
    value=0
    seen=set()
    for x in ingredients:
        r=get_item(db,x["item"])
        if r["kind"]!="raw" or r["id"] in seen: raise ValueError("制作原料须为不同的原材料，请合并重复用量")
        seen.add(r["id"])
        value+=consume(db,ev,r["id"],qty(x["qty"],r["unit"]))
    bid=db.execute("INSERT INTO stock_batches(item,event,qty,value) VALUES(?,?,?,?)",(item,ev,out,value)).lastrowid
    move(db,ev,item,out,value,batch=bid)
    if remember:
        save_recipe(db,name,unit,output,ingredients,actor)
    core.record(db,actor,"stock.batch",ev)

def finish_meal(db,token,day,slot,lines,free,reason,actor,historical=False,before_event=None):
    if slot not in core.SLOTS or core.now()<core.cutoff(db,day,slot): raise ValueError("订餐截止后才能完成该餐")
    if db.execute("SELECT 1 FROM meal_actual WHERE day=? AND slot=?",(day,slot)).fetchone(): raise ValueError("该餐已完成，请勿重复登记")
    if db.execute("SELECT 1 FROM orders WHERE day=? AND slot=? AND state='pending'",(day,slot)).fetchone(): raise ValueError("请先处理补餐申请")
    menu=core.get_menu(db,day,slot)
    if not menu or not menu["published"] or menu["closed"]: raise ValueError("该餐未开放")
    if len(lines)>30: raise ValueError("单餐明细过多")
    booked=set(); booked_qty={}
    for r in db.execute("SELECT items FROM orders WHERE day=? AND slot=? AND state='booked'",(day,slot)):
        for k,v in json.loads(r["items"]).items():
            booked.add(k); booked_qty[k]=booked_qty.get(k,0)+v["q"]
    if any(k not in menu["items"] or type(v)!=int or v<0 or v>60 or (k in ("bun","bread","dumpling","bao") and v%2) for k,v in free.items()): raise ValueError("厨师免费餐数量错误")
    needed=booked|{k for k,v in free.items() if v}
    used={x["category"] for x in lines}
    if used-set(menu["items"]): raise ValueError("食材必须归入本餐菜单中的类别")
    if used-needed: raise ValueError("该类别没有员工或厨师用餐记录，请核对餐量；未使用食材保留库存，损耗另行登记")
    if needed-used: raise ValueError("已订或免费餐类别缺少食材使用记录，请登记实际用量，不能用说明代替成本")
    finished={}
    for x in lines:
        r=get_item(db,x["item"])
        if r["kind"]=="finished":
            k=x["category"]
            if r["unit"]!=core.CATS[k][1]: raise ValueError("成品计量单位须与订餐类别一致")
            finished[k]=finished.get(k,0)+qty(x["qty"],r["unit"])
    for k,q in finished.items():
        if q!=(booked_qty.get(k,0)+free.get(k,0))*500: raise ValueError(core.CATS[k][0]+"成品使用量须等于已订及免费餐数量，剩余留库存或单独销账")
    if day!=core.today() and (not historical or not reason.strip()): raise ValueError("历史餐次须由财务补录并注明原因")
    ev=event(db,token,day,"meal",actor,slot,note=reason.strip(),historical=historical)
    if before_event is not None:
        if not historical or not reason.strip(): raise ValueError("调整历史顺序须由财务说明原因")
        place_event(db,day,ev,before_event)
    if day!=core.today() or before_event is not None:
        requested=[dict(item=int(x["item"]),dq=-qty(x["qty"],get_item(db,x["item"])["unit"]),category=x["category"]) for x in lines]
        replay_open(db,day,actor,reason,overrides={ev:requested})
    else:
        for x in lines:
            r=get_item(db,x["item"])
            consume(db,ev,r["id"],qty(x["qty"],r["unit"]),x["category"])
    db.execute("INSERT INTO meal_actual VALUES(?,?,?,?,?)",(day,slot,ev,core.dump(free),reason.strip()))
    core.record(db,actor,"stock.meal",ev)

def chronological_events(db,day):
    return [dict(r) for r in db.execute("""SELECT e.*,COALESCE(o.position,e.id) position FROM stock_events e
        LEFT JOIN stock_event_order o ON o.event=e.id WHERE e.day=? AND e.reversed=0 AND e.kind NOT IN ('expense','reverse')
        ORDER BY position,e.id""",(day,))]

def place_event(db,day,ev,before):
    ids=[r["id"] for r in chronological_events(db,day) if r["id"]!=ev]
    if before!=0:
        if before not in ids: raise ValueError("所选历史流水已经变化，请刷新")
        ids.insert(ids.index(before),ev)
    else:
        ids.append(ev)
    for i,e in enumerate(ids,1):
        db.execute("INSERT INTO stock_event_order VALUES(?,?) ON CONFLICT(event) DO UPDATE SET position=excluded.position",(e,i))

def replay_open(db,day,actor,reason,overrides=None,exclude=None):
    """Revalue unclosed stock history from the selected date. All writes atomic.
    Existing same-day order is preserved; finance can choose the real position of a late entry.
    """
    core.check_open(db,day)
    if db.execute("SELECT 1 FROM closings WHERE month>=?",(day[:7],)).fetchone():
        raise ValueError("受影响月份已有月结，不允许重算")
    overrides=overrides or {}; exclude=set(exclude or ())
    events=[dict(r) for r in db.execute("""SELECT e.*,COALESCE(o.position,e.id) position FROM stock_events e LEFT JOIN stock_event_order o ON o.event=e.id WHERE e.day>=? AND e.reversed=0
        AND e.kind NOT IN ('reverse','expense') ORDER BY e.day,position,e.id""",(day,))]
    plans={}
    for e in events:
        plans[e["id"]]=[dict(r) for r in db.execute("SELECT * FROM stock_moves WHERE event=? ORDER BY id",(e["id"],))]
    db.execute("INSERT INTO stock_revisions(day,actor,reason,payload,created) VALUES(?,?,?,?,?)",
        (day,actor,reason,core.dump({"events":events,"moves":plans,"excluded":sorted(exclude)}),core.stamp()))
    db.execute("UPDATE stock_items SET quantity=0,value=0")
    for r in db.execute("""SELECT m.item,SUM(m.dq) q,SUM(m.dv) v FROM stock_moves m
        JOIN stock_events e ON e.id=m.event WHERE e.day<? GROUP BY m.item""",(day,)).fetchall():
        db.execute("UPDATE stock_items SET quantity=?,value=? WHERE id=?",(r["q"],r["v"],r["item"]))
    db.execute("UPDATE stock_batches SET qty=0,value=0")
    for r in db.execute("""SELECT m.batch,SUM(m.dq) q,SUM(m.dv) v FROM stock_moves m
        JOIN stock_events e ON e.id=m.event WHERE e.day<? AND m.batch IS NOT NULL GROUP BY m.batch""",(day,)).fetchall():
        db.execute("UPDATE stock_batches SET qty=?,value=? WHERE id=?",(r["q"],r["v"],r["batch"]))
    # Keep voided/reversed history untouched, but remove the effective movements to rebuild.
    for e in events:
        ev=e["id"]; original=plans[ev]
        if ev in exclude:
            # Original movements remain for audit, balanced by an explicit inverse event.
            continue
        db.execute("DELETE FROM stock_moves WHERE event=?",(ev,))
    for e in events:
        ev=e["id"]; kind=e["kind"]
        if ev in exclude: continue
        lines=overrides.get(ev,plans[ev])
        if kind=="purchase":
            for m in lines: move(db,ev,m["item"],m["dq"],m["dv"],m["category"],m["batch"],m["note"])
        elif kind=="batch":
            value=0
            outputs=[m for m in lines if m["dq"]>0]
            if len(outputs)!=1: raise ValueError("历史成品流水不完整")
            for m in lines:
                if m["dq"]<0: value+=consume(db,ev,m["item"],-m["dq"])
            m=outputs[0]
            db.execute("UPDATE stock_batches SET qty=?,value=? WHERE id=?",(m["dq"],value,m["batch"]))
            move(db,ev,m["item"],m["dq"],value,batch=m["batch"])
        elif kind in ("meal","discard"):
            for m in lines: consume(db,ev,m["item"],-m["dq"],m.get("category"))
        else: raise ValueError("无法重算未知库存操作")
    core.record(db,actor,"stock.replay",day+" "+reason)

def reopen_meal(db,day,slot,token,reason,actor):
    if not reason.strip() or len(reason)>200: raise ValueError("请填写更正原因")
    core.check_open(db,day)
    r=db.execute("SELECT * FROM meal_actual WHERE day=? AND slot=?",(day,slot)).fetchone()
    if not r: raise ValueError("该餐尚未完成")
    ev=r["event"]
    replay_open(db,day,actor,reason,exclude={ev})
    # Preserve original movements and insert a cancelling journal at the original date.
    # The replay has already rebuilt balances without this event; do not apply inverse twice.
    rev=event(db,token,day,"meal",actor,slot,note=reason,historical=True)
    db.execute("UPDATE stock_events SET kind='reverse' WHERE id=?",(rev,))
    db.execute("""INSERT INTO stock_moves(event,item,dq,dv,category,batch,note)
        SELECT ?,item,-dq,-dv,category,batch,? FROM stock_moves WHERE event=?""",(rev,"餐次更正 "+str(ev),ev))
    db.execute("UPDATE stock_events SET reversed=1 WHERE id=?",(ev,))
    db.execute("DELETE FROM meal_actual WHERE event=?",(ev,))
    core.record(db,actor,"meal.reopen",day+" "+slot+" "+reason)

def discard(db,token,day,item,amount,reason,actor):
    if not reason.strip(): raise ValueError("请注明无法继续使用或库存差异原因")
    ev=event(db,token,day,"discard",actor,note=reason.strip())
    r=get_item(db,item)
    consume(db,ev,item,qty(amount,r["unit"]))
    core.record(db,actor,"stock.discard",ev)

def reverse_latest(db,token,ev,reason,actor):
    # Same-day latest stock event only: replaying later weighted-average costs is deliberately forbidden.
    r=db.execute("SELECT * FROM stock_events WHERE id=? AND reversed=0 AND kind!='reverse'",(ev,)).fetchone()
    if r and r["kind"]=="expense": raise ValueError("运营费用请在财务费用页面更正")
    if not r or r["day"]!=core.today() or not reason.strip(): raise ValueError("仅可撤销当天最新库存操作，并填写原因")
    ordered=chronological_events(db,r["day"])
    if not ordered or ordered[-1]["id"]!=ev: raise ValueError("存在后续库存操作，不能直接撤销")
    new=event(db,token,r["day"],"reverse",actor,slot=r["slot"],note=reason)
    for m in db.execute("SELECT * FROM stock_moves WHERE event=? ORDER BY id DESC",(ev,)).fetchall():
        if m["batch"]:
            db.execute("UPDATE stock_batches SET qty=qty-?,value=value-? WHERE id=?",(m["dq"],m["dv"],m["batch"]))
        move(db,new,m["item"],-m["dq"],-m["dv"],m["category"],m["batch"],"撤销 "+str(ev))
    if r["kind"]=="meal": db.execute("DELETE FROM meal_actual WHERE event=?",(ev,))
    if r["receipt"]: db.execute("UPDATE receipts SET void=1 WHERE id=?",(r["receipt"],))
    db.execute("UPDATE stock_events SET reversed=1 WHERE id=?",(ev,))
    core.record(db,actor,"stock.reverse",str(ev)+" "+reason)

def daily(db,day):
    core.valid_day(day)
    a=db.execute("SELECT COALESCE(SUM(m.dv),0) FROM stock_moves m JOIN stock_events e ON e.id=m.event WHERE e.day<?",(day,)).fetchone()[0]
    events=[dict(r) for r in db.execute("""SELECT e.*,COALESCE((SELECT SUM(dv) FROM stock_moves WHERE event=e.id),0) delta,
      COALESCE((SELECT amount FROM receipts WHERE id=e.receipt AND void=0),0) paid,
      (SELECT attachment FROM receipts WHERE id=e.receipt AND void=0) attachment
      FROM stock_events e WHERE day=? ORDER BY id DESC""",(day,))]
    active=[e for e in events if not e["reversed"] and e["kind"]!="reverse"]
    moves=[dict(r) for r in db.execute("""SELECT m.*,i.name,i.unit,e.kind,e.slot,e.created,e.reversed
      FROM stock_moves m JOIN stock_items i ON i.id=m.item JOIN stock_events e ON e.id=m.event
      WHERE e.day=? ORDER BY m.id DESC""",(day,))]
    purchase=sum(e["paid"] for e in active if e["kind"]=="purchase")
    op=sum(e["paid"] for e in active if e["kind"]=="expense")
    lunch=-sum(e["delta"] for e in active if e["kind"]=="meal" and e["slot"]=="lunch")
    dinner=-sum(e["delta"] for e in active if e["kind"]=="meal" and e["slot"]=="dinner")
    loss=-sum(e["delta"] for e in active if e["kind"]=="discard")
    return dict(opening=a,purchase=purchase,operating=op,lunch=lunch,dinner=dinner,loss=loss,
                closing=a+sum(e["delta"] for e in events),events=events,moves=moves)

def preview(db,month):
    a,b=core.month_days(month); ended=month<core.today()[:7]
    end=min(b,(date.fromisoformat(core.today())+timedelta(days=1)).isoformat())
    issues=[]; rows={}; actual_food=0; employee_food=0; free_food=0; no_demand=0
    actuals=db.execute("SELECT * FROM meal_actual WHERE day>=? AND day<? ORDER BY day,slot",(a,end)).fetchall()
    completed={(r["day"],r["slot"]) for r in actuals}
    orders=db.execute("""SELECT o.*,p.name FROM orders o JOIN people p ON p.id=o.person
       WHERE day>=? AND day<? AND state='booked' ORDER BY day,slot,person""",(a,end)).fetchall()
    grouped={}
    for o in orders: grouped.setdefault((o["day"],o["slot"]),[]).append(o)
    for key,os in grouped.items():
        if key not in completed and (ended or core.now()>=core.cutoff(db,*key)):
            issues.append("待完成餐次："+key[0]+" "+core.SLOTS[key[1]])
    for meal in actuals:
        day,slot=meal["day"],meal["slot"]
        free=json.loads(meal["free_qty"]); pools={}
        for o in grouped.get((day,slot),[]):
            p=rows.setdefault(o["person"],dict(person=o["person"],name=o["name"],food=0,common=0,units=0,meals=0,details=[]))
            p["meals"]+=1
            for k,line in json.loads(o["items"]).items():
                p["units"]+=line["q"]
                menu=core.get_menu(db,day,slot)
                actual_name=menu["items"].get(k,line["name"]) if menu else line["name"]
                d=dict(day=day,slot=slot,category=k,name=actual_name,original_name=line["name"],q=line["q"],amount=0)
                p["details"].append(d)
                pools.setdefault(k,[]).append((p,d))
        amounts={r["category"]:r["amount"] for r in db.execute("SELECT category,-SUM(dv) amount FROM stock_moves WHERE event=? GROUP BY category",(meal["event"],))}
        for k in set(pools)|set(amounts)|set(free):
            amount=amounts.get(k,0); actual_food+=amount
            entries=pools.get(k,[]); freeq=free.get(k,0)
            weights={p["person"]:d["q"] for p,d in entries}
            # Chef meals are tracked separately and transferred to monthly operating costs.
            if freeq: weights[" chef free"]=freeq
            total_q=sum(weights.values())
            values,left=core.allocate(amount,weights)
            no_demand+=left; free_food+=values.get(" chef free",0)
            for p,d in entries:
                charge=values[p["person"]]
                d.update(amount=charge,pool_amount=amount,pool_q=total_q,basis="meal_category")
                p["food"]+=charge; employee_food+=charge
    salary=db.execute("SELECT value FROM settings WHERE key=?",("salary:"+month,)).fetchone()
    base=core.salary_base(db,month); salary_amount=int(salary[0]) if salary else base
    reason=db.execute("SELECT value FROM settings WHERE key=?",("salary_reason:"+month,)).fetchone()
    ack=db.execute("SELECT * FROM salary_ack WHERE month=?",(month,)).fetchone()
    state=ack["state"] if salary and ack and ack["amount"]==salary_amount else "waiting"
    if not salary: issues.append("财务尚未核定工资")
    if state=="disputed": issues.append("厨师对工资有异议")
    op={k:0 for k in OPERATING}
    for r in db.execute("""SELECT e.category,SUM(e.amount) amount FROM operating_expenses e JOIN receipts r ON r.id=e.receipt
        WHERE e.month=? AND r.void=0 GROUP BY e.category""",(month,)): op[r["category"]]=r["amount"]
    pending=db.execute("SELECT COUNT(*) FROM orders WHERE day>=? AND day<? AND state='pending'",(a,end)).fetchone()[0]
    if pending: issues.append("仍有补餐待处理："+str(pending))
    future=db.execute("SELECT COUNT(*) FROM orders WHERE day>=? AND day>=? AND day<? AND state='booked'",(a,end,b)).fetchone()[0]
    opening=db.execute("SELECT COALESCE(SUM(m.dv),0) FROM stock_moves m JOIN stock_events e ON e.id=m.event WHERE e.day<?",(a,)).fetchone()[0]
    closing=db.execute("SELECT COALESCE(SUM(m.dv),0) FROM stock_moves m JOIN stock_events e ON e.id=m.event WHERE e.day<?",(end,)).fetchone()[0]
    purchase_total=db.execute("""SELECT COALESCE(SUM(r.amount),0) FROM receipts r JOIN stock_events e ON e.receipt=r.id
       WHERE r.void=0 AND e.kind='purchase' AND e.day>=? AND e.day<?""",(a,end)).fetchone()[0]
    loss=db.execute("""SELECT COALESCE(-SUM(m.dv),0) FROM stock_moves m JOIN stock_events e ON e.id=m.event
       WHERE e.kind='discard' AND e.reversed=0 AND e.day>=? AND e.day<?""",(a,end)).fetchone()[0]
    if opening+purchase_total-actual_food-loss!=closing: issues.append("库存对账不平，请财务核查")
    # No legacy monetary records are silently carried into this model.
    if db.execute("SELECT 1 FROM costs WHERE void=0 AND day>=? AND day<? LIMIT 1",(a,b)).fetchone(): issues.append("存在V2.2旧计费记录，请使用独立V2.3测试库")
    # Verified ordinary kitchen losses are operating costs, not subsidies.
    # Equipment category means operating equipment/repair expense; capital assets are outside this ledger.
    common=salary_amount+sum(op.values())+free_food+loss
    meals=sum(p["meals"] for p in rows.values())
    if no_demand: issues.append("存在无人对应的食材消耗 ¥"+core.money(no_demand)+"，请核对原始餐次")
    if ended and not meals and common: issues.append("本月无计费用餐但存在公共费用 ¥"+core.money(common)+"，无法分摊，不生成账单")
    allocations,unallocated=core.allocate(common,{p["person"]:p["meals"] for p in rows.values()}) if ended else ({},common)
    rate=common//meals if meals and ended else 0
    for p in rows.values():
        share=allocations.get(p["person"],0)
        p.update(common=share,common_pool=common,common_total_q=meals*2,public_rate=rate,public_final=ended,
                 common_remainder=share-rate*p["meals"] if ended else 0)
        p["total"]=p["food"]+p["common"]
    public_charge=sum(allocations.values())
    actual_cost=actual_food+loss+salary_amount+sum(op.values())
    charge=employee_food+public_charge
    if ended and charge!=actual_cost: issues.append("本月仍有未分摊成本 ¥"+core.money(actual_cost-charge)+"，不得月结")
    costs=dict(salary=salary_amount,salary_base=base,salary_confirmed=salary is not None,salary_state=state,salary_reason=reason[0] if reason else "",salary_note=ack["note"] if ack else "",
      common_parts=dict(condiment=op["condiment"],gas=op["gas"],equipment=op["equipment"],other=op["other"]),
      common=common,public_rate=rate,public_final=ended,public_charge=public_charge,public_unallocated=unallocated if ended else None,
      purchases=purchase_total,opening=opening,carry=closing,actual_food=actual_food,food_charge=employee_food,
      loss=loss,free_food=free_food,no_demand=no_demand,actual_cost=actual_cost,projected_cost=actual_cost,charge=charge,
      meals=meals,units=sum(p["units"] for p in rows.values()),difference=charge-actual_cost)
    return dict(month=month,rows=list(rows.values()),common=common,issues=issues,total=charge,costs=costs,future_orders=future,billing_version="2.4")

