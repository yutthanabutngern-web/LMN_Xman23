"""
Winder 4M1E หน้างาน - เว็บเซิร์ฟเวอร์ (Flask + SQLite)

- GET  /            หน้าเว็บสำหรับตรวจ/บันทึกหน้างาน
- GET  /board       หน้าแสดงข้อมูลล่าสุด (เปิดค้างบนจอ/ทีวีได้ รีเฟรชเอง)
- GET  /api         ข้อมูลทั้งหมด (JSON)
- POST /api         เพิ่ม/ลบ/แก้ข้อมูล (หน้าเว็บเรียกเอง)
- GET  /export.csv  ดาวน์โหลดบันทึกม้วนทั้งหมดเป็น CSV

ตั้งรหัสทีม (ไม่บังคับ) ด้วยตัวแปรสภาพแวดล้อม TEAM_TOKEN
ตั้งตำแหน่งไฟล์ฐานข้อมูลด้วย DB_PATH (ค่าเริ่มต้น: data.sqlite3 ข้างไฟล์นี้)
"""
import csv
import hmac
import io
import json
import os
import re
import sqlite3

from flask import Flask, Response, g, jsonify, request

BASE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("DB_PATH", os.path.join(BASE, "data.sqlite3"))
TOKEN = os.environ.get("TEAM_TOKEN", "")

REC_KEYS = ["id", "ts", "date", "time", "shift", "op", "job", "core", "shaft", "ul", "occ",
            "sym", "pos", "tim", "dia", "len", "ls", "ws", "ten", "prs", "pat", "tmp", "hum", "air", "note"]
REC_TH = ["id", "ts", "วันที่", "เวลา", "กะ", "ผู้ปฏิบัติงาน", "ใบสั่งงาน/ล็อตฟิล์ม", "ล็อตแกนกระดาษ", "แกน",
          "Upper/Lower", "เกิดอาการ?", "ลักษณะอาการ", "ตำแหน่ง", "จังหวะที่เกิด", "Ø ม้วน (mm)", "ความยาว (m)",
          "Line speed", "Winder speed", "Tension (N)", "Press (N)", "Pattern", "อุณหภูมิ", "ความชื้น",
          "แรงดันลม", "หมายเหตุ"]
ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 200 * 1024


def db():
    if "db" not in g:
        con = sqlite3.connect(DB_PATH, timeout=20)
        con.row_factory = sqlite3.Row
        g.db = con
    return g.db


@app.teardown_appcontext
def close_db(_exc):
    con = g.pop("db", None)
    if con is not None:
        con.close()


def init_db():
    con = sqlite3.connect(DB_PATH, timeout=20)
    try:
        try:
            con.execute("PRAGMA journal_mode=WAL")
        except sqlite3.DatabaseError:
            pass
        con.execute("CREATE TABLE IF NOT EXISTS records (id TEXT PRIMARY KEY, ts INTEGER NOT NULL, data TEXT NOT NULL)")
        con.execute("CREATE TABLE IF NOT EXISTS checks (id TEXT PRIMARY KEY, s TEXT, n TEXT, t INTEGER, by TEXT)")
        con.execute("CREATE INDEX IF NOT EXISTS records_ts ON records (ts DESC)")
        con.commit()
    finally:
        con.close()


init_db()


def authed(body=None):
    if not TOKEN:
        return True
    given = request.args.get("token", "")
    if not given and isinstance(body, dict):
        given = str(body.get("token", ""))
    return hmac.compare_digest(given.encode("utf-8"), TOKEN.encode("utf-8"))


def clean(v, limit=500):
    return "" if v is None else str(v)[:limit]


def state():
    con = db()
    records = []
    for row in con.execute("SELECT data FROM records ORDER BY ts DESC"):
        try:
            records.append(json.loads(row["data"]))
        except ValueError:
            continue
    checks = {}
    for row in con.execute("SELECT id, s, n, t, by FROM checks"):
        checks[row["id"]] = {"id": row["id"], "s": row["s"] or "", "n": row["n"] or "",
                             "t": str(row["t"] or 0), "by": row["by"] or ""}
    return {"ok": True, "records": records, "checks": checks}


