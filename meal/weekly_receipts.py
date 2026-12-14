"""Weekly private receipt handoff. Only V2.11 receipts participate."""
import csv
import hashlib
import io
import json
import os
import re
import secrets
import subprocess
import zipfile
from contextlib import closing
from datetime import datetime, timedelta, time
from pathlib import Path
import core

LIMIT=16_000_000
PATH=re.compile(r"p_[a-f0-9]{40}\.(jpg|png|webp)")
SCHEMA="""
CREATE TABLE IF NOT EXISTS weekly_receipts(receipt INTEGER PRIMARY KEY REFERENCES receipts(id),
 name TEXT,sha TEXT NOT NULL,size INTEGER NOT NULL,created TEXT NOT NULL,batch TEXT,part INTEGER,
 snapshot TEXT,purge TEXT NOT NULL DEFAULT 'held');
CREATE TABLE IF NOT EXISTS weekly_batches(id TEXT PRIMARY KEY,cutoff TEXT NOT NULL,created TEXT NOT NULL,
 parts INTEGER NOT NULL,summary TEXT NOT NULL,ack_by TEXT,ack_at TEXT);
CREATE TABLE IF NOT EXISTS weekly_downloads(batch TEXT,part INTEGER,person TEXT,at TEXT,PRIMARY KEY(batch,part,person));
CREATE TABLE IF NOT EXISTS weekly_notices(batch TEXT,person TEXT,state TEXT NOT NULL DEFAULT 'pending',
 attempts INTEGER NOT NULL DEFAULT 0,updated TEXT,PRIMARY KEY(batch,person));
"""
def init(c):
    c.executescript(SCHEMA)
def recipients():
    return {x.strip() for x in os.getenv("MEAL_RECEIPT_RECIPIENTS","").split(",") if x.strip()}
def allowed(user):
    return "manager" in user.get("roles",[]) and user.get("id") in recipients()
def roots(folder):
    folder=Path(folder)
    primary=folder/"receipt_pending"
    recovery=Path(os.getenv("MEAL_RECEIPT_RECOVERY_DIR",str(folder/"receipt_recovery")))
    if primary.resolve()==recovery.resolve(): raise ValueError("凭证恢复目录不可与暂存目录相同")
    return primary,recovery
def path_at(root,name):
    if not PATH.fullmatch(name or ""): raise ValueError("凭证路径异常")
    return root/name
def atomic(path,raw):
    path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    tmp=path.with_name(path.name+".tmp-"+secrets.token_hex(8))
    try:
        with tmp.open("xb") as f:
            os.chmod(tmp,0o600)
            f.write(raw); f.flush(); os.fsync(f.fileno())
        os.replace(tmp,path)
    finally: tmp.unlink(missing_ok=True)
def store(folder,raw):
    if not raw or len(raw)>8*1024*1024: raise ValueError("图片须小于8MB")
    if raw.startswith(b"\xff\xd8\xff"): ext="jpg"
    elif raw.startswith(b"\x89PNG\r\n\x1a\n"): ext="png"
    elif raw.startswith(b"RIFF") and raw[8:12]==b"WEBP": ext="webp"
    else: raise ValueError("凭证仅支持 JPG、PNG、WebP")
    name="p_"+secrets.token_hex(20)+"."+ext
    try:
        for root in reversed(roots(folder)): atomic(path_at(root,name),raw)
    except BaseException:
        remove(folder,name)
        raise
    return name
def remove(folder,name):
    if name:
        for root in roots(folder): path_at(root,name).unlink(missing_ok=True)
def read(folder,name,sha):
    for root in roots(folder):
        p=path_at(root,name)
        if p.is_file():
            data=p.read_bytes()
            if hashlib.sha256(data).hexdigest()==sha: return data
    raise ValueError("凭证缺失或校验失败，不能移交")
