# -*- coding: utf-8 -*-
"""
네이버 블로그 모니터링 (프로그램형 뷰어)
  python blog_watch.py      blogs.txt 의 블로그를 확인 → 블로그뷰어.html 갱신 후 열기
블로그 추가/삭제: blogs.txt 에 "아이디, 이름" 한 줄씩
표시 기간 변경: 아래 DAYS 숫자
"""
import html, json, os, re, sqlite3, sys, time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime

DAYS = 30   # 최근 며칠 이내 글을 뷰어에 표시할지
os.chdir(os.path.dirname(os.path.abspath(__file__)))
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36"}


def load_blogs():
    out = []
    for line in open("blogs.txt", encoding="utf-8"):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        bid, _, name = [x.strip() for x in line.partition(",")]
        out.append((bid, name or bid))
    return out


def fetch(bid):
    req = urllib.request.Request("https://rss.blog.naver.com/%s.xml" % bid, headers=UA)
    with urllib.request.urlopen(req, timeout=20) as r:
        root = ET.fromstring(r.read())
    items = []
    for it in root.iter("item"):
        g = lambda t: (it.findtext(t) or "").strip()
        try:
            dt = parsedate_to_datetime(g("pubDate")).strftime("%Y-%m-%d %H:%M")
        except Exception:
            dt = g("pubDate")
        desc = re.sub(r"<[^>]+>", " ", html.unescape(g("description")))
        items.append(dict(link=g("link").split("?")[0], title=html.unescape(g("title")), date=dt,
                          cat=html.unescape(g("category")), desc=re.sub(r"\s+", " ", desc).strip()[:300]))
    return items


# ── 특이·주의 예규/판례 별점 (제목·요약의 표현으로 판단하는 규칙 기반) ──
RULING = re.compile(r"예규|유권해석|해석|판례|판결|결정례|심판|심사|불복|대법|행정법원|고등법원|사전-\d|서면-\d|기준-\d|법규과|법령해석|재산세제과|부동산납세과|질의회신|조심\d")
STRONG = [  # 3점: 기존 해석과 충돌·변경·문제 제기
    (r"≠|기존\s*(유권)?해석(과|을|이)?\s*(다|달|반대|뒤집)|해석\s*변경|예규\s*변경|변경(된|전)\s*예규|뒤집|번복", "기존 해석과 다름/변경"),
    (r"잘못된\s*(해석|유권해석)|해석이\s*맞나요|문제점|불합리|모순|위법|무효", "해석에 대한 문제 제기"),
    (r"대법원|대법\d", "대법원 판례"),
]
MID = [  # 2점: 결론이 불리하거나 함정
    (r"불가능|불가\b|불가\)|적용\s*(불가|안\s*됨|되지\s*않|배제)|못\s*받|안\s*됩니다|수\s*없습니다|아닙니다|해당하지\s*않|해당\s*안|인정\s*(안|되지)|부인", "불리한 결론"),
    (r"추징|가산세|중과|과세됩니다|토해내|비과세\s*배제", "추징·중과 위험"),
    (r"함정|주의|조심|유의|놓치|실수|착각|오해|반드시|꼭\s*확인", "주의 환기"),
    (r"법원\s*판례|판결|행정법원|고등법원|조세심판원|심판례", "법원·심판 판단"),
]
WEAK = [  # 1점: 특이·예외·사실관계 의존
    (r"예외|특이|이례|의외|처음|최초|신설|새로\s*나온|최신", "특이·신규"),
    (r"사실관계(에\s*따라|를\s*봐야)|상황에\s*따라|다를\s*수|케이스별", "사실관계에 따라 결론 달라짐"),
    (r"심판|불복|심사청구|이의신청|경정청구|승소|인용", "불복·쟁송 사례"),
]


BOILER = re.compile(r"\[?공지\]?\s*본 포스팅은.*|본 포스팅은 신뢰할 수 있는.*|안녕하세요[^.]{0,40}(세무사|민셈|세금지킴이)[^.]{0,30}입니다\.?")


def star_of(title, desc):
    desc = BOILER.sub(" ", desc or "")          # 블로그마다 반복되는 인사말·면책 공지는 판단에서 제외
    t = (title or "") + " " + desc
    if not (RULING.search(t) or re.search(r"여부|특례|비과세|감면|중과|공제|과세|적용|판정", title or "")
            or any(re.search(rx, title or "") for rx, _ in STRONG + MID)):
        return -1, ""                       # 예규·판례 관련 글이 아니면 별점 표시 안 함
    why, lv = [], []
    for grp, pt in ((STRONG, 3), (MID, 2), (WEAK, 1)):
        for rx, label in grp:
            if re.search(rx, title or "") or re.search(rx, desc or ""):
                why.append(label)
                lv.append(pt)
    sc = max(lv) if lv else 0
    if sc and sc < 3 and len(lv) >= 2:     # 서로 다른 신호가 겹치면 한 단계 올림
        sc += 1
    return min(3, sc), ", ".join(dict.fromkeys(why))


def opendb():
    con = sqlite3.connect("seen.db")
    con.execute("CREATE TABLE IF NOT EXISTS seen(link TEXT PRIMARY KEY, blog TEXT, title TEXT, date TEXT, first_seen TEXT)")
    cols = [r[1] for r in con.execute("PRAGMA table_info(seen)")]
    for c in ("name", "cat", "descr"):
        if c not in cols:
            con.execute("ALTER TABLE seen ADD COLUMN %s TEXT" % c)
    return con


