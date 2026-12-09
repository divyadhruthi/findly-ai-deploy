from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
import sqlite3, json, re, uuid, datetime, os, secrets, threading, base64
from http.cookies import SimpleCookie
from contextlib import closing
ROOT=Path(__file__).resolve().parent
DB=ROOT/'findly.sqlite3'; TOKEN=secrets.token_urlsafe(32); LOCK=threading.Lock()
CATS=['Electronics','Bags & wallets','Keys','Books & stationery','ID cards','Clothing','Other']; LOCS=['Library','Cafeteria','Computer lab','Sports ground','Main gate','Classroom','Other']
def connect():
    c=sqlite3.connect(DB); c.execute('CREATE TABLE IF NOT EXISTS demo_sessions (id TEXT PRIMARY KEY, data TEXT NOT NULL, touched INTEGER NOT NULL)'); c.commit(); return c

def load(c, sid):
    c.execute("DELETE FROM demo_sessions WHERE touched < unixepoch()-86400")
    row=c.execute('SELECT data FROM demo_sessions WHERE id=?',(sid,)).fetchone()
    if row is None:
        require(c.execute('SELECT count(*) FROM demo_sessions').fetchone()[0]<100,'Demo capacity reached; try later')
        c.execute('INSERT INTO demo_sessions VALUES (?,?,unixepoch())',(sid,json.dumps({'reports':[],'claims':[]})))
    else: c.execute('UPDATE demo_sessions SET touched=unixepoch() WHERE id=?',(sid,))
    c.commit(); return json.loads(row[0]) if row else {'reports':[],'claims':[]}
def words(s): return set(re.findall(r'[a-z0-9]+',s.lower()))-set('a the in with and of near my on'.split())
def similarity(a,b):
    x,y=words(a['name']+' '+a['desc']),words(b['name']+' '+b['desc']); return len(x&y)/max(1,len(x|y))
def matches(d):
    out=[]
    for a in d['reports']:
        if a['type']!='Lost' or a.get('closed'): continue
        for b in d['reports']:
            if b['type']!='Found' or b.get('closed'): continue
            days=(datetime.date.fromisoformat(b['date'])-datetime.date.fromisoformat(a['date'])).days
            if days<0: continue
            t=similarity(a,b); s=round(100*(.45*t+.25*(a['category']==b['category'])+.2*(a['location']==b['location'])+.1*max(0,1-days/14)))
            if s>=40: out.append({'a':a,'b':b,'s':s,'text':round(t*100)})
    return sorted(out,key=lambda m:-m['s'])
def uid(): return str(uuid.uuid4())
def require(ok,msg):
    if not ok: raise ValueError(msg)
def action(d,p):
    kind=p.get('action'); rs=d['reports']; cs=d['claims']
    if kind=='report':
        r=p.get('report',{}); require(isinstance(r,dict),'Invalid report')
        for k,n in [('name',80),('desc',800),('evidence',400)]:
            v=r.get(k,''); require(isinstance(v,str) and len(v)<=n,'Invalid '+k)
        require(r.get('type') in ['Lost','Found'] and r.get('category') in CATS and r.get('location') in LOCS,'Invalid category, location or type')
        require(r.get('name','').strip() and r.get('desc','').strip(),'Name and description required')
        require(r['type']=='Lost' or r.get('evidence','').strip(),'Finder evidence required')
        date=datetime.date.fromisoformat(r.get('date','')); require(date<=datetime.date.today(),'Date cannot be in future')
        photo=r.get('photo',''); require(isinstance(photo,str) and len(photo)<350000,'Image too large')
        if photo:
            m=re.fullmatch(r'data:image/(jpeg|png|webp);base64,([A-Za-z0-9+/=]+)',photo); require(m,'Invalid image'); raw=base64.b64decode(m[2],validate=True); require(len(raw)<=262144,'Image too large'); require((m[1]=='jpeg' and raw.startswith(b'\xff\xd8\xff')) or (m[1]=='png' and raw.startswith(b'\x89PNG\r\n\x1a\n')) or (m[1]=='webp' and raw[:4]==b'RIFF' and raw[8:12]==b'WEBP'),'Invalid image signature')
        require(len(rs)<15,'Local demo report limit reached')
        rs.append({**{k:r.get(k,'') for k in ('type','name','desc','category','location','date','photo','evidence')},'id':uid()})
    elif kind=='claim':
        a,b=p.get('a'),p.get('b'); answer=p.get('answer'); require(isinstance(answer,str) and 0<len(answer.strip())<=400,'Answer required'); require(any(m['a']['id']==a and m['b']['id']==b for m in matches(d)),'Match unavailable'); require(not any(c['a']==a and c['b']==b and c['status']!='Rejected' for c in cs),'Claim already exists'); cs.append({'id':uid(),'a':a,'b':b,'answer':answer,'status':'Pending'})
    elif kind=='review':
        c=next((c for c in cs if c['id']==p.get('id')),None); require(c,'Claim not found'); status=p.get('status'); require((c['status'],status) in [('Pending','Approved'),('Pending','Rejected'),('Approved','Recovered')],'Invalid transition'); conflicts=[x for x in cs if x!=c and (x['a']==c['a'] or x['b']==c['b'])]; require(status!='Approved' or not any(x['status'] in ('Approved','Recovered') for x in conflicts),'Another claim already approved'); c['status']=status
        if status=='Recovered':
            for r in rs:
                if r['id'] in (c['a'],c['b']): r['closed']=True
            for x in conflicts:
                if x['status']=='Pending': x['status']='Rejected'
    elif kind=='seed':
        require(not any(r.get('sample') for r in rs),'Sample reports already loaded'); date=datetime.date.today().isoformat(); require(len(rs)<14,'Report limit reached')
        for typ,name in [('Lost','Navy backpack'),('Found','Blue backpack')]: rs.append(dict(id=uid(),type=typ,name=name,category='Bags & wallets',desc='Navy blue backpack front pocket',location='Library',date=date,sample=True,evidence='Small yellow star patch inside front pocket' if typ=='Found' else ''))
    elif kind=='reset': d.update(reports=[],claims=[])
    else: raise ValueError('Unknown action')