@app.after_request
def no_cache(resp):
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.get("/")
def index():
    with open(os.path.join(BASE, "index.html"), encoding="utf-8") as f:
        html = f.read()
    return Response(html, mimetype="text/html")


@app.get("/healthz")
def healthz():
    return "ok"


@app.get("/api")
def api_get():
    if not authed():
        return jsonify({"ok": False, "error": "token"}), 401
    return jsonify(state())


@app.post("/api")
def api_post():
    body = request.get_json(force=True, silent=True)
    if not isinstance(body, dict):
        return jsonify({"ok": False, "error": "json"}), 400
    if not authed(body):
        return jsonify({"ok": False, "error": "token"}), 401
    op = body.get("a")
    con = db()
    if op == "add":
        rec = body.get("rec")
        if not isinstance(rec, dict) or not ID_RE.match(clean(rec.get("id"))):
            return jsonify({"ok": False, "error": "rec"}), 400
        out = {k: clean(rec.get(k), 2000 if k == "note" else 200) for k in REC_KEYS}
        try:
            ts = int(float(out["ts"]))
        except ValueError:
            return jsonify({"ok": False, "error": "ts"}), 400
        con.execute("INSERT OR IGNORE INTO records (id, ts, data) VALUES (?,?,?)",
                    (out["id"], ts, json.dumps(out, ensure_ascii=False)))
    elif op == "del":
        rid = clean(body.get("id"))
        if not ID_RE.match(rid):
            return jsonify({"ok": False, "error": "id"}), 400
        con.execute("DELETE FROM records WHERE id = ?", (rid,))
    elif op == "chk":
        cid = clean(body.get("id"))
        status = clean(body.get("s"))
        if not ID_RE.match(cid) or status not in ("", "ok", "bad"):
            return jsonify({"ok": False, "error": "chk"}), 400
        try:
            t = int(float(body.get("t") or 0))
        except ValueError:
            t = 0
        con.execute(
            "INSERT INTO checks (id, s, n, t, by) VALUES (?,?,?,?,?) "
            "ON CONFLICT(id) DO UPDATE SET s=excluded.s, n=excluded.n, t=excluded.t, by=excluded.by "
            "WHERE excluded.t >= checks.t",
            (cid, status, clean(body.get("n"), 2000), t, clean(body.get("by"), 100)))
    else:
        return jsonify({"ok": False, "error": "op"}), 400
    con.commit()
    return jsonify({"ok": True})


@app.get("/export.csv")
def export_csv():
    if not authed():
        return Response("token", status=401)
    buf = io.StringIO()
    buf.write("\ufeff")
    w = csv.writer(buf)
    w.writerow(REC_TH)
    for r in reversed(state()["records"]):
        w.writerow([r.get(k, "") for k in REC_KEYS])
    return Response(buf.getvalue(), mimetype="text/csv; charset=utf-8",
                    headers={"Content-Disposition": "attachment; filename=winder_records.csv"})