def main(open_browser=True, fetch_new=True):
    con = opendb()
    now = datetime.now()
    stamp = now.strftime("%Y-%m-%d %H:%M")
    first_run = con.execute("SELECT COUNT(*) FROM seen").fetchone()[0] == 0
    known = {r[0] for r in con.execute("SELECT DISTINCT blog FROM seen")}   # 이미 수집해 본 블로그
    blogs = load_blogs()
    errors, new_cnt = [], 0
    for bid, name in (blogs if fetch_new else []):
        try:
            items = fetch(bid)
        except Exception as e:
            errors.append("%s(%s): %s" % (name, bid, str(e)[:60]))
            print("  %-16s 실패" % name)
            continue
        # 처음 수집하는 블로그(첫 실행·기록 초기화·새로 추가한 블로그)는 지난 글이 '늦게 수집'으로 몰려 뜨지 않도록
        # 처음 수집 시각을 게시 시각으로 기록
        init = bid not in known
        for it in items:
            exists = con.execute("SELECT 1 FROM seen WHERE link=?", (it["link"],)).fetchone()
            if not exists:
                new_cnt += 1
            con.execute("""INSERT INTO seen(link,blog,title,date,first_seen,name,cat,descr) VALUES(?,?,?,?,?,?,?,?)
                           ON CONFLICT(link) DO UPDATE SET title=excluded.title, date=excluded.date,
                           name=excluded.name, cat=excluded.cat, descr=excluded.descr""",
                        (it["link"], bid, it["title"], it["date"], it["date"] if init else stamp, name, it["cat"], it["desc"]))
        print("  %-16s 확인 (%d건)" % (name, len(items)))
        time.sleep(0.5)
    con.commit()

    last_fetch = con.execute("SELECT MAX(first_seen) FROM seen").fetchone()[0]
    cutoff = (now - timedelta(days=DAYS)).strftime("%Y-%m-%d %H:%M")
    order = {bid: i for i, (bid, _) in enumerate(blogs)}
    names = {bid: n for bid, n in blogs}
    rows = con.execute("""SELECT blog, title, date, cat, descr, link, first_seen FROM seen
                          WHERE date >= ? ORDER BY date DESC""", (cutoff,)).fetchall()
    posts = []
    for b, t, d, c, s, u, fs in rows:
        if b not in names:
            continue
        is_new = (not first_run) and fs == (stamp if fetch_new else last_fetch)
        st, why = star_of(t, s)
        posts.append(dict(b=b, n=names[b], t=t or "", d=d or "", c=c or "", s=s or "", u=u, new=is_new, st=st, why=why,
                          fs=fs or ""))       # fs: 처음 수집한 시각 (갱신이 밀려 늦게 들어온 글 표시용)
    blog_list = [dict(id=bid, n=n) for bid, n in blogs]

    page = TEMPLATE.replace("__DATA__", json.dumps(dict(posts=posts, blogs=blog_list, days=DAYS,
                                                           cutoff=cutoff[:10], updated=stamp, sb=os.environ.get("SAVEBOX_URL", "https://13-125-115-202.sslip.io/savebox"), errors=errors, static=bool(os.environ.get("STATIC_SITE")),
                                                           upd=now.astimezone().isoformat(timespec="minutes"),   # 갱신 시각(시간대 포함) - 지연 경고용
                                                           repo=os.environ.get("GITHUB_REPOSITORY", ""),
                                                           first=first_run), ensure_ascii=False).replace("</", "<\\/"))
    if os.environ.get("STATIC_SITE"):                  # 깃허브 자동 실행: site/index.html 로 출력
        os.makedirs("site", exist_ok=True)
        out = os.path.abspath(os.path.join("site", "index.html"))
        open(out, "w", encoding="utf-8").write(page)
    else:
        out = os.path.abspath("블로그뷰어.html")
        open(out, "w", encoding="utf-8").write(page)
        os.makedirs("결과", exist_ok=True)
        open(os.path.join("결과", "블로그뷰어_%s.html" % now.strftime("%Y%m%d_%H%M")), "w", encoding="utf-8").write(page)
    print("\n최근 %d일 글 %d건, 이번에 새로 올라온 글 %d건 → %s" % (DAYS, len(posts), 0 if first_run else new_cnt, out))
    if open_browser and (new_cnt or errors or first_run or "--open" in sys.argv):
        try:
            os.startfile(out)
        except Exception:
            pass
    return dict(total=len(posts), new=0 if first_run else new_cnt, errors=errors)


