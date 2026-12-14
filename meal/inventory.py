"""V2.3 quantity ledger and capped, cost-price billing. All money is integer cents.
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
CREATE TABLE IF NOT EXISTS recipes(item INTEGER PRIMARY KEY REFERENCES stock_items(id), ingredients TEXT NOT NULL, output INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS meal_actual(
 day TEXT NOT NULL, slot TEXT NOT NULL, event INTEGER NOT NULL REFERENCES stock_events(id),
 free_qty TEXT NOT NULL, reason TEXT NOT NULL, PRIMARY KEY(day,slot));
CREATE TABLE IF NOT EXISTS meal_policies(month TEXT PRIMARY KEY, public_cap INTEGER NOT NULL, caps TEXT NOT NULL, actor TEXT NOT NULL, created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS operating_expenses(id INTEGER PRIMARY KEY, receipt INTEGER NOT NULL REFERENCES receipts(id), month TEXT NOT NULL, category TEXT NOT NULL, amount INTEGER NOT NULL CHECK(amount>=0));
CREATE INDEX IF NOT EXISTS stock_events_day ON stock_events(day,id);
CREATE INDEX IF NOT EXISTS stock_moves_event ON stock_moves(event);
"""
UNITS={"斤":"斤","公斤":"斤","克":"斤","个":"个","袋":"袋","瓶":"瓶","桶":"桶","角":"角","碗":"碗","份":"份"}
FACTORS={"斤":Decimal(1),"公斤":Decimal(2),"克":Decimal("0.002")}
SUGGESTED={"meat":1200,"veg":500,"rice":200,"bun":50,"bread":100,"bao":200,"dumpling":150,"noodle":1200,"special":2000,"soup":300,"other":1000}
OPERATING={"condiment":"油盐调料","gas":"燃气","equipment":"设备维修","other":"其他公共费用"}

def initialize(db):
    db.executescript(SCHEMA)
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

def event(db,token,day,kind,actor,slot=None,note="",receipt=None):
    core.check_open(db,day)
    if day!=core.today(): raise ValueError("库存操作按当天登记；历史更正请联系财务")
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

def make_batch(db,token,day,name,unit,output,ingredients,remember,actor):
    if unit not in ("个","碗","份","角"): raise ValueError("成品单位错误")
    if not ingredients or len(ingredients)>30: raise ValueError("请选择制作原料")
    item=ensure_item(db,name,unit,"finished")
    out=qty(output,unit)
    ev=event(db,token,day,"batch",actor,note=name)
    value=0
    for x in ingredients:
        r=get_item(db,x["item"])
        if r["kind"]!="raw": raise ValueError("制作原料必须是原材料")
        value+=consume(db,ev,r["id"],qty(x["qty"],r["unit"]))
    bid=db.execute("INSERT INTO stock_batches(item,event,qty,value) VALUES(?,?,?,?)",(item,ev,out,value)).lastrowid
    move(db,ev,item,out,value,batch=bid)
    if remember:
        db.execute("INSERT INTO recipes VALUES(?,?,?) ON CONFLICT(item) DO UPDATE SET ingredients=excluded.ingredients,output=excluded.output",(item,core.dump(ingredients),out))
    core.record(db,actor,"stock.batch",ev)

def policy(db,month):
    core.valid_month(month)
    r=db.execute("SELECT * FROM meal_policies WHERE month=?",(month,)).fetchone()
    return dict(r,caps=json.loads(r["caps"])) if r else None

def set_policy(db,month,public_cap,caps,actor):
    core.valid_month(month)
    live=core.setting(db,"go_live")
    core.check_open(db,live if live.startswith(month) else month+"-01")
    if month<core.today()[:7]: raise ValueError("只能设置本月或未来月份收费规则")
    if set(caps)!=set(core.CATS) or any(type(v)!=int or v<0 or v>1000000 for v in [public_cap,*caps.values()]): raise ValueError("收费上限不完整")
    old=policy(db,month)
    if db.execute("SELECT 1 FROM orders WHERE substr(day,1,7)=? LIMIT 1",(month,)).fetchone() or db.execute("SELECT 1 FROM menus WHERE substr(day,1,7)=? AND published=1 LIMIT 1",(month,)).fetchone():
        raise ValueError("本月已有公开菜单或订餐，收费上限不能再修改")
    db.execute("INSERT INTO meal_policies VALUES(?,?,?,?,?) ON CONFLICT(month) DO UPDATE SET public_cap=excluded.public_cap,caps=excluded.caps,actor=excluded.actor,created=excluded.created",(month,public_cap,core.dump(caps),actor,core.stamp()))
    core.record(db,actor,"policy.publish",month)

