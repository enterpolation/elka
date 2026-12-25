"""Два браузера на одной ёлке через имитацию Firebase REST/SSE. Запуск: python test_sync.py (нужен playwright и Chrome)."""
import json, queue, re, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from playwright.sync_api import sync_playwright

db, clients, lock, fail = {}, [], threading.Lock(), []

def tree():
    out = {}
    for k, v in db.items():
        *parents, leaf = k.split('/')
        node = out
        for p in parents: node = node.setdefault(p, {})
        node[leaf] = v
    return out or None

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        self.send_response(200)
        if not self.path.startswith('/elka.json'):
            page = re.sub(r"const DB='[^']*'", f"const DB='http://127.0.0.1:{port}'", Path(__file__).with_name('index.html').read_text('utf8'))
            self.send_header('Content-Type', 'text/html; charset=utf-8'); self.end_headers(); self.wfile.write(page.encode()); return
        self.send_header('Content-Type', 'text/event-stream'); self.end_headers()
        q = queue.Queue()
        with lock: q.put(('put', tree())); clients.append(q)
        try:
            while True:
                kind, data = q.get()
                self.wfile.write(f'event: {kind}\ndata: {json.dumps({"path": "/", "data": data})}\n\n'.encode()); self.wfile.flush()
        except OSError: pass
    def do_PATCH(self):
        data = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        if fail: self.send_response(fail.pop()); self.end_headers(); return
        with lock:
            for k, v in data.items():
                if v is None: db.pop(k, None)
                else: db[k] = v
            for q in clients: q.put(('patch', data))
        self.send_response(204); self.end_headers()

server = ThreadingHTTPServer(('127.0.0.1', 0), H); server.daemon_threads = True
port = server.server_port
threading.Thread(target=server.serve_forever, daemon=True).start()

with sync_playwright() as p:
    browser = p.chromium.launch(channel='chrome')
    a, b = (browser.new_context(viewport={'width': 1400, 'height': 850}).new_page() for _ in range(2))
    errors = []
    for g in (a, b):
        g.set_default_timeout(8000); g.on('pageerror', lambda e: errors.append(str(e)))
        g.goto(f'http://127.0.0.1:{port}/'); g.wait_for_function("!document.querySelector('.app').inert")
    ball = lambda g, team, i: g.click(f'#rows .team:nth-child({team}) .slot:nth-child({i}) button')
    total = lambda g, n: g.wait_for_function(f"document.querySelector('#total').textContent==='{n}'")
    same = lambda: a.evaluate('JSON.stringify(flat(),Object.keys(flat()).sort())') == b.evaluate('JSON.stringify(flat(),Object.keys(flat()).sort())')

    ball(a, 1, 1); total(b, 1)
    ball(b, 2, 1); total(a, 2)
    # одновременные клики в одно место: оба шарика целы и висят на разных ветках
    for g, t in ((a, 1), (b, 2)): g.evaluate(f"setTimeout(()=>document.querySelector('#rows .team:nth-child({t}) .slot:nth-child(5) button').click(),300)")
    total(a, 4); total(b, 4); a.wait_for_timeout(700)
    assert same() and len({v for k, v in db.items() if k.startswith('balls/')}) == 4, db
    # чужой шарик не сбивает ввод имени
    a.click('#rows .team:nth-child(1) input'); a.keyboard.type('Ан'); ball(b, 3, 1); total(a, 5); a.keyboard.type('я'); a.keyboard.press('Enter')
    b.wait_for_function("document.querySelector('#rows input').value==='Аня'")
    # чужой шарик, пришедший во время нажатия, не съедает клик
    box = a.locator('#rows .team:nth-child(1) .slot:nth-child(8) button').bounding_box()
    a.mouse.move(box['x'] + 9, box['y'] + 9); a.mouse.down(); ball(b, 3, 2); total(b, 6); a.wait_for_timeout(200); a.mouse.up()
    total(a, 7); total(b, 7)
    b.click('#treeBalls button >> nth=0', force=True); total(a, 6)
    a.click('#finish'); b.wait_for_selector('#result.visible'); b.click('#finish'); a.wait_for_selector('#result.visible', state='hidden')
    # сервер отказал в записи: страница возвращается к состоянию базы
    fail.append(401); ball(a, 4, 1); a.wait_for_function("document.querySelector('.app').inert"); a.wait_for_function("!document.querySelector('.app').inert"); total(a, 6)
    a.click('#reset'); total(b, 0); a.click('#undo'); total(b, 6)
    a.wait_for_timeout(300); assert same() and not errors, errors
    b.reload(); total(b, 6)
    print('ok')
    browser.close()