def register(c,folder,event,name):
    r=c.execute("SELECT r.* FROM receipts r JOIN stock_events e ON e.receipt=r.id WHERE e.id=?",(event,)).fetchone()
    raw=path_at(roots(folder)[0],name).read_bytes() if name else b""
    c.execute("INSERT INTO weekly_receipts(receipt,name,sha,size,created) VALUES(?,?,?,?,?)",
        (r["id"],name,hashlib.sha256(raw).hexdigest() if name else "",len(raw),r["created"]))
def cutoff_for(at):
    if at.tzinfo is None: at=at.replace(tzinfo=core.TZ)
    at=at.astimezone(core.TZ)
    end=datetime.combine(at.date()+timedelta(days=(6-at.weekday())%7),time(21),core.TZ)
    return end+timedelta(days=7) if at>=end else end
def snapshot(c,row):
    r=c.execute("""SELECT r.*,e.id event,e.kind,e.note FROM receipts r JOIN stock_events e ON e.receipt=r.id
        WHERE r.id=? AND e.kind IN ('purchase','expense')""",(row["receipt"],)).fetchone()
    if not r: raise ValueError("凭证对应账目不存在")
    lines=[dict(x) for x in c.execute("""SELECT i.name,i.unit,m.dq qty,m.dv amount
        FROM stock_moves m JOIN stock_items i ON i.id=m.item WHERE m.event=? AND m.dq>0 ORDER BY m.id""",(r["event"],))]
    expenses=[dict(x) for x in c.execute("SELECT month,category,amount FROM operating_expenses WHERE receipt=? ORDER BY month",(r["id"],))]
    return dict(receipt=r["id"],day=r["day"],created=row["created"],actor=r["actor"],kind=r["kind"],amount=r["amount"],description=r["description"],void=bool(r["void"]),lines=lines,expenses=expenses,name=row["name"],sha=row["sha"])
def make_batches(c,folder,now):
    groups={}
    for r in c.execute("SELECT * FROM weekly_receipts WHERE batch IS NULL ORDER BY created,receipt").fetchall():
        end=cutoff_for(datetime.fromisoformat(r["created"]))
        if end<=now: groups.setdefault(end,[]).append(r)
    for end,rows in sorted(groups.items()):
        prefix=end.strftime("%Y%m%d")
        n=c.execute("SELECT COUNT(*) FROM weekly_batches WHERE cutoff=?",(end.isoformat(),)).fetchone()[0]
        bid=prefix if not n else prefix+"-"+str(n+1)
        part=1; used=0; count=0; photos=0; total=0; daily={}; cats={}
        for r in rows:
            s=snapshot(c,r)
            if r["name"]:
                read(folder,r["name"],r["sha"])
                photos+=1
            if count and (used+r["size"]>LIMIT or count>=100): part+=1; used=0; count=0
            used+=r["size"]; count+=1
            if not s["void"]:
                total+=s["amount"]
                day=s["day"]; daily[day]=daily.get(day,0)+s["amount"]
                kind="食材采购" if s["kind"]=="purchase" else "运营费用"
                cats[kind]=cats.get(kind,0)+s["amount"]
            c.execute("UPDATE weekly_receipts SET batch=?,part=?,snapshot=? WHERE receipt=?",
                (bid,part,core.dump(s),r["receipt"]))
        summary=dict(count=len(rows),photos=photos,total=total,daily=daily,categories=cats)
        c.execute("INSERT INTO weekly_batches(id,cutoff,created,parts,summary) VALUES(?,?,?,?,?)",
            (bid,end.isoformat(),core.stamp(),part,core.dump(summary)))
def state(c,user):
    if not allowed(user): return []
    out=[]
    for r in c.execute("SELECT * FROM weekly_batches ORDER BY cutoff DESC,id DESC"):
        b=dict(r);b["summary"]=json.loads(b["summary"])
        b["downloaded"]=[x[0] for x in c.execute("SELECT part FROM weekly_downloads WHERE batch=? AND person=? ORDER BY part",(b["id"],user["id"]))]
        b["purged"]=c.execute("SELECT COUNT(*) FROM weekly_receipts WHERE batch=? AND name IS NOT NULL AND purge='purged'",(b["id"],)).fetchone()[0]
        out.append(b)
    return out