BOARD = r"""<!doctype html><html lang="th"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Winder 4M1E บอร์ดข้อมูลสด</title>
<style>
:root{color-scheme:light dark;--bg:#F1F3F0;--sf:#fff;--ink:#15201B;--mu:#58645E;--ln:#D3D9D4;--bad:#B8350B;--ok:#1D7A3C}
@media (prefers-color-scheme:dark){:root{--bg:#0F1613;--sf:#18221E;--ink:#E7EEE9;--mu:#9AA8A0;--ln:#2C3A34;--bad:#FF9A73;--ok:#6FD08A}}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.5 "IBM Plex Sans Thai","Noto Sans Thai",Tahoma,sans-serif;padding:16px}
h1{font-size:1.2rem;margin:0}.mu{color:var(--mu);font-size:.9rem}
.kpi{display:flex;gap:12px;flex-wrap:wrap;margin:14px 0}
.k{background:var(--sf);border:1px solid var(--ln);border-radius:10px;padding:10px 16px;min-width:120px}
.k b{display:block;font-size:1.8rem;line-height:1.2}
.wrap{overflow-x:auto;background:var(--sf);border:1px solid var(--ln);border-radius:10px}
table{border-collapse:collapse;width:100%;font-size:.92rem}
th,td{padding:8px 10px;border-bottom:1px solid var(--ln);text-align:left;white-space:nowrap}
th{color:var(--mu);font-size:.8rem}
.bad{color:var(--bad);font-weight:700}.ok{color:var(--ok);font-weight:700}
</style></head><body>
<h1>Winder 4M1E บอร์ดข้อมูลสด</h1>
<div class="mu" id="st">กำลังโหลด…</div>
<div class="kpi" id="kpi"></div>
<div class="wrap"><table id="t"></table></div>
<script>
var tok=new URLSearchParams(location.search).get("token")||"";
function el(t,c,x){var e=document.createElement(t);if(c)e.className=c;if(x!=null)e.textContent=x;return e;}
function rate(rs,key,val){var a=rs.filter(function(r){return r[key]===val;});return a.length?a.filter(function(r){return r.occ==="เกิด";}).length+"/"+a.length:"-";}
function load(){fetch("/api?token="+encodeURIComponent(tok)+"&t="+Date.now()).then(function(r){return r.json();}).then(function(j){
  if(!j.ok){document.getElementById("st").textContent="รหัสทีมไม่ถูกต้อง (ใส่ ?token=รหัส ท้ายลิงก์)";return;}
  var rs=j.records,occ=rs.filter(function(r){return r.occ==="เกิด";}).length;
  var chk=Object.keys(j.checks),bad=chk.filter(function(k){return j.checks[k].s==="bad";}).length;
  var k=document.getElementById("kpi");k.textContent="";
  [["ม้วนที่บันทึก",rs.length],["เกิดอาการ",occ],["อัตรา",rs.length?Math.round(occ/rs.length*100)+"%":"-"],["แกน A",rate(rs,"shaft","A")],["แกน B",rate(rs,"shaft","B")],["Upper",rate(rs,"ul","Upper")],["Lower",rate(rs,"ul","Lower")],["จุดตรวจผิดปกติ",bad]].forEach(function(x){var d=el("div","k");d.appendChild(el("span","mu",x[0]));d.appendChild(el("b",null,String(x[1])));k.appendChild(d);});
  var t=document.getElementById("t");t.textContent="";var h=el("tr");
  ["วันที่","เวลา","กะ","ผู้บันทึก","แกน","U/L","ผล","อาการ","ตำแหน่ง","จังหวะ","Ø mm","ยาว m","Tension","Press","Pattern","หมายเหตุ"].forEach(function(x){h.appendChild(el("th",null,x));});t.appendChild(h);
  rs.slice(0,40).forEach(function(r){var tr=el("tr");
    [r.date,r.time,r.shift,r.op,r.shaft,r.ul,null,r.sym,r.pos,r.tim,r.dia,r.len,r.ten,r.prs,r.pat,r.note].forEach(function(v,i){
      var td=el("td",i===6?(r.occ==="เกิด"?"bad":"ok"):null,i===6?(r.occ==="เกิด"?"เกิด":"ไม่เกิด"):(v||""));tr.appendChild(td);});t.appendChild(tr);});
  var d=new Date();document.getElementById("st").textContent="อัปเดตล่าสุด "+d.toLocaleTimeString("th-TH")+" · รีเฟรชอัตโนมัติทุก 15 วินาที · แสดง 40 ม้วนล่าสุด";
}).catch(function(){document.getElementById("st").textContent="เชื่อมต่อเซิร์ฟเวอร์ไม่ได้ จะลองใหม่";});}
load();setInterval(load,15000);
</script></body></html>"""


@app.get("/board")
def board():
    return Response(BOARD, mimetype="text/html")


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "5000")))