TEMPLATE = r"""<!doctype html><html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>블로그 모니터</title>
<meta name="theme-color" content="#1f3a5f"><meta name="robots" content="noindex,nofollow">
<style>
*{box-sizing:border-box}html,body{height:100%}body{margin:0;font-family:'Malgun Gothic',sans-serif;color:#222;background:#eef1f5;display:flex;flex-direction:column}
header{background:#1f3a5f;color:#fff;padding:8px 14px;display:flex;align-items:center;gap:12px;flex-wrap:wrap}
header h1{font-size:16px;margin:0}header .sub{font-size:12px;opacity:.8}
header .sp{margin-left:auto}header #q{padding:6px 10px;border-radius:6px;border:0;width:240px;font-size:13px}
header label{font-size:12px}header button{padding:6px 12px;border:0;border-radius:6px;background:#fff;color:#1f3a5f;font-weight:bold;cursor:pointer}
.err{background:#fde8e7;color:#b3261e;padding:6px 14px;font-size:12px}
#grid{flex:1;min-height:0;display:grid;grid-template-columns:repeat(6,1fr);grid-auto-rows:minmax(0,1fr);gap:0;border-top:1px solid #333;border-left:1px solid #333;background:#fff}
.card{border-right:1px solid #333;border-bottom:1px solid #333;display:flex;flex-direction:column;min-height:0;min-width:0}
.card .hd{padding:6px 8px;background:#f3f6fa;border-bottom:1px solid #d5dbe3;display:flex;align-items:center;gap:6px}
.card .hd a{font-weight:bold;font-size:14px;color:#1f3a5f;text-decoration:none;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.card .hd .c{margin-left:auto;font-size:11px;color:#888;white-space:nowrap}
.card.me .hd{background:#1f3a5f}.card.me .hd a{color:#fff}.card.me .hd .c{color:#cfd8e3}
.card .hd .nb{background:#e8453c;color:#fff;border-radius:9px;font-size:10px;padding:1px 6px}
.card .ls{flex:1;overflow-y:auto;padding:2px 0}
.it{display:flex;gap:6px;padding:4px 8px;font-size:12.5px;line-height:1.35;text-decoration:none;color:#222;border-bottom:1px dotted #eee}
.it:hover{background:#eef4ff}
.stars{color:#f5a623;font-size:11px;letter-spacing:-1px;white-space:nowrap}.stars.s0{color:#c9ced6}
.it .d{flex:0 0 38px;color:#888;font-size:11.5px;padding-top:1px}
.it .t{flex:1;min-width:0;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.it.new .t{font-weight:bold}.it.new .d{color:#e8453c;font-weight:bold}
.none{color:#aaa;font-size:12px;padding:10px}
.hl{background:#fff3a8}
#list{flex:1;overflow:auto;padding:10px 22px 30px}
#list .day{font-size:13px;font-weight:bold;color:#1f3a5f;margin:14px 0 6px;border-bottom:2px solid #c9d3e0;padding-bottom:3px}
#list .row{display:flex;gap:10px;align-items:baseline;background:#fff;border-radius:6px;padding:8px 12px;margin:4px 0;text-decoration:none;color:#222;box-shadow:0 1px 2px rgba(0,0,0,.05)}
#list .row:hover{background:#eef4ff}#list .who{flex:0 0 110px;background:#6b7c93;color:#fff;border-radius:4px;font-size:11px;padding:2px 6px;text-align:center}
#list .me .who{background:#e8453c}#list .tm{flex:0 0 40px;color:#888;font-size:12px}#list .tt{font-size:14px}#list .cat{color:#999;font-size:12px;margin-left:6px}
#list .new .tt{font-weight:bold}


@media(max-width:700px){
 html,body{height:auto}body{display:block}
 header{position:sticky;top:0;z-index:5}
 #grid{overflow:visible!important;grid-auto-rows:auto}
 .card{min-height:0}.card .ls{overflow:visible;flex:none}
 .more{display:block;margin-top:auto;width:100%;border:0;border-top:1px solid #e3e7ed;background:#f7f9fc;color:#1f3a5f;font-size:13px;padding:9px;cursor:pointer}
 #list{padding:8px 10px 30px}
 #list .row{flex-wrap:wrap;gap:4px 8px;padding:8px 10px}
 #list .who{flex:0 0 auto;padding:2px 8px}
 #list .tm{flex:0 0 auto}
 #list .tt{flex:1 1 100%;font-size:14px;line-height:1.45}
}
.pin{flex:0 0 14px;color:#c9ced6;cursor:pointer;font-size:13px;line-height:1.2}.pin.on{color:#f0a500}.pin:hover{color:#f0a500}
#list .pin{flex:0 0 16px}
.sb{background:#f4f7fb;border-bottom:1px solid #d9dee6;padding:7px 14px;font-size:12.5px;color:#445;display:none;align-items:center;flex-wrap:wrap;gap:6px 10px}.sb.on{display:flex}.sb button{border:1px solid #c9d0da;background:#fff;color:#1f3a5f;border-radius:6px;padding:4px 9px;font-size:12px;cursor:pointer}.sb .ok{color:#2e7d32;font-weight:bold}.sb .bad{color:#e8453c;font-weight:bold}
#saved{flex:1;overflow:auto;padding:10px 22px 30px}
#saved .sv{background:#fff;border-radius:6px;padding:9px 12px;margin:6px 0;box-shadow:0 1px 2px rgba(0,0,0,.05)}
#saved .top{display:flex;flex-wrap:wrap;gap:4px 8px;align-items:center;font-size:12px;color:#888}
#saved .who{background:#6b7c93;color:#fff;border-radius:4px;font-size:11px;padding:2px 6px}
#saved a.tt{display:block;font-weight:bold;font-size:14px;color:#1f3a5f;margin:4px 0 2px;text-decoration:none}
#saved .s{font-size:12.5px;color:#444;line-height:1.5}
#saved .acts{display:flex;gap:6px;margin-top:6px}#saved .acts button{border:1px solid #c9d0da;background:#fff;color:#1f3a5f;border-radius:6px;padding:4px 10px;font-size:12px;cursor:pointer}
#saved .acts .un{background:#fff7e0;border-color:#f0c14b;color:#8a5a00}
#saved textarea{width:100%;margin-top:6px;min-height:46px;border:1px solid #c9d0da;border-radius:6px;padding:6px;font:13px 'Malgun Gothic',sans-serif}
#toast{position:fixed;left:50%;bottom:22px;transform:translateX(-50%);background:#222;color:#fff;padding:8px 14px;border-radius:18px;font-size:13px;display:none;z-index:9}
.sd{display:inline-block;width:8px;height:8px;border-radius:50%;background:#c9ced6;margin-left:5px;vertical-align:1px}.sd.ok{background:#2e7d32}.sd.wait{background:#f5a623}.sd.bad{background:#e8453c}#toast{max-width:90vw;text-align:center}
@media(max-width:700px){#saved{padding:8px 10px 30px}}
.lt{display:inline-block;border:1px solid #e8453c;color:#e8453c;border-radius:3px;font-size:10px;line-height:1.35;padding:0 3px;margin-right:3px;font-weight:bold;vertical-align:1px;white-space:nowrap}
header .old{background:#e8453c;color:#fff;border-radius:9px;padding:1px 7px;font-size:11px;margin-left:4px;font-weight:bold}
.stale{background:#fde8e7;color:#b3261e;padding:7px 14px;font-size:12.5px;line-height:1.5;border-bottom:1px solid #f3b8b3}.stale a{color:#b3261e;font-weight:bold}
.newer{background:#e8f1ff;color:#1f3a5f;padding:8px 14px;font-size:13px;border-bottom:1px solid #b9d0f0;cursor:pointer;font-weight:bold}
</style></head><body>
<header><h1>블로그 모니터</h1><div class="sub" id="sub"></div>
<div class="sp"></div><button id="svb" style="background:#f0c14b;color:#5a3d00">★ 보관함 <span id="nsv"></span><span class="sd" id="sd" title="서버 보관함 확인 중"></span></button><button id="vw" style="background:#3d5a80;color:#fff">날짜순 보기</button><label title="오늘 올라온 글 + 갱신이 밀려 오늘 늦게 수집된 지난 글"><input type="checkbox" id="nw"> 오늘 새 글</label><label><input type="checkbox" id="st2"> ★★ 이상만</label>
<input id="q" placeholder="검색 (제목·요약·카테고리)"><button id="rf" style="display:none">⟳ 새로고침</button><button id="mb" style="display:none">📱 휴대폰</button></header>
<div id="mbox" style="display:none;background:#fffbe6;border-bottom:1px solid #e6d58a;padding:10px 14px;font-size:13px;line-height:1.7"></div>
<div id="stale"></div><div id="err"></div><div class="sb" id="sb"></div><div id="grid"></div><div id="list" style="display:none"></div><div id="saved" style="display:none"></div><div id="toast"></div>
<script>
const DATA=__DATA__;const P=DATA.posts;
// '오늘 새 글' = 한국시간(KST) 기준 오늘 날짜에 올라온 글 (화면을 연 시점 기준으로 계산)
//  + 갱신이 밀려 자정을 넘겨 오늘 처음 수집된 지난 글 (p.late, '늦게 수집' 표시)
const TODAY=new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Seoul',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date());
P.forEach(p=>{const pd=p.d.slice(0,10),fd=(p.fs||'').slice(0,10);p.late=fd==TODAY&&pd<TODAY;p.new=pd==TODAY||p.late});let q='',onlyNew=false,only2=false;
// ── ★ 보관함 (서버 영구 보관, PC·휴대폰 공유. 예규 모니터와 같은 열쇠 사용) ──
const SB=DATA.sb||'';const KID=u=>'blog:'+u;
const LS={g(k,d){try{const v=localStorage.getItem(k);return v==null?d:JSON.parse(v)}catch(e){return d}},s(k,v){try{localStorage.setItem(k,JSON.stringify(v))}catch(e){}}};
let SV=LS.g('blog_saved',{}),SQ=LS.g('blog_sbq',[]),SKEY=LS.g('nts_sbkey',''),SST='',SLAST='';
const DEV=(/Mobi|Android|iPhone/.test(navigator.userAgent)?'mobile':'pc');
function keep(){LS.s('blog_saved',SV)}
// ── 보관함 동기화: 저장·해제·메모는 바로 서버로 보내고, 화면이 보이는 동안 20초마다 서버 목록을 다시 받아 PC·휴대폰을 맞춤 ──
let LV=0,SYN=null,PT=0,LAST=0,REDRAW=false;const MT={},MP={};
const hm=()=>new Date().toTimeString().slice(0,8),sig=o=>Object.keys(o).sort().map(k=>k+'\u0001'+(o[k].memo||'')).join('\u0002');
function dot(){const d=document.getElementById('sd');if(!d)return;const s=!SKEY?['bad','이 기기에만 저장 중 (서버 보관함 미연결)']:SST=='key'?['bad','열쇠가 맞지 않습니다']:SST=='off'?['bad','서버 연결 안 됨'+(SQ.length?' · 반영 대기 '+SQ.length+'건':'')]:SQ.length?['wait','서버 반영 중 '+SQ.length+'건']:SST=='ok'?['ok','서버 보관함 연결됨 · 동기화 '+SLAST]:['','서버 보관함 확인 중'];d.className='sd '+s[0];d.title=s[1]}
function toast(m,ms){const t=document.getElementById('toast');t.textContent=m;t.style.display='block';clearTimeout(t._h);t._h=setTimeout(()=>t.style.display='none',ms||1800)}
function savedMsg(){return !SKEY?['⚠ 이 기기에만 저장됨 — 보관함에서 「보관함 연결」을 해야 PC·휴대폰에 공유됩니다',4500]:(SST=='off'||SST=='key')?['⚠ 서버 연결 안 됨 — 이 기기에 저장해 두고, 연결되면 자동으로 반영합니다',4000]:['보관함에 저장 중…',1500]}
function typing(){const a=document.activeElement;return !!a&&(a.tagName=='TEXTAREA'||a.classList.contains('memo'))}
async function api(path,body){const o={method:body?'POST':'GET',cache:'no-store',headers:{'X-Key':SKEY,'X-Dev':DEV}};if(body){o.headers['Content-Type']='application/json';o.body=JSON.stringify(body)}
const r=await fetch(SB+path,o);if(r.status==401){SST='key';throw new Error('key')}if(!r.ok)throw new Error('http');return r.json()}
function sbBar(){dot();const e=document.getElementById('sb');e.classList.toggle('on',view=='saved');document.getElementById('nsv').textContent=Object.keys(SV).length||'';
let h;if(!SKEY)h='<span class="bad">● 이 기기에만 저장 중</span><span>PC·휴대폰 공유와 영구 보관을 하려면 서버 보관함에 연결하세요.</span><button id="sbc">보관함 연결</button>';
else if(SST=='key')h='<span class="bad">● 열쇠가 맞지 않습니다</span><button id="sbc">열쇠 다시 입력</button>';
else if(SST=='off')h='<span class="bad">● 서버 연결 안 됨</span><span>이 기기에 임시 저장 중'+(SQ.length?' (서버 반영 대기 '+SQ.length+'건)':'')+'</span><button id="sbr">다시 연결</button>';
else if(SST=='ok')h='<span class="ok">● 서버 보관함 연결됨</span><span>PC·휴대폰 공유 · '+Object.keys(SV).length+'건 · 동기화 '+SLAST+'</span><button id="sbr">새로고침</button><button id="sbx">연결 해제</button>';
else h='<span>서버 보관함 확인 중…</span>';
e.innerHTML=h;const c=document.getElementById('sbc'),r=document.getElementById('sbr'),x=document.getElementById('sbx');
if(c)c.onclick=()=>{const k=(prompt('보관함 열쇠를 입력하세요 (서버 설치 때 받은 값)')||'').trim();if(k){SKEY=k;LS.s('nts_sbkey',k);SST='';sbBar();sync()}};
if(r)r.onclick=()=>sync();if(x)x.onclick=()=>{if(confirm('이 기기의 서버 연결을 해제할까요? (서버 보관함 내용은 그대로 남습니다)')){SKEY='';LS.s('nts_sbkey','');SST='';sbBar()}}}
function queue(op,later){LV++;SQ=SQ.filter(q=>!(q.id==op.id&&(op.a!='memo'||q.a=='memo')));SQ.push(op);LS.s('blog_sbq',SQ);dot();if(!later)flush()}
let FL=false;async function flush(){if(!SKEY||FL)return;FL=true;try{while(SQ.length){const q=SQ[0];
if(q.a=='put')await api('/put',{id:q.id,item:q.item});else if(q.a=='del')await api('/del',{id:q.id});else if(q.a=='memo')await api('/memo',{id:q.id,memo:q.memo});
// 보내는 사이 같은 문서를 다시 저장·해제했으면 그 새 요청은 남겨 둠 (보낸 요청만 지움)
const i=SQ.indexOf(q);if(i>=0)SQ.splice(i,1);LS.s('blog_sbq',SQ);if(q.n)toast(q.a=='put'?'★ 서버 보관함에 저장됨 (PC·휴대폰 공유)':'보관 해제됨 (PC·휴대폰 함께 반영)')}
SST='ok';SLAST=hm()}catch(e){if(SST!='key'){SST='off';const f=SQ.filter(q=>q.n);if(f.length){toast('⚠ 서버 연결 안 됨 — 이 기기에 저장해 두고, 연결되면 자동으로 반영합니다',4000);f.forEach(q=>q.n=0);LS.s('blog_sbq',SQ)}}}FL=false;sbBar()}
function sync(){if(!SKEY){sbBar();return Promise.resolve()}if(SYN)return SYN;
SYN=(async()=>{try{
if(!LS.g('blog_sbinit',false)){const loc=Object.values(SV);await api('/bulk',{items:loc});LS.s('blog_sbinit',true);if(loc.length)toast('이 기기 보관함 '+loc.length+'건을 서버와 합쳤습니다')}
await flush();if(SST=='key')throw 0;const v0=LV;const j=await api('/list');
if(LV==v0){const n={};j.items.forEach(x=>{if(String(x.id).startsWith('blog:'))n[x.id]=x});   // 목록을 받는 사이 이 기기에서 저장·해제·메모를 했으면 덮어쓰지 않음 (다음 확인 때 반영)
SQ.forEach(q=>{if(q.a=='put')n[q.id]=Object.assign({},q.item,{id:q.id});if(q.a=='del')delete n[q.id];if(q.a=='memo'&&n[q.id])n[q.id].memo=q.memo});
const ch=sig(n)!=sig(SV);SV=n;keep();if(ch){if(view=='saved'){if(typing())REDRAW=true;else drawSaved()}else pins()}}
SST='ok';SLAST=hm()}catch(e){if(SST!='key')SST='off'}
LAST=Date.now();sbBar()})().finally(()=>{SYN=null;poll()});return SYN}
// 화면이 보이는 동안 다시 확인: 사용 중이면 20초, 창만 띄워 둔 상태면 2분, 서버 연결이 안 되면 1분 간격 (숨긴 화면은 확인 안 함)
function poll(){clearTimeout(PT);if(!SKEY||SST=='key'||document.visibilityState!='visible')return;PT=setTimeout(sync,SST=='off'?60000:document.hasFocus()?20000:120000)}
function wake(){if(Date.now()-LAST>3000)sync();else poll()}
// 화면을 벗어날 때: 쓰다 만 메모를 대기열에 넣고, 대기 중인 저장은 화면이 닫혀도 끝까지 보내도록 요청 (안 되면 다음에 다시 보냄)
function out(){clearTimeout(PT);Object.keys(MT).forEach(id=>{clearTimeout(MT[id]);delete MT[id];if(id in MP){queue({a:'memo',id:id,memo:MP[id]},true);delete MP[id]}});
if(!SKEY||!SQ.length)return;SQ.slice(0,8).forEach(q=>{try{fetch(SB+'/'+q.a,{method:'POST',keepalive:true,headers:{'X-Key':SKEY,'X-Dev':DEV,'Content-Type':'application/json'},body:JSON.stringify(q.a=='put'?{id:q.id,item:q.item}:q.a=='del'?{id:q.id}:{id:q.id,memo:q.memo})}).catch(()=>{})}catch(e){}})}
function memoLater(id,v){LV++;MP[id]=v;clearTimeout(MT[id]);MT[id]=setTimeout(()=>{delete MT[id];delete MP[id];queue({a:'memo',id:id,memo:v})},800)}
// 목록 화면은 보관 표시(☆/★)만 바꿈 (다시 그리지 않아 스크롤·펼침 상태 유지)
function pins(){document.querySelectorAll('.pin').forEach(e=>{const on=!!SV[KID(e.dataset.u)];e.classList.toggle('on',on);e.textContent=on?'★':'☆';e.title=on?'보관됨 (누르면 해제)':'보관함에 저장'})}
const PU={};P.forEach(p=>{PU[p.u]=p});
function pin(p){const on=!!SV[KID(p.u)];return '<span class="pin'+(on?' on':'')+'" data-u="'+esc(p.u)+'" title="'+(on?'보관됨 (누르면 해제)':'보관함에 저장')+'">'+(on?'★':'☆')+'</span>'}
function toggle(u){const k=KID(u);if(SV[k]){const x=SV[k];if(!confirm('보관을 해제할까요?\n\n['+(x.n||'')+'] '+(x.t||'')+'\n\n해제하면 PC·휴대폰 보관함에서 모두 빠지고, 이 글에 쓴 메모도 보관함에서 사라집니다.'))return;delete SV[k];queue({a:'del',id:k,n:1});toast(SKEY&&SST=='ok'?'보관 해제 중…':'보관 해제')}
else{const p=PU[u];if(!p)return;SV[k]={id:k,src:'blog',b:p.b,n:p.n,t:p.t,d:p.d,c:p.c,s:p.s,u:p.u,savedAt:TODAY,memo:''};queue({a:'put',id:k,item:SV[k],n:1});toast(...savedMsg())}
keep();sbBar();draw()}
document.addEventListener('click',e=>{const s=e.target.closest('.pin');if(s){e.preventDefault();e.stopPropagation();toggle(s.dataset.u)}},true);
function drawSaved(){const L=Object.values(SV).filter(x=>!q||(x.t+x.s+x.c+x.n+(x.memo||'')).includes(q)).sort((a,b)=>(b.d||'').localeCompare(a.d||''));
document.getElementById('saved').innerHTML=L.length?L.map(x=>'<div class="sv" data-k="'+esc(x.id)+'"><div class="top"><span class="who">'+esc(x.n)+'</span><span>'+esc((x.d||'').slice(0,16))+'</span>'+(x.c?'<span>['+esc(x.c)+']</span>':'')+'<span style="margin-left:auto">보관 '+esc(x.savedAt||'')+'</span></div>'
+'<a class="tt" target="_blank" href="'+esc(x.u)+'">'+esc(x.t)+'</a><div class="s">'+esc(x.s||'')+'</div>'
+'<textarea placeholder="메모 (보관함에 함께 저장)">'+esc(x.memo||'')+'</textarea><div class="acts"><button class="op">원문 열기</button><button class="un">★ 보관 해제</button></div></div>').join(''):'<div style="text-align:center;color:#999;padding:50px">'+(q?'해당 글 없음':'보관한 글 없음 · 글 제목 앞의 ☆를 누르면 보관됩니다')+'</div>';
document.querySelectorAll('#saved .sv').forEach(el=>{const k=el.dataset.k,x=SV[k];
el.querySelector('.op').onclick=()=>window.open(x.u,'_blank');el.querySelector('.un').onclick=()=>toggle(x.u);
const m=el.querySelector('textarea');m.oninput=()=>{if(SV[k])SV[k].memo=m.value;keep();memoLater(k,m.value)}})}
function stars(p){if(p.st<0)return '';return '<span class="stars s'+p.st+'" title="'+esc(p.why||'특이사항 표현 없음')+'">'+'★'.repeat(p.st)+'☆'.repeat(3-p.st)+'</span> '}
function ok(p){return (!onlyNew||p.new)&&(!only2||p.st>=2)&&(!q||(p.t+p.s+p.c).includes(q))}
function esc(s){return String(s).replace(/[&<>"]/g,m=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[m]))}
// ── 갱신 지연 감시: 마지막 갱신 후 2시간이 지나면 경고 / 열어둔 화면은 5분마다 새 갱신이 있는지 확인 ──
const UPD=Date.parse(DATA.upd||String(DATA.updated).replace(' ','T')+'+09:00');let NEWER='';
function ago(m){const d=Math.floor(m/1440),h=Math.floor(m%1440/60),r=Math.floor(m%60);return d?d+'일'+(h?' '+h+'시간':''):h?h+'시간'+(r?' '+r+'분':''):r+'분'}
function fresh(){const m=(Date.now()-UPD)/6e4,old=!NEWER&&m>=120,s=document.getElementById('stale');
document.getElementById('sub').innerHTML='최근 '+DATA.days+'일 · 갱신 '+esc(DATA.updated)+(old?' <b class="old">'+ago(m)+' 전</b>':'');
s.innerHTML=NEWER?'<div class="newer">↻ 새로 갱신된 자료가 있습니다 ('+esc(NEWER.slice(5))+' 갱신) — 여기를 눌러 새로고침</div>'
:old?'<div class="stale">⚠ 마지막 갱신 후 '+ago(m)+'이 지났습니다 (정상은 1시간 이내). '+(DATA.static?'자동 실행이 밀린 상태입니다 → '
+(DATA.repo?'<a target="_blank" href="https://github.com/'+esc(DATA.repo)+'/actions/workflows/blog.yml">Actions에서 Run workflow</a>':'Actions에서 Run workflow')+'로 바로 실행할 수 있습니다.'
:'⟳ 새로고침(또는 새글확인)을 실행해 주세요.')+'</div>':'';
const nb=s.querySelector('.newer');if(nb)nb.onclick=()=>location.reload()}
async function checkNew(){if(!DATA.static||!location.protocol.startsWith('http'))return;
try{const t=await (await fetch(location.pathname+'?v='+Date.now(),{cache:'no-store'})).text();
const m=t.match(/"updated":\s*"(\d{4}-\d\d-\d\d \d\d:\d\d)"/);if(m&&m[1]>DATA.updated){NEWER=m[1];fresh()}}catch(e){}}
fresh();checkNew();setInterval(()=>{fresh();checkNew()},300000);
document.addEventListener('visibilitychange',()=>{if(document.visibilityState=='visible'){fresh();checkNew()}});
if(DATA.errors.length)document.getElementById('err').innerHTML='<div class="err">확인 실패: '+DATA.errors.map(esc).join(' / ')+'</div>';
let view='grid';const OPEN={};
function draw(){document.getElementById('grid').style.display=view=='grid'?'grid':'none';document.getElementById('list').style.display=view=='list'?'block':'none';document.getElementById('saved').style.display=view=='saved'?'block':'none';
if(view=='saved')return drawSaved();if(view=='list')return drawList();
// 빈칸 없는 배치: 창 너비로 칸 수를 정하고, 남는 칸만큼 앞쪽 블로그(내 블로그부터)를 세로 2칸으로 늘림
const n=DATA.blogs.length, W=window.innerWidth, g=document.getElementById('grid');
const mobile=W<700;
let cols=Math.max(2,Math.min(7,Math.floor(W/185)));
if(n<=14&&W>=1300)cols=Math.ceil(n/2);
const rows=Math.ceil(n/cols), span=mobile?0:Math.min(rows*cols-n, cols-1), wide=rows>=2;
g.style.gridTemplateColumns='repeat('+cols+',minmax(0,1fr))';
if(mobile){g.style.gridTemplateRows='';g.style.overflow='';}else{g.style.gridTemplateRows='repeat('+rows+',minmax(230px,1fr))';g.style.overflow='auto';}
let h='';
DATA.blogs.forEach((b,bi)=>{const all=P.filter(p=>p.b==b.id);const nn=all.filter(p=>p.new).length;
const L0=all.filter(ok);const lim=mobile&&!OPEN[b.id]?5:1e9;const L=L0.slice(0,lim);const rest=L0.length-L.length;
h+='<div class="card'+(bi==0?' me':'')+'" style="'+(wide&&bi<span?'grid-row:span 2':'')+'"><div class="hd"><a target="_blank" href="https://blog.naver.com/'+b.id+'" title="블로그 열기">'+esc(b.n)+'</a>'+(nn?'<span class="nb">'+nn+'</span>':'')+'<span class="c">'+all.length+'건</span></div><div class="ls">';
h+=L.length?L.map(p=>'<a class="it'+(p.new?' new':'')+'" target="_blank" href="'+p.u+'" title="'+esc(p.d+(p.late?' 게시 · '+p.fs+' 늦게 수집 (갱신 지연)':'')+'\n'+p.t+(p.c?'\n['+p.c+']':'')+(p.why?'\n★ '+p.why:'')+'\n\n'+p.s)+'">'+pin(p)+'<span class="d">'+p.d.slice(5,10)+'</span><span class="t">'+(p.late?'<span class="lt">늦게 수집</span>':'')+stars(p)+esc(p.t)+'</span></a>').join(''):'<div class="none">'+(q||onlyNew?(onlyNew&&!q?'오늘 새 글 없음':'해당 글 없음'):'최근 '+DATA.days+'일 글 없음')+'</div>';
if(mobile&&(rest>0||OPEN[b.id]&&L0.length>5))h+='<button class="more" onclick="OPEN[\''+b.id+'\']=!OPEN[\''+b.id+'\'];draw()">'+(OPEN[b.id]?'접기 ▲':'+'+rest+'건 더보기 ▼')+'</button>';
h+='</div></div>'});
document.getElementById('grid').innerHTML=h}
function drawList(){let d='',h='';const me=DATA.blogs.length?DATA.blogs[0].id:'';
P.filter(ok).forEach(p=>{const dy=p.d.slice(0,10);if(dy!=d){h+='<div class="day">'+dy+'</div>';d=dy}
h+='<a class="row'+(p.new?' new':'')+(p.b==me?' me':'')+'" target="_blank" href="'+p.u+'" title="'+esc((p.late?p.d+' 게시 · '+p.fs+' 늦게 수집 (갱신 지연)\n\n':'')+p.s)+'">'+pin(p)+'<span class="who">'+esc(p.n)+'</span><span class="tm">'+p.d.slice(11)+'</span><span class="tt">'+(p.late?'<span class="lt">늦게 수집</span>':p.new?'<b style="color:#e8453c">오늘 </b>':'')+stars(p)+esc(p.t)+(p.c?'<span class="cat">['+esc(p.c)+']</span>':'')+'</span></a>'});
document.getElementById('list').innerHTML=h||'<div style="text-align:center;color:#999;padding:50px">해당 글 없음</div>'}
let lastView='grid';document.getElementById('vw').onclick=e=>{view=(view=='grid'?'list':'grid');lastView=view;e.target.textContent=view=='grid'?'날짜순 보기':'블로그별 보기';sbBar();draw()};
document.getElementById('svb').onclick=()=>{view=view=='saved'?lastView:'saved';document.getElementById('svb').firstChild.textContent=view=='saved'?'← 목록으로 ':'★ 보관함 ';sbBar();draw()};
document.getElementById('q').oninput=e=>{q=e.target.value.trim();draw()};
window.addEventListener('resize',()=>{clearTimeout(window._rt);window._rt=setTimeout(draw,150)});
document.getElementById('nw').onchange=e=>{onlyNew=e.target.checked;draw()};
document.getElementById('st2').onchange=e=>{only2=e.target.checked;draw()};
draw();sbBar();sync();
document.addEventListener('visibilitychange',()=>{if(document.visibilityState=='visible')wake();else out()});
window.addEventListener('focus',wake);window.addEventListener('pageshow',e=>{if(e.persisted)wake()});window.addEventListener('pagehide',out);window.addEventListener('online',()=>sync());
document.addEventListener('focusout',e=>{if(REDRAW&&e.target.tagName=='TEXTAREA')setTimeout(()=>{if(REDRAW&&!typing()){REDRAW=false;if(view=='saved')drawSaved()}},300)});
if(location.protocol.startsWith('http')&&!DATA.static){const rf=document.getElementById('rf');rf.style.display='inline-block';
rf.onclick=async()=>{rf.disabled=true;rf.textContent='확인 중…';try{await fetch('/refresh');}catch(e){}location.reload()};
setInterval(()=>fetch('/ping').catch(()=>{}),20000);
if(location.hostname=='127.0.0.1'){const mb=document.getElementById('mb');mb.style.display='inline-block';
mb.onclick=async()=>{const box=document.getElementById('mbox');if(box.style.display=='block'){box.style.display='none';return}
const r=await (await fetch('/info')).json();
box.innerHTML='<b>휴대폰에서 아래 주소로 접속하세요</b> (한 번 접속하면 이후 주소 끝 ?k=… 없이도 열림)<br>'+
(r.urls.length?r.urls.map(u=>esc(u.kind)+': <b style="user-select:all">'+esc(u.url)+'</b>').join('<br>'):'네트워크 주소를 찾지 못했습니다')+
(r.server?'':'<br><span style="color:#b3261e">※ 지금은 PC 창 모드입니다. 창을 닫으면 휴대폰에서도 안 열립니다. 7번 파일로 상시 실행을 켜두세요.</span>');
box.style.display='block'}}}
</script></body></html>"""


if __name__ == "__main__":
    main()