def finish_meal(db,token,day,slot,lines,free,reason,actor):
    if slot not in core.SLOTS or core.now()<core.cutoff(db,day,slot): raise ValueError("订餐截止后才能完成该餐")
    if db.execute("SELECT 1 FROM meal_actual WHERE day=? AND slot=?",(day,slot)).fetchone(): raise ValueError("该餐已完成，请勿重复登记")
    if db.execute("SELECT 1 FROM orders WHERE day=? AND slot=? AND state='pending'",(day,slot)).fetchone(): raise ValueError("请先处理补餐申请")
    menu=core.get_menu(db,day,slot)
    if not menu or not menu["published"] or menu["closed"]: raise ValueError("该餐未开放")
    if not policy(db,day[:7]): raise ValueError("财务尚未公布该月收费规则")
    if len(lines)>30: raise ValueError("单餐明细过多")
    booked=set(); booked_qty={}
    for r in db.execute("SELECT items FROM orders WHERE day=? AND slot=? AND state='booked'",(day,slot)):
        for k,v in json.loads(r["items"]).items():
            booked.add(k); booked_qty[k]=booked_qty.get(k,0)+v["q"]
    if any(k not in menu["items"] or type(v)!=int or v<0 or v>60 for k,v in free.items()): raise ValueError("厨师免费餐数量错误")
    needed=booked|{k for k,v in free.items() if v}
    used={x["category"] for x in lines}
    if used-set(menu["items"]): raise ValueError("食材必须归入本餐菜单中的类别")
    if needed-used and not reason.strip(): raise ValueError("已订类别缺少食材使用记录；确实零成本时请说明原因")
    finished={}
    for x in lines:
        r=get_item(db,x["item"])
        if r["kind"]=="finished":
            k=x["category"]
            if r["unit"]!=core.CATS[k][1]: raise ValueError("成品计量单位须与订餐类别一致")
            finished[k]=finished.get(k,0)+qty(x["qty"],r["unit"])
    for k,q in finished.items():
        if q!=(booked_qty.get(k,0)+free.get(k,0))*500: raise ValueError(core.CATS[k][0]+"成品使用量须等于已订及免费餐数量，剩余留库存或单独销账")
    ev=event(db,token,day,"meal",actor,slot,note=reason.strip())
    for x in lines:
        r=get_item(db,x["item"])
        consume(db,ev,r["id"],qty(x["qty"],r["unit"]),x["category"])
    db.execute("INSERT INTO meal_actual VALUES(?,?,?,?,?)",(day,slot,ev,core.dump(free),reason.strip()))
    core.record(db,actor,"stock.meal",ev)

def discard(db,token,day,item,amount,reason,actor):
    if not reason.strip(): raise ValueError("请注明无法继续使用或库存差异原因")
    ev=event(db,token,day,"discard",actor,note=reason.strip())
    r=get_item(db,item)
    consume(db,ev,item,qty(amount,r["unit"]))
    core.record(db,actor,"stock.discard",ev)

