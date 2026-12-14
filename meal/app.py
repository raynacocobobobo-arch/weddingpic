"""Enwan meal web application. No independent production accounts."""
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import subprocess
import time
from contextlib import contextmanager, closing
from datetime import date, timedelta
from pathlib import Path

from flask import Flask, abort, flash, g, redirect, render_template, request, send_from_directory, session, url_for
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.exceptions import HTTPException
import core
import inventory
import legacy
import weekly_receipts as handoff

ROOT = Path(__file__).resolve().parent
ROLES = {"chef","manager"}

def normalize_roles(roles):
    # The old finance mapping is an alias, not a separate account or permission set.
    return sorted(({"manager" if r=="finance" else r for r in roles}) & ROLES)
TAGS = ["味道不错","太咸","太淡","太油","太辣","份量偏少","想换换菜品"]

def create_app(config=None):
    app=Flask(__name__)
    demo=os.environ.get("MEAL_DEMO")=="1"
    app.config.update(
        SECRET_KEY=os.environ.get("MEAL_SECRET_KEY",""),
        GATEWAY_KEY=os.environ.get("MEAL_GATEWAY_KEY",""),
        DATA_DIR=os.environ.get("MEAL_DATA_DIR",str(ROOT/"data")),
        DEMO=demo, SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=not demo, SESSION_COOKIE_NAME="enwan_meal_v2",
        MAX_CONTENT_LENGTH=12*1024*1024,
    )
    if config: app.config.update(config)
    if app.config["DEMO"]:
        app.config["SECRET_KEY"]=app.config["SECRET_KEY"] or secrets.token_hex(32)
        app.config["SESSION_COOKIE_SECURE"]=False
    else:
        if len(app.config["SECRET_KEY"])<32 or len(app.config["GATEWAY_KEY"])<32:
            raise RuntimeError("Production requires separate MEAL_SECRET_KEY and MEAL_GATEWAY_KEY (>=32 chars)")
        if app.config["SECRET_KEY"]==app.config["GATEWAY_KEY"]:
            raise RuntimeError("Use distinct secrets")
    # Enable only when the private upstream is protected by the company reverse proxy.
    if os.environ.get("MEAL_PROXY_PREFIX")=="1":
        app.wsgi_app=ProxyFix(app.wsgi_app,x_prefix=1,x_proto=1)
    folder=Path(app.config["DATA_DIR"])
    folder.mkdir(parents=True,exist_ok=True)
    uploads=folder/"uploads"
    uploads.mkdir(exist_ok=True)
    with closing(core.connect(folder/"meal.db")) as db, db:
        core.initialize(db)
        handoff.init(db)
        if not db.execute("SELECT 1 FROM settings WHERE key='v23_stock_ready'").fetchone():
            if any(db.execute("SELECT 1 FROM "+table+" LIMIT 1").fetchone() for table in ("receipts","orders","menus","closings","costs")):
                raise RuntimeError("V2.3 requires a fresh isolated data directory; archive V2.2 first")
            db.execute("INSERT INTO settings VALUES('v23_stock_ready','1')")
        live=os.environ.get("MEAL_GO_LIVE","")
        if live:
            core.valid_day(live)
            old=core.setting(db,"go_live")
            if old and old!=live: raise RuntimeError("MEAL_GO_LIVE must not change after initialization")
            db.execute("UPDATE settings SET value=? WHERE key=\'go_live\'",(live,))
    app.jinja_env.globals.update(money=core.money,qty=core.quantity,cats=core.CATS,slots=core.SLOTS,tags=TAGS,stockqty=inventory.show_qty,units=inventory.UNITS,opcats=inventory.OPERATING)

    def db():
        if "db" not in g: g.db=core.connect(folder/"meal.db")
        return g.db

    @app.teardown_appcontext
    def teardown(exc):
        conn=g.pop("db",None)
        if conn: conn.close()

    @contextmanager
    def write():
        conn=db()
        conn.execute("BEGIN IMMEDIATE")
        try:
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise

    def gateway_identity():
        raw=request.headers.get("X-Meal-Identity","")
        sig=request.headers.get("X-Meal-Signature","")
        if not raw or len(raw)>4096 or not re.fullmatch(r"[0-9a-f]{64}",sig):
            return None
        expected=hmac.new(app.config["GATEWAY_KEY"].encode(),raw.encode(),hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected,sig): return None
        try:
            data=json.loads(base64.urlsafe_b64decode(raw+"="*((-len(raw))%4)))
            uid=data["sub"]; name=data["name"]; roles=data["roles"]; exp=data["exp"]
            if data["aud"]!="enwan-meal" or data.get("active") is not True: return None
            if type(exp) is not int or not time.time()-5<=exp<=time.time()+90: return None
            if not isinstance(uid,str) or not re.fullmatch(r"[A-Za-z0-9_.:@-]{1,100}",uid): return None
            if not isinstance(name,str) or not 1<=len(name.strip())<=80: return None
            if not isinstance(roles,list) or not all(isinstance(r,str) for r in roles): return None
            return {"id":uid,"name":name.strip(),"roles":normalize_roles(roles)}
        except (KeyError,ValueError,TypeError,UnicodeError): return None

    @app.before_request
    def auth():
        if request.endpoint in ("health","static"): return
        if app.config["DEMO"]:
            if request.remote_addr not in ("127.0.0.1","::1"): abort(403)
            if request.endpoint=="demo_login": return
            mode=session.get("demo_role","employee")
            if mode=="finance": mode="manager"
            identity={"id":"demo-"+mode,"name":{"employee":"演示员工","chef":"演示厨师","manager":"演示财务与管理"}[mode],
                      "roles":[] if mode=="employee" else [mode]}
        else:
            identity=gateway_identity()
            if not identity: abort(401,"请从公司工作台进入餐厅")
        g.user=identity
        if session.get("uid")!=identity["id"]:
            session.clear()
            session["uid"]=identity["id"]
            session["csrf"]=secrets.token_urlsafe(32)
        if request.method=="POST":
            if not hmac.compare_digest(str(request.headers.get("X-CSRF-Token","") if request.endpoint=="recognize_receipt" else request.form.get("csrf","")),str(session.get("csrf","!"))):
                abort(403,"页面已失效，请刷新重试")
        # Stable identity from gateway, roles are never stored in the employee database.
        conn=db()
        old=conn.execute("SELECT name FROM people WHERE id=?",(identity["id"],)).fetchone()
        if not old or old["name"]!=identity["name"]:
            with write() as c:
                c.execute("INSERT INTO people VALUES(?,?) ON CONFLICT(id) DO UPDATE SET name=excluded.name",
                          (identity["id"],identity["name"]))

    @app.after_request
    def security(response):
        response.headers["X-Content-Type-Options"]="nosniff"
        response.headers["X-Frame-Options"]="SAMEORIGIN"
        response.headers["Referrer-Policy"]="same-origin"
        response.headers["Cache-Control"]="no-store"
        response.headers["Content-Security-Policy"]="default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self'; form-action 'self'; frame-ancestors 'self'; base-uri 'none'"
        return response

    def require(*roles):
        if not set(g.user["roles"]).intersection(roles): abort(403)

    def page(name,**kwargs):
        return render_template("index.html",page=name,user=g.user,csrf=session["csrf"],
                               demo=app.config["DEMO"],today=core.today(),op_token=secrets.token_urlsafe(24),legacy_available=not app.config["DEMO"] and legacy.available(folder),receipt_handoff_allowed=handoff.allowed(g.user),**kwargs)

    def home_url():
        return os.environ.get("MEAL_WORKBENCH_URL","/")

    app.jinja_env.globals["workbench"]=home_url

    @app.get("/health")
    def health():
        db().execute("SELECT 1")
        return {"ok":True,"version":"2.11.0-dev"}

    @app.get("/demo/<role>")
    def demo_login(role):
        if not app.config["DEMO"] or role not in ROLES|{"employee","finance"}: abort(404)
        if role=="finance": role="manager"
        session.clear()
        session["demo_role"]=role
        session["uid"]="demo-"+role
        session["csrf"]=secrets.token_urlsafe(32)
        return redirect(url_for("home"))

    def date_arg():
        return core.valid_day(request.args.get("day",core.today()))

    def week_start():
        s=date.fromisoformat(core.valid_day(request.args.get("week",core.today())))
        return (s-timedelta(days=s.weekday())).isoformat()

    def order_view(day,person):
        result=[]
        pref=db().execute("SELECT items FROM preferences WHERE person=?",(person,)).fetchone()
        defaults=json.loads(pref["items"]) if pref else {}
        for slot in core.SLOTS:
            menu=core.get_menu(db(),day,slot)
            if not menu or not menu["published"]:
                result.append({"slot":slot,"menu":None})
                continue
            r=db().execute("SELECT * FROM orders WHERE day=? AND slot=? AND person=?",(day,slot,person)).fetchone()
            order=dict(r,items=json.loads(r["items"])) if r and r["state"]!="cancelled" else None
            selected={k:v["q"] for k,v in order["items"].items()} if order else defaults
            amounts={k:selected.get(k, 0 if defaults else (2 if k in ("meat","veg","rice","noodle","special","soup","bun") else 0)) for k in menu["items"]}
            if not any(amounts.values()) and amounts:
                k=next(iter(amounts)); amounts[k]=2
            done=bool(db().execute("SELECT 1 FROM meal_actual WHERE day=? AND slot=?",(day,slot)).fetchone())
            result.append({"slot":slot,"menu":menu,"order":order,"amounts":amounts,"done":done,
                           "late":core.now()>=core.cutoff(db(),day,slot),
                           "cutoff":core.setting(db(),slot+"_cutoff"),
                           "changed":bool(order and any(menu["items"].get(k)!=v["name"] for k,v in order["items"].items()))})
        return result

    @app.get("/")
    def home():
        if "chef" in g.user["roles"] and "manager" not in g.user["roles"]: return redirect(url_for("kitchen"))
        return employee()

    @app.get("/eat")
    def employee():
        if "chef" in g.user["roles"] and "manager" not in g.user["roles"]: return redirect(url_for("kitchen"))
        day=date_arg()
        person=g.user["id"]
        result=core.preview(db(),core.today()[:7])
        own=next((p for p in result["rows"] if p["person"]==person),None)
        meals=order_view(day,person)
        active=request.args.get("slot")
        if active not in core.SLOTS: active="dinner" if day==core.today() and (meals[0].get("done") or core.now()>=core.cutoff(db(),day,"lunch")) else "lunch"
        last=db().execute("SELECT payload FROM closings WHERE month<? ORDER BY month DESC LIMIT 1",(core.today()[:7],)).fetchone()
        reference=None
        if last:
            historic=json.loads(last[0]); count=sum(p.get("meals",0) for p in historic.get("rows",[]))
            if count: reference=round(historic["total"]/count)
        return page("employee",day=day,meals=meals,own=own,active=active,reference=reference,
                    tomorrow=(date.fromisoformat(core.today())+timedelta(days=1)).isoformat())

    @app.post("/order")
    def order():
        if "chef" in g.user["roles"] and "manager" not in g.user["roles"]: abort(403,"厨师用餐免费，不参加员工计费订餐")
        day=core.valid_day(request.form["day"])
        slot=request.form["slot"]
        with write() as c:
            if request.form.get("action")=="cancel":
                core.cancel(c,g.user["id"],day,slot,g.user["id"])
                flash("已取消订餐")
            else:
                menu=core.get_menu(c,day,slot)
                if not menu: raise ValueError("菜单不存在")
                amounts={k:core.half_units(request.form.get("q_"+k,"0")) for k in menu["items"]}
                state=core.order(c,g.user["id"],day,slot,amounts,request.form.get("takeaway")=="1",g.user["id"])
                flash("已订餐" if state=="booked" else "已提交补餐申请")
        return redirect(url_for("employee",day=day,slot=slot))

    def calendar(center,staff=False):
        # Previous/current/next week; only one selected date expanded.
        mid=date.fromisoformat(center)
        first=mid-timedelta(days=7)
        days=[(first+timedelta(days=i)).isoformat() for i in range(21)]
        cells=[]
        for d in days:
            statuses=[]
            for s in core.SLOTS:
                m=core.get_menu(db(),d,s)
                if not m or (not staff and not m["published"]): status="empty"
                elif m["closed"]: status="closed"
                elif m["published"]: status="published"
                else: status="draft"
                if not staff and status=="published":
                    order=db().execute("SELECT state FROM orders WHERE person=? AND day=? AND slot=?",(g.user["id"],d,s)).fetchone()
                    if order and order["state"] in ("booked","pending"): status=order["state"]
                statuses.append(status)
            cells.append({"day":d,"statuses":statuses,"today":d==core.today()})
        return days,cells

    @app.get("/menus")
    def menus():
        start=week_start()
        days,cells=calendar(start)
        day=core.valid_day(request.args.get("day",core.today() if core.today() in days else start))
        if day not in days: day=start
        data={s:core.get_menu(db(),day,s) for s in core.SLOTS}
        return page("menus",week=start,days=days,cells=cells,day=day,data=data,
                    prev=(date.fromisoformat(start)-timedelta(days=7)).isoformat(),
                    next=(date.fromisoformat(start)+timedelta(days=7)).isoformat())

    @app.get("/kitchen")
    def kitchen():
        require("chef","manager")
        day=date_arg()
        data={}
        for s in core.SLOTS:
            rows=db().execute("""SELECT o.*,p.name FROM orders o JOIN people p ON p.id=o.person
                 WHERE day=? AND slot=? AND state IN ('booked','pending') ORDER BY state,p.name""",(day,s)).fetchall()
            orders=[dict(r,items=json.loads(r["items"])) for r in rows]
            totals={}
            for r in orders:
                if r["state"]!="booked": continue
                for k,item in r["items"].items(): totals[k]=totals.get(k,0)+item["q"]
            data[s]={"menu":core.get_menu(db(),day,s),"orders":orders,"totals":totals,
                     "count":sum(r["state"]=="booked" for r in orders),"pending":sum(r["state"]=="pending" for r in orders),
                     "takeaway":sum(r["state"]=="booked" and r["takeaway"] for r in orders)}
        actual={r["slot"]:dict(r) for r in db().execute("SELECT * FROM meal_actual WHERE day=?",(day,))}
        active=request.args.get("slot")
        if active not in core.SLOTS: active="dinner" if "lunch" in actual or (day==core.today() and core.now()>=core.cutoff(db(),day,"dinner")) else "lunch"
        return page("kitchen",day=day,data=data,actual=actual,active=active,stock=inventory.stock(db()),daily=inventory.daily(db(),day),locked=bool(db().execute("SELECT 1 FROM closings WHERE month=?",(day[:7],)).fetchone()))

    @app.post("/kitchen/review")
    def review():
        require("chef","manager")
        oid=int(request.form["id"])
        with write() as c:
            r=c.execute("SELECT * FROM orders WHERE id=?",(oid,)).fetchone()
            if not r: raise ValueError("订单不存在")
            action=request.form.get("action")
            if r["day"]<core.today() and "manager" not in g.user["roles"]: abort(403,"历史订单由财务处理")
            if action=="cancel":
                core.cancel(c,r["person"],r["day"],r["slot"],g.user["id"],staff=True)
            elif action=="correct":
                if r["day"]!=core.today() and "manager" not in g.user["roles"]: abort(403,"历史餐量由财务更正")
                menu=core.get_menu(c,r["day"],r["slot"])
                core.correct_order(c,oid,{k:core.half_units(request.form.get("q_"+k,"0")) for k in menu["items"]},request.form.get("reason",""),g.user["id"])
            elif action in ("approve","reject"):
                core.approve(c,oid,g.user["id"],action=="approve")
            else: raise ValueError("操作错误")
        flash("已处理")
        return redirect(url_for("kitchen",day=r["day"],slot=r["slot"]))

    @app.get("/kitchen/menus")
    def edit_menus():
        require("chef","manager")
        start=week_start()
        day=core.valid_day(request.args.get("day",start if start>=core.today() else core.today()))
        slot=request.args.get("slot","lunch")
        if slot not in core.SLOTS: abort(400)
        days,cells=calendar(start,staff=True)
        if day not in days: day=start
        selected_week=(date.fromisoformat(day)-timedelta(days=date.fromisoformat(day).weekday())).isoformat()
        library={k:[r[0] for r in db().execute("SELECT name FROM dishes WHERE category=? ORDER BY name",(k,))] for k in core.CATS}
        data={d:{s:core.get_menu(db(),d,s) for s in core.SLOTS} for d in days}
        editable=day>=core.today() and core.now()<core.cutoff(db(),day,slot) and not db().execute("SELECT 1 FROM closings WHERE month=?",(day[:7],)).fetchone() and (not core.setting(db(),"go_live") or day>=core.setting(db(),"go_live"))
        return page("edit_menus",week=start,selected_week=selected_week,day=day,slot=slot,days=days,cells=cells,data=data,library=library,editable=editable,
                    menu=core.get_menu(db(),day,slot),
                    prev=(date.fromisoformat(start)-timedelta(days=7)).isoformat(),
                    next=(date.fromisoformat(start)+timedelta(days=7)).isoformat())

    @app.post("/kitchen/menus")
    def save_menu():
        require("chef","manager")
        center=core.valid_day(request.form["week"])
        day=core.valid_day(request.form["day"])
        start=(date.fromisoformat(day)-timedelta(days=date.fromisoformat(day).weekday())).isoformat()
        slot=request.form["slot"]
        with write() as c:
            action=request.form.get("action","save")
            if action=="item":
                choice=request.form.get("choice","")
                previous=request.form.get("previous") or None
                category=request.form.get("category","")
                if category=="staple":
                    if not choice:
                        if not previous: raise ValueError("请选择主食")
                        category=previous
                        name=""
                    else:
                        category,sep,name=choice.partition("|")
                        if not sep: raise ValueError("主食选择错误")
                    staples=("rice","bun","bread","noodle","bao","dumpling")
                    if category not in staples or (previous and previous not in staples): raise ValueError("主食类别错误")
                else:
                    name=choice
                    previous=None
                if name=="__custom__":
                    name=request.form.get("custom","").strip()
                    if not name: raise ValueError("请输入自定义菜名")
                core.save_menu_item(c,day,slot,category,name,g.user["id"],previous=previous)
                flash("已保存菜品")
            elif action=="stop":
                core.save_menu_item(c,day,slot,None,"",g.user["id"],stop=request.form.get("stop")=="1")
                flash("已停餐" if request.form.get("stop")=="1" else "已取消停餐")
            elif action=="publish":
                core.publish_week(c,start,g.user["id"])
                flash("本周已发布的菜单对员工可见")
            elif action=="copy_week":
                count=0
                for i in range(7):
                    target=(date.fromisoformat(start)+timedelta(days=i)).isoformat()
                    if target<core.today() or (core.setting(c,"go_live") and target<core.setting(c,"go_live")): continue
                    for meal in core.SLOTS:
                        if core.now()>=core.cutoff(c,target,meal) or core.get_menu(c,target,meal): continue
                        source=(date.fromisoformat(target)-timedelta(days=7)).isoformat()
                        old=core.get_menu(c,source,meal)
                        if old:
                            core.save_menu(c,target,meal,old["items"],old["closed"],False,g.user["id"])
                            count+=1
                flash("已复制上周菜单 "+str(count)+" 餐，仅填充空白餐次")
            elif action=="remove_common":
                k=request.form.get("category","")
                if k not in core.CATS: raise ValueError("分类错误")
                c.execute("DELETE FROM dishes WHERE category=? AND name=?",(k,request.form.get("dish","")))
                core.record(c,g.user["id"],"dish.remove",k)
                flash("已从常用菜品移除，不影响既有菜单")
            elif action=="copy":
                source=(date.fromisoformat(day)-timedelta(days=7)).isoformat()
                old=core.get_menu(c,source,slot)
                if not old: raise ValueError("上周没有该餐次菜单")
                core.save_menu(c,day,slot,old["items"],old["closed"],False,g.user["id"])
                flash("已复制上周同一餐次")
            else:
                items={k:request.form.get(k,"") for k in core.CATS}
                if request.form.get("picker")=="1":
                    items={}
                    for k in ("meat","veg","special","soup","other"):
                        v=request.form.get("pick_"+k,"")
                        if v=="__custom__": v=request.form.get("custom_"+k,"")
                        if v.strip(): items[k]=v.strip()
                    for n in range(1,7):
                        choice=request.form.get("staple_"+str(n),"")
                        if not choice: continue
                        k,sep,v=choice.partition("|")
                        if not sep or k not in ("rice","bun","bread","noodle","bao","dumpling"): raise ValueError("主食选择错误")
                        if v=="__custom__": v=request.form.get("staple_custom_"+str(n),"").strip()
                        if not v: raise ValueError("请输入自定义主食名称")
                        if k in items: raise ValueError("同一计费类别主食请选择一次，可在自定义中填写多个名称")
                        items[k]=v
                    if request.form.get("closed")=="1": items={}
                core.save_menu(c,day,slot,items,
                               request.form.get("closed")=="1",request.form.get("save_common")=="1",g.user["id"])
                flash("菜单已保存")
        return redirect(url_for("edit_menus",week=center,day=day,slot=slot))

    @app.post("/receipt/recognize")
    def recognize_receipt():
        """Local OCR, raw request body only: never writes receipt images to app storage."""
        require("chef","manager")
        if request.mimetype not in ("image/jpeg","image/png","image/webp","application/octet-stream"):
            return {"error":"仅支持 JPG、PNG、WebP 图片"},400
        data=request.get_data(cache=False)
        if not data or len(data)>8*1024*1024:
            return {"error":"图片须小于8MB"},400
        if not (data.startswith(b"\xff\xd8\xff") or data.startswith(b"\x89PNG\r\n\x1a\n") or (data.startswith(b"RIFF") and data[8:12]==b"WEBP")):
            return {"error":"图片格式不支持"},400
        try:
            # Tesseract receives the image via stdin and returns text via stdout.
            result=subprocess.run(["tesseract","stdin","stdout","-l","chi_sim+eng","--psm","6"],
                                  input=data,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                                  timeout=18,check=True,env={**os.environ,"OMP_THREAD_LIMIT":"1"})
        except (OSError,subprocess.SubprocessError):
            return {"error":"识别暂不可用，请手动填写"},503
        recognized=result.stdout.decode("utf-8",errors="replace").strip()[:8000]
        # Suggest only an unambiguous labelled total; never fabricate line quantities or prices.
        totals=set()
        for line in recognized.splitlines():
            m=re.search(r"(?:实付|实收|应付|付款金额|合计|总计)\s*[:：]?\s*[¥￥]?\s*(\d{1,7}(?:\.\d{1,2})?)\s*元?\s*$",line)
            if m:
                totals.add(m.group(1))
        total=next(iter(totals)) if len(totals)==1 else None
        return {"text":recognized,"total":total}

    def save_pending_attachment():
        f=request.files.get("attachment")
        if not f or not f.filename: return None
        return handoff.store(folder,f.read(8*1024*1024+1))

    def rows_form(c=None,allow_custom=False,recipe_only=False):
        ids=request.form.getlist("item")
        amounts=request.form.getlist("qty")
        categories=request.form.getlist("category")
        if len(ids)!=len(amounts) or (categories and len(ids)!=len(categories)) or len(ids)>30: raise ValueError("明细格式错误")
        extras={k:request.form.getlist(k) for k in ("raw_name","raw_unit","buy_qty","buy_amount")}
        if any(v and len(v)!=len(ids) for v in extras.values()): raise ValueError("原料明细格式错误")
        def extra(k,i): return extras[k][i].strip() if extras[k] else ""
        rows=[]; purchases=[]
        for i,(item,q) in enumerate(zip(ids,amounts)):
            if not item and not q and not any(extra(k,i) for k in ("raw_name","buy_qty","buy_amount")): continue
            if not item or not q: raise ValueError("请完整填写食材及使用数量")
            if item=="__custom__":
                if not allow_custom: raise ValueError("请从食材中选择")
                item=inventory.ensure_item(c,extra("raw_name",i),extra("raw_unit",i),"raw")
            item=int(item)
            buyq,buyamount=extra("buy_qty",i),extra("buy_amount",i)
            if buyq or buyamount:
                if not allow_custom or recipe_only: raise ValueError("仅保存配方时请勿填写采购")
                r=inventory.get_item(c,item)
                if r["kind"]!="raw" or not buyq or not buyamount: raise ValueError("补录采购须填写实际购入数量及付款金额")
                purchases.append(dict(name=r["name"],unit=r["unit"],qty=buyq,amount=core.cents(buyamount)))
            rows.append({"item":item,"qty":q,"category":categories[i] if categories else ""})
        if purchases:
            ev=inventory.purchase(c,request.form["op_token"]+":purchase",core.today(),purchases,sum(x["amount"] for x in purchases),None,g.user["id"])
            handoff.register(c,folder,ev,None)
        return rows

    @app.get("/purchases")
    def purchases():
        require("chef","manager")
        day=date_arg()
        return page("purchases",day=day,items=[dict(r) for r in db().execute("SELECT * FROM stock_items WHERE kind='raw' ORDER BY name")],daily=inventory.daily(db(),day))

    @app.post("/purchases")
    def purchase():
        require("chef","manager")
        attachment=None
        try:
            with write() as c:
                attachment=save_pending_attachment()
                action=request.form.get("action","purchase")
                token=request.form["op_token"]
                total=core.cents(request.form.get("total") or "0")
                if action=="expense": abort(403,"运营费用请在财务端登记")
                elif action=="purchase":
                    names=request.form.getlist("name"); us=request.form.getlist("unit"); qs=request.form.getlist("qty"); amounts=request.form.getlist("amount"); customs=request.form.getlist("custom_name")
                    if customs and len(customs)!=len(names): raise ValueError("采购明细格式错误")
                    names=[customs[i] if n=="__custom__" and customs else n for i,n in enumerate(names)]
                    if len({len(names),len(us),len(qs),len(amounts)})!=1 or len(names)>30: raise ValueError("采购明细格式错误")
                    lines=[]
                    for n,u,q,v in zip(names,us,qs,amounts):
                        if not n.strip() and not q and not v: continue
                        lines.append(dict(name=n.strip(),unit=u,qty=q,amount=core.cents(v)))
                    if not request.form.get("total","").strip(): total=sum(x["amount"] for x in lines)
                    ev=inventory.purchase(c,token,core.today(),lines,total,attachment,g.user["id"])
                    handoff.register(c,folder,ev,attachment)
                else: raise ValueError("无效采购操作")
            flash("已保存，库存及财务流水同步更新")
        except BaseException:
            if attachment: handoff.remove(folder,attachment)
            raise
        return redirect(url_for("purchases"))

    @app.get("/manage/expenses")
    def expenses():
        require("manager")
        month=core.valid_month(request.args.get("month",core.today()[:7]))
        a,b=core.month_days(month)
        rows=[dict(r) for r in db().execute("""SELECT e.id,e.day,e.note,e.reversed,r.amount,r.attachment,e.receipt,o.category,o.amount allocated,
           (SELECT COUNT(*) FROM operating_expenses WHERE receipt=e.receipt) months
           FROM operating_expenses o JOIN stock_events e ON e.receipt=o.receipt JOIN receipts r ON r.id=e.receipt
           WHERE o.month=? ORDER BY e.day DESC,e.id DESC""",(month,))]
        return page("expenses",month=month,rows=rows,pay_day=core.today() if month==core.today()[:7] else "",closed=bool(db().execute("SELECT 1 FROM closings WHERE month=?",(month,)).fetchone()))

    @app.post("/manage/expenses")
    def expense_save():
        require("manager")
        month=core.valid_month(request.form["month"])
        attachment=None
        try:
            with write() as c:
                if request.form.get("action")=="void":
                    inventory.void_expense(c,int(request.form["event"]),request.form.get("reason",""),g.user["id"])
                else:
                    attachment=save_pending_attachment()
                    day=core.valid_day(request.form["pay_day"])
                    category=request.form["expense_category"]
                    months=int(request.form.get("months","1")) if category=="gas" else 1
                    if day[:7]!=month: raise ValueError("付款日期须属于当前所选月份")
                    ev=inventory.expense(c,request.form["op_token"],day,category,core.cents(request.form["total"]),months,request.form["description"].strip(),attachment,g.user["id"])
                    handoff.register(c,folder,ev,attachment)
            flash("费用已更新")
        except BaseException:
            if attachment: handoff.remove(folder,attachment)
            raise
        return redirect(url_for("expenses",month=month))

    @app.get("/stock")
    def stock_page():
        require("chef","manager")
        return page("stock",items=inventory.stock(db()),recipes=[dict(r) for r in db().execute("SELECT r.*,i.name,i.unit FROM recipes r JOIN stock_items i ON i.id=r.item ORDER BY i.name")])

    @app.get("/stock/batch")
    def batch_page():
        require("chef","manager")
        recipe=None
        rid=request.args.get("recipe","")
        if rid:
            r=db().execute("SELECT r.*,i.name,i.unit FROM recipes r JOIN stock_items i ON i.id=r.item WHERE r.item=?",(int(rid),)).fetchone()
            if r: recipe=dict(r,ingredients=json.loads(r["ingredients"]))
        return page("batch",items=[dict(r) for r in db().execute("SELECT * FROM stock_items WHERE kind='raw' ORDER BY quantity DESC,name")],recipe=recipe,recipes=[dict(r) for r in db().execute("SELECT r.item,i.name FROM recipes r JOIN stock_items i ON i.id=r.item ORDER BY i.name")])

    @app.post("/stock/batch")
    def batch_save():
        require("chef","manager")
        with write() as c:
            recipe_only=request.form.get("action")=="recipe"
            rows=rows_form(c,True,recipe_only)
            if recipe_only:
                inventory.save_recipe(c,request.form["name"],request.form["unit"],request.form["output"],rows,g.user["id"])
            else:
                inventory.make_batch(c,request.form["op_token"],core.today(),request.form["name"],request.form["unit"],request.form["output"],rows,request.form.get("remember")=="1",g.user["id"])
        flash("配方已保存，未扣库存" if recipe_only else "成品已入库")
        return redirect(url_for("stock_page"))

    @app.post("/stock/recipe/delete")
    def recipe_delete():
        require("chef","manager")
        with write() as c:
            rid=int(request.form["item"])
            c.execute("DELETE FROM recipes WHERE item=?",(rid,))
            core.record(c,g.user["id"],"recipe.delete",rid)
        flash("已移除配方，不影响库存和历史账目")
        return redirect(url_for("stock_page"))

    @app.post("/manage/meal/reopen")
    def meal_reopen():
        require("manager")
        day=core.valid_day(request.form["day"]);slot=request.form["slot"]
        with write() as c: inventory.reopen_meal(c,day,slot,request.form["op_token"],request.form["reason"],g.user["id"])
        flash("已撤回餐次，重新核算后才能月结")
        return redirect(url_for("kitchen",day=day,slot=slot))

    @app.get("/kitchen/use")
    def use_page():
        require("chef","manager")
        day=date_arg();slot=request.args.get("slot","lunch")
        if slot not in core.SLOTS: abort(400)
        menu=core.get_menu(db(),day,slot)
        if not menu or not menu["published"] or menu["closed"]: raise ValueError("该餐未开放")
        done=db().execute("SELECT * FROM meal_actual WHERE day=? AND slot=?",(day,slot)).fetchone()
        movements=[]
        if done:
            movements=[dict(r) for r in db().execute("SELECT m.*,i.name,i.unit FROM stock_moves m JOIN stock_items i ON i.id=m.item WHERE m.event=? ORDER BY m.id",(done["event"],))]
        totals={}
        for r in db().execute("SELECT items FROM orders WHERE day=? AND slot=? AND state='booked'",(day,slot)):
            for k,v in json.loads(r["items"]).items(): totals[k]=totals.get(k,0)+v["q"]
        if day>core.today(): raise ValueError("未来餐次不能核算")
        historical=day<core.today()
        if historical and not done and "manager" not in g.user["roles"]: abort(403,"历史餐次由财务补录")
        if not done and db().execute("SELECT 1 FROM closings WHERE month=?",(day[:7],)).fetchone(): raise ValueError("月份已结算")
        items=[dict(r) for r in db().execute("SELECT * FROM stock_items WHERE kind='raw' OR quantity>0 OR id IN (SELECT item FROM stock_moves) ORDER BY quantity DESC,name")]
        if historical and not done:
            hist={r["item"]:r["q"] for r in db().execute("SELECT m.item,SUM(m.dq) q FROM stock_moves m JOIN stock_events e ON e.id=m.event WHERE e.day<=? GROUP BY m.item",(day,))}
            for r in items: r["quantity"]=hist.get(r["id"],0)
        suggestions=[]
        for k,name in menu["items"].items():
            previous=db().execute("""SELECT a.event FROM meal_actual a JOIN menus m ON m.day=a.day AND m.slot=a.slot
                WHERE a.day<? AND json_extract(m.items,?)=? ORDER BY a.day DESC,a.event DESC LIMIT 1""",(day,'$.'+k,name)).fetchone()
            if previous:
                for r in db().execute("SELECT item,-SUM(dq) q FROM stock_moves WHERE event=? AND category=? GROUP BY item",(previous["event"],k)):
                    suggestions.append(dict(item=r["item"],category=k,qty=inventory.show_qty(r["q"])))
        return page("use",day=day,slot=slot,menu=menu,items=items,done=done,movements=movements,totals=totals,historical=historical,suggestions=suggestions,locked=bool(db().execute("SELECT 1 FROM closings WHERE month=?",(day[:7],)).fetchone()))

    @app.post("/kitchen/use")
    def use_save():
        require("chef","manager")
        day=core.valid_day(request.form["day"]);slot=request.form["slot"]
        if request.form.get("free_checked")!="1": raise ValueError("请确认厨师免费餐用量")
        free={k:core.half_units(request.form.get("free_"+k,"0") or "0") for k in core.CATS if request.form.get("free_"+k,"0") not in ("","0")}
        historical=day<core.today()
        if historical and "manager" not in g.user["roles"]: abort(403,"历史餐次由财务补录")
        if historical and any(request.form.getlist("buy_qty")): raise ValueError("历史补录不能使用今天的采购，请核对历史库存")
        with write() as c:
            inventory.finish_meal(c,request.form["op_token"],day,slot,rows_form(c,True),free,request.form.get("reason",""),g.user["id"],historical=historical)
        flash("本餐已完成，库存和食材费用已同步")
        return redirect(url_for("kitchen",day=day,slot=slot))

    @app.post("/stock/discard")
    def stock_discard():
        require("manager")
        if request.form.get("verified")!="1": raise ValueError("请核实为正常损耗；不明库存差异不得销账")
        with write() as c:
            inventory.discard(c,request.form["op_token"],core.today(),int(request.form["item"]),request.form["qty"],request.form["reason"],g.user["id"])
        flash("已登记经核实的正常损耗，月底计入公共费用")
        return redirect(url_for("stock_page"))

    @app.get("/manage/daily")
    def daily_page():
        require("manager")
        day=date_arg()
        return page("daily",day=day,daily=inventory.daily(db(),day))

    @app.post("/manage/reverse")
    def reverse():
        require("manager")
        with write() as c:
            inventory.reverse_latest(c,request.form["op_token"],int(request.form["event"]),request.form["reason"],g.user["id"])
        flash("已追加撤销流水")
        return redirect(url_for("daily_page"))

    @app.get("/receipt/<int:rid>")
    def receipt(rid):
        require("chef","manager")
        if "manager" not in g.user["roles"] and not db().execute("SELECT 1 FROM stock_events WHERE receipt=? AND kind='purchase' AND reversed=0",(rid,)).fetchone(): abort(403)
        r=db().execute("SELECT attachment FROM receipts WHERE id=? AND void=0",(rid,)).fetchone()
        if not r or not r["attachment"]: abort(404)
        if handoff.PATH.fullmatch(r["attachment"]):
            row=db().execute("SELECT w.*,r.actor FROM weekly_receipts w JOIN receipts r ON r.id=w.receipt WHERE w.receipt=?",(rid,)).fetchone()
            if not row or (not handoff.allowed(g.user) and row["actor"]!=g.user["id"]): abort(403)
            raw=handoff.read(folder,row["name"],row["sha"])
            mime={"jpg":"image/jpeg","png":"image/png","webp":"image/webp"}[row["name"].rsplit(".",1)[1]]
            return app.response_class(raw,mimetype=mime)
        return send_from_directory(uploads,r["attachment"])

    @app.get("/manage/receipt-handoff")
    def receipt_handoff_page():
        require("manager")
        if not handoff.allowed(g.user): abort(403)
        return page("receipt_handoff",batches=handoff.state(db(),g.user))

    @app.get("/manage/receipt-handoff/<bid>/<int:part>")
    def receipt_handoff_download(bid,part):
        require("manager")
        if not handoff.allowed(g.user): abort(403)
        with write() as c:
            raw=handoff.package(c,folder,g.user,bid,part)
            handoff.downloaded(c,g.user,bid,part)
        return app.response_class(raw,mimetype="application/zip",headers={"Content-Disposition":f"attachment; filename=meal-receipts-{bid}-{part}.zip"})

    @app.post("/manage/receipt-handoff/<bid>/ack")
    def receipt_handoff_ack(bid):
        require("manager")
        if not handoff.allowed(g.user): abort(403)
        with write() as c:
            handoff.acknowledge(c,g.user,bid,request.form.get("saved")=="1")
            handoff.mark_cleanup(c)
        with write() as c: handoff.finish_cleanup(c,folder)
        flash("已确认移交，未清理成功的凭证将自动重试")
        return redirect(url_for("receipt_handoff_page"))

    @app.get("/ledger")
    def ledger():
        if "manager" in g.user["roles"]: return redirect(url_for("manage",month=request.args.get("month",core.today()[:7])))
        if "chef" in g.user["roles"] and "manager" not in g.user["roles"]: return redirect(url_for("kitchen"))
        month=core.valid_month(request.args.get("month",core.today()[:7]))
        a,b=core.month_days(month)
        closed=db().execute("SELECT 1 FROM closings WHERE month=?",(month,)).fetchone()
        bill=db().execute("SELECT * FROM bills WHERE month=? AND person=?",(month,g.user["id"])).fetchone()
        own=dict(bill,details=json.loads(bill["details"])) if bill else None
        if not closed:
            own=next((p for p in core.preview(db(),month)["rows"] if p["person"]==g.user["id"]),None)
        history=db().execute("SELECT month,total,paid FROM bills WHERE person=? ORDER BY month DESC",(g.user["id"],)).fetchall()
        public=db().execute("SELECT r.id,r.day,r.description,r.amount,NULL attachment FROM receipts r JOIN stock_events e ON e.receipt=r.id WHERE r.day>=? AND r.day<? AND r.void=0 AND e.kind='purchase' ORDER BY r.day DESC",(a,b)).fetchall()
        result,_=core.month_result(db(),month)
        trace=next((p for p in result["rows"] if p["person"]==g.user["id"]),None)
        return page("ledger",month=month,closed=bool(closed),own=own,history=history,public=public,trace=trace,summary=result.get("costs"),future_orders=result.get("future_orders",0))

    @app.get("/history")
    def history():
        if app.config["DEMO"] or not legacy.available(folder): abort(404)
        manager="manager" in g.user["roles"]
        if "chef" in g.user["roles"] and not manager: abort(403)
        month=core.valid_month(request.args.get("month","2026-12"))
        data=legacy.history(folder,month,g.user["id"],manager)
        return page("history",month=month,archive=data)

    @app.get("/history/photo/<path:filename>")
    def history_photo(filename):
        if app.config["DEMO"] or not legacy.available(folder): abort(404)
        manager="manager" in g.user["roles"]
        if "chef" in g.user["roles"] and not manager: abort(403)
        if not legacy.photo_allowed(folder,filename,g.user["id"],manager): abort(403)
        return send_from_directory(folder/"legacy"/"uploads",filename)

    @app.get("/costs")
    def cost_overview():
        require("manager")
        month=core.valid_month(request.args.get("month",core.today()[:7]))
        result,closed=core.month_result(db(),month)
        return page("costs",month=month,result=result,closed=closed)

    @app.get("/api/costs")
    def cost_api():
        require("manager")
        month=core.valid_month(request.args.get("month",core.today()[:7]))
        result,closed=core.month_result(db(),month)
        return {"month":month,"closed":closed,"costs":result["costs"],"issues":result["issues"]}

    @app.post("/costs/salary")
    def salary():
        require("manager")
        month=core.valid_month(request.form["month"])
        amount=core.cents(request.form["amount"])
        with write() as c:
            core.confirm_salary(c,month,amount,g.user["id"],request.form.get("reason",""))
        flash("工资调整已保存")
        return redirect(url_for("cost_overview",month=month))

    @app.get("/manage/person")
    def person_bill():
        require("manager")
        month=core.valid_month(request.args.get("month",core.today()[:7]))
        result,closed=core.month_result(db(),month)
        own=next((p for p in result["rows"] if p["person"]==request.args.get("person")),None)
        if not own: abort(404)
        return page("person_bill",month=month,closed=closed,own=own,trace=own,summary=result.get("costs"))

    @app.get("/manage")
    def manage():
        require("manager")
        month=core.valid_month(request.args.get("month",core.today()[:7]))
        result,closed=core.month_result(db(),month)
        bills={r["person"]:dict(r) for r in db().execute("SELECT * FROM bills WHERE month=?",(month,))}
        return page("manage",month=month,closed=closed,result=result,bills=bills,show_checks=month<core.today()[:7] or request.args.get("check")=="1",
                    received=sum(r["total"] for r in bills.values() if r["paid"]),
                    any_paid=any(r["paid"] for r in bills.values()),
                    daily=inventory.daily(db(),core.today()),current_stock=sum(r["value"] for r in inventory.stock(db())),config={**{k:core.setting(db(),k) for k in core.DEFAULTS},"salary_cents": core.salary_base(db(),month)})

    @app.post("/manage/close")
    def close_month():
        require("manager")
        month=core.valid_month(request.form["month"])
        if request.form.get("confirm")!="1": raise ValueError("请确认锁定账单")
        with write() as c: core.close_month(c,month,g.user["id"])
        flash("账单已发布并锁定")
        return redirect(url_for("manage",month=month))

    @app.post("/manage/reopen")
    def reopen():
        require("manager")
        month=core.valid_month(request.form["month"])
        if request.form.get("confirm")!="1": raise ValueError("请确认撤销月结")
        with write() as c: core.reopen_month(c,month,g.user["id"],request.form.get("reason",""))
        flash("已撤销未收款账单，旧快照已归档")
        return redirect(url_for("manage",month=month))

    @app.post("/manage/paid")
    def paid():
        require("manager")
        month=core.valid_month(request.form["month"])
        with write() as c:
            core.mark_paid(c,month,request.form["person"],g.user["id"],request.form["paid"]=="1",request.form.get("reason",""))
        flash("收款状态已更新")
        return redirect(url_for("manage",month=month))

    @app.post("/manage/paid-batch")
    def paid_batch():
        require("manager")
        month=core.valid_month(request.form["month"])
        people=set(request.form.getlist("person"))
        if not people or g.user["id"] in people or request.form.get("confirm")!="1": raise ValueError("请选择已实际到账的他人账单并确认")
        with write() as c:
            for person in sorted(people):
                core.mark_paid(c,month,person,g.user["id"],True,"批量核对到账")
        flash("已确认所选账单到账")
        return redirect(url_for("manage",month=month))

    @app.post("/manage/settings")
    def settings():
        require("manager")
        month=core.valid_month(request.form.get("month",core.today()[:7]))
        with write() as c:
            core.check_open(c,month+"-01" if not core.setting(c,"go_live").startswith(month) else core.setting(c,"go_live"))
            for k in ("lunch_cutoff","dinner_cutoff"):
                v=request.form[k]
                if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d",v): raise ValueError("时间格式错误")
                c.execute("UPDATE settings SET value=? WHERE key=?",(v,k))
            if request.form.get("salary_base") and core.cents(request.form["salary_base"])!=core.salary_base(c,month):
                if c.execute("SELECT 1 FROM settings WHERE key=?",("salary:"+month,)).fetchone(): raise ValueError("该月工资已核定，调整请使用工资页面")
                c.execute("INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",("salary_base:"+month,str(core.cents(request.form["salary_base"]))))
            core.record(c,g.user["id"],"settings.update",month)
        flash("设置已保存")
        return redirect(url_for("manage",month=month))

    @app.get("/manage/audit")
    def audit():
        require("manager")
        rows=db().execute("SELECT a.*,p.name FROM audit a LEFT JOIN people p ON p.id=a.actor ORDER BY a.id DESC LIMIT 200").fetchall()
        return page("audit",rows=rows)

    @app.get("/manage/export")
    def export():
        require("manager")
        import csv,io
        month=core.valid_month(request.args.get("month",core.today()[:7]))
        rows=db().execute("SELECT * FROM bills WHERE month=? ORDER BY name",(month,)).fetchall()
        if not db().execute("SELECT 1 FROM closings WHERE month=?",(month,)).fetchone(): raise ValueError("请先完成月结")
        out=io.StringIO()
        w=csv.writer(out)
        w.writerow(["月份","员工","食材餐费","公共成本","应收","收款"])
        for r in rows:
            name=r["name"]
            if name.startswith(("=","+","-","@","\t","\r")): name="'"+name
            w.writerow([month,name,core.money(r["food"]),core.money(r["common"]),core.money(r["total"]),"已收" if r["paid"] else "待收"])
        return app.response_class("\ufeff"+out.getvalue(),mimetype="text/csv",
            headers={"Content-Disposition":"attachment; filename=meal-"+month+".csv"})

    @app.errorhandler(ValueError)
    def invalid(e):
        if hasattr(g,"user"): return page("error",message=str(e)),400
        return str(e),400

    @app.errorhandler(HTTPException)
    def http_error(e):
        if hasattr(g,"user"): return page("error",message=e.description),e.code
        return render_template("error.html",message=e.description),e.code

    return app

if __name__=="__main__":
    create_app().run(host="127.0.0.1",port=int(os.environ.get("MEAL_PORT","8087")),debug=False)