class Handler(BaseHTTPRequestHandler):
    def send(self,status,body,ctype='application/json',cookie=None):
        self.send_response(status); self.send_header('Content-Type',ctype); self.send_header('Content-Length',str(len(body))); self.send_header('Cache-Control','no-store'); self.send_header('X-Content-Type-Options','nosniff'); self.send_header('X-Frame-Options','DENY'); self.send_header('Referrer-Policy','no-referrer'); self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        if cookie: self.send_header('Set-Cookie',f'findly_demo={cookie}; Path=/; HttpOnly; SameSite=Strict; Max-Age=86400'+('; Secure' if os.environ.get('RENDER_EXTERNAL_HOSTNAME') else ''))
        self.end_headers(); self.wfile.write(body)
    def js(self,status,obj): self.send(status,json.dumps(obj).encode())
    def allowed(self):
        hosts={f'127.0.0.1:{self.server.server_port}',f'localhost:{self.server.server_port}'}
        h=os.environ.get('RENDER_EXTERNAL_HOSTNAME'); return self.headers.get('Host') in hosts or bool(h and self.headers.get('Host') in (h,h+':443'))
    def sid(self):
        try:
            c=SimpleCookie(); c.load(self.headers.get('Cookie','')); v=c['findly_demo'].value
            return v if re.fullmatch(r'[A-Za-z0-9_-]{43}',v) else None
        except (KeyError,ValueError): return None
    def authorized(self,sid): return bool(sid and secrets.compare_digest(self.headers.get('X-Findly-Token',''),sid))
    def do_GET(self):
        if self.path=='/api/health': return self.js(200,{'status':'ok','database':'SQLite','matching':'server-side rules'})
        if not self.allowed(): return self.js(403,{'error':'Unexpected host'})
        if self.path=='/':
            sid=self.sid() or secrets.token_urlsafe(32)
            return self.send(200,(ROOT/'index.html').read_text(encoding='utf8').replace('__SESSION_TOKEN__',sid).encode(),'text/html; charset=utf-8',cookie=sid)
        sid=self.sid()
        if self.path=='/api/state' and self.authorized(sid):
            try:
                with LOCK,closing(connect()) as c: d=load(c,sid); return self.js(200,{'db':d,'matches':matches(d)})
            except ValueError as e: return self.js(429,{'error':str(e)})
        return self.js(404,{'error':'Not found'})
    def do_POST(self):
        sid=self.sid()
        if not self.allowed() or not self.authorized(sid): return self.js(403,{'error':'Invalid demo session'})
        if self.path!='/api/action': return self.js(404,{'error':'Not found'})
        try:
            size=int(self.headers.get('Content-Length','0')); require(0<size<=400000,'Invalid request size'); p=json.loads(self.rfile.read(size)); require(isinstance(p,dict),'Invalid request')
            with LOCK,closing(connect()) as c:
                d=load(c,sid); action(d,p); c.execute('UPDATE demo_sessions SET data=?,touched=unixepoch() WHERE id=?',(json.dumps(d),sid)); c.commit()
                return self.js(200,{'db':d,'matches':matches(d)})
        except (ValueError,TypeError,KeyError) as e: return self.js(400,{'error':str(e)})
if __name__=='__main__':
    port=int(os.environ.get('PORT',os.environ.get('FINDLY_PORT','8765'))); host='0.0.0.0' if os.environ.get('RENDER_EXTERNAL_HOSTNAME') else '127.0.0.1'; server=ThreadingHTTPServer((host,port),Handler); print(f'Findly AI: http://{host}:{port}',flush=True); server.serve_forever()