def reverse_latest(db,token,ev,reason,actor):
    # Same-day latest stock event only: replaying later weighted-average costs is deliberately forbidden.
    r=db.execute("SELECT * FROM stock_events WHERE id=? AND reversed=0 AND kind!='reverse'",(ev,)).fetchone()
    if not r or r["day"]!=core.today() or not reason.strip(): raise ValueError("仅可撤销当天最新库存操作，并填写原因")
    if db.execute("SELECT 1 FROM stock_events WHERE id>? AND reversed=0 AND kind!='reverse'",(ev,)).fetchone(): raise ValueError("存在后续库存操作，不能直接撤销")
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
    rule=policy(db,month); caps=rule["caps"] if rule else SUGGESTED
    issues=[]; rows={}; actual_food=0; employee_food=0; free_food=0; cap_food=0; no_demand=0
    if not rule: issues.append("财务尚未公布本月收费上限")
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
                d=dict(day=day,slot=slot,category=k,name=line["name"],q=line["q"],amount=0)
                p["details"].append(d)
                pools.setdefault(k,[]).append((p,d))
        amounts={r["category"]:r["amount"] for r in db.execute("SELECT category,-SUM(dv) amount FROM stock_moves WHERE event=? GROUP BY category",(meal["event"],))}
        for k in set(pools)|set(amounts)|set(free):
            amount=amounts.get(k,0); actual_food+=amount
            entries=pools.get(k,[]); freeq=free.get(k,0)
            weights={p["person"]:d["q"] for p,d in entries}
            # A separate company bucket is impossible to collide with gateway IDs (colon allowed, space not).
            if freeq: weights[" company free"]=freeq
            total_q=sum(weights.values())
            values,left=core.allocate(amount,weights)
            no_demand+=left; free_food+=values.get(" company free",0)
            for p,d in entries:
                raw=values[p["person"]]; cap=caps[k]*d["q"]//2; charge=min(raw,cap)
                d.update(amount=charge,pool_amount=amount,pool_q=total_q,raw_amount=raw,cap_amount=cap,company_subsidy=raw-charge,basis="meal_category")
                p["food"]+=charge; employee_food+=charge;cap_food+=raw-charge
    salary=db.execute("SELECT value FROM settings WHERE key=?",("salary:"+month,)).fetchone()
    base=int(core.setting(db,"salary_cents")); salary_amount=int(salary[0]) if salary else base
    reason=db.execute("SELECT value FROM settings WHERE key=?",("salary_reason:"+month,)).fetchone()
    ack=db.execute("SELECT * FROM salary_ack WHERE month=?",(month,)).fetchone()
    state=ack["state"] if salary and ack and ack["amount"]==salary_amount else "waiting"
    if not salary: issues.append("财务尚未核定工资")
    if state=="disputed": issues.append("厨师对工资有异议")
    op={k:0 for k in OPERATING}
    for r in db.execute("""SELECT e.category,SUM(e.amount) amount FROM operating_expenses e JOIN receipts r ON r.id=e.receipt
        WHERE e.month=? AND r.void=0 GROUP BY e.category""",(month,)): op[r["category"]]=r["amount"]
    common=salary_amount+op["condiment"]+op["gas"]+op["other"]
    meals=sum(p["meals"] for p in rows.values())
    cap=rule["public_cap"] if rule else 0
    rate=min(common//meals,cap) if meals and ended and rule else 0
    for p in rows.values():
        p.update(common=rate*p["meals"],common_pool=common,common_total_q=meals*2,public_rate=rate,public_cap=cap,public_final=ended)
        p["total"]=p["food"]+p["common"]
    public_charge=rate*meals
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
    actual_cost=actual_food+loss+common+op["equipment"]
    charge=employee_food+public_charge
    costs=dict(salary=salary_amount,salary_base=base,salary_confirmed=salary is not None,salary_state=state,salary_reason=reason[0] if reason else "",salary_note=ack["note"] if ack else "",
      common_parts=dict(condiment=op["condiment"],gas=op["gas"],equipment=op["equipment"],other=op["other"]),
      common=common,public_cap=cap,public_rate=rate,public_final=ended,public_charge=public_charge,
      purchases=purchase_total,opening=opening,carry=closing,actual_food=actual_food,food_charge=employee_food,
      loss=loss,free_food=free_food,cap_food=cap_food,no_demand=no_demand,company_public=common-public_charge if ended else None,
      company_total=actual_cost-charge if ended else None,actual_cost=actual_cost,projected_cost=actual_cost,charge=charge,
      meals=meals,units=sum(p["units"] for p in rows.values()),difference=charge-actual_cost)
    return dict(month=month,rows=list(rows.values()),common=common,issues=issues,total=charge,costs=costs,future_orders=future,policy=rule)