def get_batch(c,bid):
    b=c.execute("SELECT * FROM weekly_batches WHERE id=?",(bid,)).fetchone()
    if not b: raise ValueError("凭证移交批次不存在")
    return b
def csv_bytes(header,rows):
    def safe(v):
        s=str(v if v is not None else "")
        return "'"+s if s.lstrip().startswith(("=","+","-","@")) else s
    out=io.StringIO(newline="");w=csv.writer(out);w.writerow(header)
    w.writerows([safe(v) for v in row] for row in rows)
    return ("\ufeff"+out.getvalue()).encode()
def package(c,folder,user,bid,part):
    if not allowed(user): raise PermissionError("无凭证移交权限")
    b=get_batch(c,bid)
    if b["ack_at"] or not 1<=part<=b["parts"]: raise ValueError("该分包不可下载")
    rows=c.execute("SELECT * FROM weekly_receipts WHERE batch=? AND part=? ORDER BY receipt",(bid,part)).fetchall()
    out=io.BytesIO();detail=[];lines=[];manifest=[]
    with zipfile.ZipFile(out,"w",compression=zipfile.ZIP_DEFLATED,compresslevel=3) as z:
        for r in rows:
            s=json.loads(r["snapshot"]); name=""
            if r["name"]:
                name=s["day"]+"/"+str(s["receipt"])+"_"+r["name"]
                z.writestr(name,read(folder,r["name"],r["sha"]))
            detail.append([s["day"],s["created"],s["receipt"],s["actor"],s["kind"],s["description"],core.money(s["amount"]),"已撤销" if s["void"] else "有效",name,s["sha"]])
            for x in s["lines"]:
                lines.append([s["day"],s["receipt"],x["name"],x["qty"]/1000,x["unit"],core.money(x["amount"])])
            for x in s["expenses"]:
                lines.append([s["day"],s["receipt"],x["category"]+" "+x["month"],"","",core.money(x["amount"])])
            manifest.append(dict(receipt=s["receipt"],path=name,sha=s["sha"],snapshot=s))
        summary=json.loads(b["summary"])
        z.writestr("每日凭证明细.csv",csv_bytes(["业务日期","登记时间","凭证编号","经办人ID","类型","说明","实付金额","状态","原件路径","SHA256"],detail))
        z.writestr("采购及费用明细.csv",csv_bytes(["业务日期","凭证编号","食材或分摊费用","数量","单位","金额"],lines))
        z.writestr("每日费用汇总_全批次勿重复累加.csv",csv_bytes(["日期","有效实付"],[[d,core.money(v)] for d,v in sorted(summary["daily"].items())]))
        z.writestr("费用类别汇总_全批次.csv",csv_bytes(["类别","有效实付"],[[k,core.money(v)] for k,v in summary["categories"].items()]))
        z.writestr("移交清单.json",json.dumps(dict(batch=bid,part=part,parts=b["parts"],summary=summary,files=manifest),ensure_ascii=False,indent=2))
    return out.getvalue()
def downloaded(c,user,bid,part):
    if not allowed(user): raise PermissionError("无凭证移交权限")
    b=get_batch(c,bid)
    if not b["ack_at"] and 1<=part<=b["parts"]:
        c.execute("INSERT OR REPLACE INTO weekly_downloads VALUES(?,?,?,?)",(bid,part,user["id"],core.stamp()))
def acknowledge(c,user,bid,saved):
    if not allowed(user): raise PermissionError("无凭证移交权限")
    b=get_batch(c,bid)
    if b["ack_at"]: return
    if not saved or c.execute("SELECT COUNT(*) FROM weekly_downloads WHERE batch=? AND person=?",(bid,user["id"])).fetchone()[0]!=b["parts"]:
        raise ValueError("请下载全部分包并确认已实际保存")
    c.execute("UPDATE weekly_batches SET ack_by=?,ack_at=? WHERE id=?",(user["id"],core.stamp(),bid))
    core.record(c,user["id"],"receipt.handoff",bid)
def mark_cleanup(c):
    for r in c.execute("""SELECT w.*,r.attachment FROM weekly_receipts w JOIN weekly_batches b ON b.id=w.batch
        JOIN receipts r ON r.id=w.receipt WHERE b.ack_at IS NOT NULL AND w.purge='held' AND w.name IS NOT NULL""").fetchall():
        # A saved restaurant receipt is already booked; voided records are also archived.
        # Only remove the exact archived attachment, never legacy or replacement files.
        if r["attachment"]!=r["name"] or not PATH.fullmatch(r["name"]): continue
        c.execute("UPDATE receipts SET attachment=NULL WHERE id=?",(r["receipt"],))
        c.execute("UPDATE weekly_receipts SET purge='deleting' WHERE receipt=?",(r["receipt"],))
def finish_cleanup(c,folder):
    for r in c.execute("SELECT * FROM weekly_receipts WHERE purge='deleting'").fetchall():
        try: remove(folder,r["name"])
        except OSError: continue
        c.execute("UPDATE weekly_receipts SET purge='purged' WHERE receipt=?",(r["receipt"],))
def run(folder,notify=None,now=None):
    folder=Path(folder)
    with closing(core.connect(folder/"meal.db")) as c:
        init(c)
        c.execute("BEGIN IMMEDIATE")
        try:
            make_batches(c,folder,now or core.now());mark_cleanup(c)
            c.commit()
        except BaseException:
            c.rollback();raise
        with c: finish_cleanup(c,folder)
        if not notify: return
        for b in c.execute("SELECT * FROM weekly_batches WHERE ack_at IS NULL ORDER BY cutoff").fetchall():
            s=json.loads(b["summary"])
            for uid in sorted(recipients()):
                with c:
                    c.execute("INSERT OR IGNORE INTO weekly_notices(batch,person) VALUES(?,?)",(b["id"],uid))
                    n=c.execute("SELECT * FROM weekly_notices WHERE batch=? AND person=?",(b["id"],uid)).fetchone()
                    if n["state"]=="sent": continue
                    c.execute("UPDATE weekly_notices SET attempts=attempts+1,updated=? WHERE batch=? AND person=?",(core.stamp(),b["id"],uid))
                msg=f"恩万餐厅凭证周移交：{b['cutoff'][:10]} {b['cutoff'][11:16]}，{s['count']}笔账目、{s['photos']}张凭证、{b['parts']}个分包，有效实付 {core.money(s['total'])} 元。请进入餐厅→日账→每周凭证移交下载全部分包并确认保存。"
                try: ok=notify(dict(key="meal:receipts:"+b["id"]+":"+uid,person=uid,message=msg,url=os.getenv("MEAL_RECEIPT_LINK","")))
                except Exception: ok=False
                if ok:
                    with c: c.execute("UPDATE weekly_notices SET state='sent' WHERE batch=? AND person=?",(b["id"],uid))
def command_notify(payload):
    # The deployment adapter validates current finance permission, sends a private
    # message via the company notifier, and deduplicates by key. No credentials in git.
    cmd=os.getenv("MEAL_RECEIPT_NOTIFY_CMD","")
    if not cmd: return False
    p=subprocess.run([cmd],input=core.dump(payload).encode(),stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=30)
    return p.returncode==0
if __name__=="__main__":
    import argparse,fcntl,sys,time as clock
    p=argparse.ArgumentParser();p.add_argument("--data",default=os.getenv("MEAL_DATA_DIR","data"));p.add_argument("--loop",action="store_true");args=p.parse_args()
    folder=Path(args.data)
    with (folder/".receipt-worker.lock").open("a") as lock:
        try: fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError: raise SystemExit(0)
        while True:
            try:
                run(folder,command_notify if os.getenv("MEAL_RECEIPT_NOTIFY_CMD") else None)
            except Exception as exc:
                if not args.loop: raise
                print("receipt worker:",type(exc).__name__,str(exc),file=sys.stderr,flush=True)
            if not args.loop: break
            clock.sleep(60)
