import asyncio, sqlite3, os, re, secrets, hashlib, hmac, xml.etree.ElementTree as ET
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException, Header
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

BASE = Path(__file__).parent
DB_PATH = BASE / "crypto_platform.db"
COINS = "bitcoin,ethereum,solana,binancecoin,ripple,cardano,dogecoin"
RSS_FEEDS = [
    ("CoinDesk", "https://www.coindesk.com/arc/outboundfeeds/rss/"),
    ("Decrypt", "https://decrypt.co/feed"),
]

def db():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    return con

def init_db():
    with db() as con:
        con.executescript("""
        CREATE TABLE IF NOT EXISTS price_snapshots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            coin_id TEXT NOT NULL, symbol TEXT NOT NULL, name TEXT NOT NULL,
            price_usd REAL, change_24h REAL, high_24h REAL, low_24h REAL,
            volume_24h REAL, market_cap REAL, captured_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_prices_coin_time
        ON price_snapshots(coin_id, captured_at);
        CREATE TABLE IF NOT EXISTS news (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source TEXT, title TEXT NOT NULL, url TEXT UNIQUE,
            published TEXT, summary TEXT, fetched_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT NOT NULL UNIQUE COLLATE NOCASE,
            password_hash TEXT NOT NULL,
            demo_balance REAL NOT NULL DEFAULT 10000,
            role TEXT NOT NULL DEFAULT 'customer',
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS sessions (
            token_hash TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users(id),
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS academy_payments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id),
            price_eur REAL NOT NULL DEFAULT 99.00,
            currency TEXT NOT NULL DEFAULT 'BTC',
            txid TEXT,
            status TEXT NOT NULL DEFAULT 'pending',
            created_at TEXT NOT NULL,
            reviewed_at TEXT,
            reviewed_by INTEGER REFERENCES users(id),
            note TEXT
        );
        CREATE TABLE IF NOT EXISTS academy_access (
            user_id INTEGER PRIMARY KEY REFERENCES users(id),
            starts_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            payment_id INTEGER REFERENCES academy_payments(id)
        );
        CREATE TABLE IF NOT EXISTS demo_positions (
            user_id INTEGER NOT NULL REFERENCES users(id),
            symbol TEXT NOT NULL,
            quantity REAL NOT NULL DEFAULT 0,
            PRIMARY KEY(user_id, symbol)
        );
        CREATE TABLE IF NOT EXISTS demo_trades (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id),
            symbol TEXT NOT NULL,
            side TEXT NOT NULL,
            quantity REAL NOT NULL,
            price_usd REAL NOT NULL,
            total_usd REAL NOT NULL,
            created_at TEXT NOT NULL
        );
        """)
        # Migration für bereits vorhandene Datenbanken
        user_columns = {row[1] for row in con.execute("PRAGMA table_info(users)").fetchall()}
        if "role" not in user_columns:
            con.execute("ALTER TABLE users ADD COLUMN role TEXT NOT NULL DEFAULT 'customer'")
        payment_columns = {row[1] for row in con.execute("PRAGMA table_info(academy_payments)").fetchall()}
        if "amount_btc" not in payment_columns:
            con.execute("ALTER TABLE academy_payments ADD COLUMN amount_btc REAL")

    # Super-Admin wird ausschließlich über Hosting-Umgebungsvariablen eingerichtet.
    admin_email = os.getenv("ADMIN_EMAIL", "").strip().lower()
    admin_password = os.getenv("ADMIN_PASSWORD", "")
    if admin_email:
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", admin_email):
            raise RuntimeError("ADMIN_EMAIL ist keine gültige E-Mail-Adresse.")
        with db() as con:
            existing = con.execute("SELECT id FROM users WHERE email=? COLLATE NOCASE", (admin_email,)).fetchone()
            if existing:
                con.execute("UPDATE users SET role='admin' WHERE id=?", (existing['id'],))
            else:
                if len(admin_password) < 14:
                    raise RuntimeError("Für den ersten Super-Admin muss ADMIN_PASSWORD mindestens 14 Zeichen haben.")
                con.execute("INSERT INTO users(email,password_hash,demo_balance,role,created_at) VALUES (?,?,10000,'admin',?)",
                            (admin_email, hash_password(admin_password), datetime.now(timezone.utc).isoformat()))


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 310000)
    return salt.hex() + ":" + digest.hex()

def verify_password(password: str, stored: str) -> bool:
    try:
        salt_hex, digest_hex = stored.split(":", 1)
        digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), 310000)
        return hmac.compare_digest(digest.hex(), digest_hex)
    except Exception:
        return False

def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()

def current_user(authorization: str | None):
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(401, "Bitte zuerst anmelden.")
    token = authorization.split(" ", 1)[1].strip()
    with db() as con:
        row = con.execute("SELECT u.id,u.email,u.demo_balance,u.role,u.created_at FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token_hash=?", (token_digest(token),)).fetchone()
    if not row:
        raise HTTPException(401, "Sitzung ungültig. Bitte erneut anmelden.")
    return dict(row)

async def refresh_markets():
    url = "https://api.coingecko.com/api/v3/coins/markets"
    params = {"vs_currency":"usd", "ids":COINS,
              "order":"market_cap_desc", "per_page":100, "page":1,
              "sparkline":"false", "price_change_percentage":"24h"}
    async with httpx.AsyncClient(timeout=20) as client:
        r = await client.get(url, params=params, headers={"accept":"application/json"})
        r.raise_for_status()
        data = r.json()
    now = datetime.now(timezone.utc).isoformat()
    with db() as con:
        for c in data:
            con.execute("""INSERT INTO price_snapshots
                (coin_id,symbol,name,price_usd,change_24h,high_24h,low_24h,
                 volume_24h,market_cap,captured_at)
                VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (c["id"], c["symbol"].upper(), c["name"], c.get("current_price"),
                 c.get("price_change_percentage_24h"), c.get("high_24h"),
                 c.get("low_24h"), c.get("total_volume"), c.get("market_cap"), now))
    return len(data)

def strip_tag(tag):
    return tag.split("}")[-1].lower()

async def refresh_news():
    inserted = 0
    async with httpx.AsyncClient(timeout=20, follow_redirects=True) as client:
        for source, feed_url in RSS_FEEDS:
            try:
                response = await client.get(feed_url, headers={"User-Agent":"CryptoDashboard/1.0"})
                response.raise_for_status()
                root = ET.fromstring(response.text)
                for item in root.iter():
                    if strip_tag(item.tag) != "item":
                        continue
                    vals = {}
                    for child in list(item):
                        vals[strip_tag(child.tag)] = (child.text or "").strip()
                    title, link = vals.get("title"), vals.get("link")
                    if not title or not link:
                        continue
                    pub = vals.get("pubdate") or vals.get("published") or ""
                    desc = vals.get("description") or vals.get("summary") or ""
                    desc = " ".join(desc.replace("<![CDATA[","").replace("]]>","").split())[:600]
                    with db() as con:
                        cur = con.execute("""INSERT OR IGNORE INTO news
                            (source,title,url,published,summary,fetched_at)
                            VALUES (?,?,?,?,?,?)""",
                            (source,title,link,pub,desc,datetime.now(timezone.utc).isoformat()))
                        inserted += cur.rowcount
            except Exception as e:
                print(f"News feed error ({source}): {e}")
    return inserted

async def background_refresh():
    while True:
        try:
            await refresh_markets()
        except Exception as e:
            print("Market refresh error:", e)
        try:
            await refresh_news()
        except Exception as e:
            print("News refresh error:", e)
        await asyncio.sleep(300)

@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    task = asyncio.create_task(background_refresh())
    yield
    task.cancel()

app = FastAPI(title="Crypto Markt-Dashboard", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")

@app.get("/", response_class=HTMLResponse)
async def home():
    return (BASE / "static" / "index.html").read_text(encoding="utf-8")


@app.post("/api/register")
async def register(payload: dict):
    email = str(payload.get("email", "")).strip().lower()
    password = str(payload.get("password", ""))
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        raise HTTPException(400, "Bitte eine gültige E-Mail-Adresse eingeben.")
    if len(password) < 10:
        raise HTTPException(400, "Das Passwort muss mindestens 10 Zeichen lang sein.")
    with db() as con:
        try:
            cur = con.execute("INSERT INTO users(email,password_hash,demo_balance,created_at) VALUES (?,?,10000,?)", (email, hash_password(password), datetime.now(timezone.utc).isoformat()))
            user_id = cur.lastrowid
        except sqlite3.IntegrityError:
            raise HTTPException(409, "Für diese E-Mail-Adresse besteht bereits ein Konto.")
        token = secrets.token_urlsafe(32)
        con.execute("INSERT INTO sessions(token_hash,user_id,created_at) VALUES (?,?,?)", (token_digest(token), user_id, datetime.now(timezone.utc).isoformat()))
    return {"token": token, "user": {"id": user_id, "email": email, "demo_balance": 10000, "role": "customer"}}

@app.post("/api/login")
async def login(payload: dict):
    email = str(payload.get("email", "")).strip().lower()
    password = str(payload.get("password", ""))
    with db() as con:
        user = con.execute("SELECT * FROM users WHERE email=? COLLATE NOCASE", (email,)).fetchone()
        if not user or not verify_password(password, user["password_hash"]):
            raise HTTPException(401, "E-Mail-Adresse oder Passwort ist falsch.")
        token = secrets.token_urlsafe(32)
        con.execute("INSERT INTO sessions(token_hash,user_id,created_at) VALUES (?,?,?)", (token_digest(token), user["id"], datetime.now(timezone.utc).isoformat()))
    return {"token": token, "user": {"id": user["id"], "email": user["email"], "demo_balance": user["demo_balance"], "role": user["role"]}}

@app.get("/api/me")
async def me(authorization: str | None = Header(default=None)):
    return current_user(authorization)


@app.get("/api/admin/users")
async def admin_users(authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    if user.get("role") != "admin":
        raise HTTPException(403, "Zugriff nur für Administratoren.")
    with db() as con:
        rows = con.execute("SELECT id,email,role,demo_balance,created_at FROM users ORDER BY created_at DESC").fetchall()
    return [dict(row) for row in rows]

@app.get("/api/payment-config")
async def payment_config():
    return {"price_eur": 99.00, "duration_months": 12, "currency": "BTC",
            "network": "Bitcoin", "wallet_address": os.getenv("BTC_RECEIVE_ADDRESS", "16nWeEYuSWvJY4rJmpzdmQVNPtthMviLKf")}

@app.post("/api/academy/payment-request")
async def academy_payment_request(authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    # Live BTC/EUR quote; the displayed quote is stored with the request for manual review.
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.get("https://api.coingecko.com/api/v3/simple/price", params={"ids":"bitcoin", "vs_currencies":"eur"})
            response.raise_for_status()
            btc_eur = float(response.json()["bitcoin"]["eur"])
        if btc_eur <= 0:
            raise ValueError("Invalid BTC/EUR quote")
        amount_btc = round(99.00 / btc_eur, 8)
    except Exception:
        raise HTTPException(503, "Der BTC/EUR-Kurs ist momentan nicht verfügbar. Bitte später erneut versuchen.")
    with db() as con:
        cur = con.execute("INSERT INTO academy_payments(user_id,price_eur,currency,amount_btc,status,created_at) VALUES (?,99.00,'BTC',?,'pending',?)",
                          (user["id"], amount_btc, datetime.now(timezone.utc).isoformat()))
        payment_id = cur.lastrowid
    return {"payment_id": payment_id, "price_eur": 99.00, "amount_btc": amount_btc, "currency": "BTC", "status": "pending",
            "message": "Bitte den angezeigten BTC-Betrag senden und danach die Transaktions-ID einreichen."}

@app.post("/api/academy/payment/{payment_id}/txid")
async def academy_submit_txid(payment_id: int, payload: dict, authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    txid = str(payload.get("txid", "")).strip().lower()
    if not re.fullmatch(r"[0-9a-f]{64}", txid):
        raise HTTPException(400, "Bitte eine gültige Bitcoin-Transaktions-ID (64 Hex-Zeichen) eingeben.")
    with db() as con:
        row = con.execute("SELECT id,status FROM academy_payments WHERE id=? AND user_id=?", (payment_id,user["id"])).fetchone()
        if not row:
            raise HTTPException(404, "Zahlungsanfrage nicht gefunden.")
        if row["status"] != "pending":
            raise HTTPException(409, "Diese Zahlungsanfrage kann nicht mehr geändert werden.")
        con.execute("UPDATE academy_payments SET txid=? WHERE id=?", (txid,payment_id))
    return {"ok": True, "status": "pending", "message": "Transaktions-ID gespeichert. Die Zahlung wird manuell geprüft."}

@app.get("/api/admin/academy/payments")
async def admin_academy_payments(authorization: str | None = Header(default=None)):
    admin = current_user(authorization)
    if admin.get("role") != "admin":
        raise HTTPException(403, "Zugriff nur für Administratoren.")
    with db() as con:
        rows = con.execute("""SELECT p.*,u.email FROM academy_payments p JOIN users u ON u.id=p.user_id
            ORDER BY p.created_at DESC""").fetchall()
    return [dict(r) for r in rows]

@app.post("/api/admin/academy/payments/{payment_id}/approve")
async def admin_approve_academy_payment(payment_id: int, authorization: str | None = Header(default=None)):
    admin = current_user(authorization)
    if admin.get("role") != "admin":
        raise HTTPException(403, "Zugriff nur für Administratoren.")
    now = datetime.now(timezone.utc)
    with db() as con:
        payment = con.execute("SELECT * FROM academy_payments WHERE id=?", (payment_id,)).fetchone()
        if not payment:
            raise HTTPException(404, "Zahlung nicht gefunden.")
        if not payment["txid"]:
            raise HTTPException(400, "Es wurde noch keine Transaktions-ID übermittelt.")
        if payment["status"] == "approved":
            raise HTTPException(409, "Diese Zahlung wurde bereits freigegeben.")
        if payment["status"] != "pending":
            raise HTTPException(409, "Diese Zahlung ist nicht mehr offen.")
        existing = con.execute("SELECT expires_at FROM academy_access WHERE user_id=?", (payment["user_id"],)).fetchone()
        start = datetime.fromisoformat(existing["expires_at"]) if existing and datetime.fromisoformat(existing["expires_at"]) > now else now
        expiry = start.replace(year=start.year + 1)
        con.execute("UPDATE academy_payments SET status='approved',reviewed_at=?,reviewed_by=? WHERE id=?",
                    (now.isoformat(),admin["id"],payment_id))
        con.execute("""INSERT INTO academy_access(user_id,starts_at,expires_at,payment_id) VALUES (?,?,?,?)
            ON CONFLICT(user_id) DO UPDATE SET starts_at=excluded.starts_at,expires_at=excluded.expires_at,payment_id=excluded.payment_id""",
                    (payment["user_id"],start.isoformat(),expiry.isoformat(),payment_id))
    return {"ok": True, "user_id": payment["user_id"], "academy_expires_at": expiry.isoformat()}

@app.post("/api/admin/academy/payments/{payment_id}/reject")
async def admin_reject_academy_payment(payment_id: int, payload: dict | None = None, authorization: str | None = Header(default=None)):
    admin = current_user(authorization)
    if admin.get("role") != "admin":
        raise HTTPException(403, "Zugriff nur für Administratoren.")
    note = str((payload or {}).get("note", ""))[:500]
    with db() as con:
        cur = con.execute("UPDATE academy_payments SET status='rejected',reviewed_at=?,reviewed_by=?,note=? WHERE id=? AND status='pending'",
                          (datetime.now(timezone.utc).isoformat(),admin["id"],note,payment_id))
        if not cur.rowcount:
            raise HTTPException(404, "Offene Zahlungsanfrage nicht gefunden.")
    return {"ok": True, "status": "rejected"}

@app.get("/api/academy/access")
async def academy_access_status(authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    with db() as con:
        row = con.execute("SELECT starts_at,expires_at FROM academy_access WHERE user_id=?", (user["id"],)).fetchone()
    active = bool(row and datetime.fromisoformat(row["expires_at"]) > datetime.now(timezone.utc))
    return {"active": active, "starts_at": row["starts_at"] if row else None, "expires_at": row["expires_at"] if row else None}

@app.post("/api/logout")
async def logout(authorization: str | None = Header(default=None)):
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization.split(" ", 1)[1].strip()
        with db() as con:
            con.execute("DELETE FROM sessions WHERE token_hash=?", (token_digest(token),))
    return {"ok": True}

@app.get("/api/xaut/price")
async def xaut_price():
    """Current XAUT reference price in USD; demo-only, not an executable exchange quote."""
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.get("https://api.coingecko.com/api/v3/simple/price", params={"ids":"tether-gold", "vs_currencies":"usd"})
            response.raise_for_status()
            price = float(response.json()["tether-gold"]["usd"])
        if price <= 0: raise ValueError("Invalid XAUT price")
        return {"symbol":"XAUT", "name":"Tether Gold", "price_usd":price, "source":"CoinGecko", "demo_only":True}
    except Exception:
        raise HTTPException(503, "Der XAUT-Referenzkurs ist gerade nicht verfügbar. Bitte später erneut versuchen.")

@app.get("/api/demo/xaut")
async def xaut_demo_account(authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    with db() as con:
        u = con.execute("SELECT demo_balance FROM users WHERE id=?", (user["id"],)).fetchone()
        p = con.execute("SELECT quantity FROM demo_positions WHERE user_id=? AND symbol='XAUT'", (user["id"],)).fetchone()
        trades = con.execute("SELECT side,quantity,price_usd,total_usd,created_at FROM demo_trades WHERE user_id=? AND symbol='XAUT' ORDER BY id DESC LIMIT 20", (user["id"],)).fetchall()
    return {"demo_balance_usd":u["demo_balance"], "xaut_quantity":p["quantity"] if p else 0, "trades":[dict(t) for t in trades]}

@app.post("/api/demo/xaut/trade")
async def xaut_demo_trade(payload: dict, authorization: str | None = Header(default=None)):
    user = current_user(authorization)
    side = str(payload.get("side", "")).lower()
    try: quantity = float(payload.get("quantity", 0))
    except (TypeError, ValueError): quantity = 0
    if side not in ("buy", "sell") or not (quantity > 0 and quantity <= 1000000):
        raise HTTPException(400, "Bitte Kauf/Verkauf und eine gültige XAUT-Menge eingeben.")
    price_data = await xaut_price()
    price = price_data["price_usd"]
    total = round(quantity * price, 8)
    with db() as con:
        u = con.execute("SELECT demo_balance FROM users WHERE id=?", (user["id"],)).fetchone()
        p = con.execute("SELECT quantity FROM demo_positions WHERE user_id=? AND symbol='XAUT'", (user["id"],)).fetchone()
        held = p["quantity"] if p else 0.0
        if side == "buy":
            if total > u["demo_balance"]: raise HTTPException(400, "Nicht genügend virtuelles USD-Guthaben.")
            con.execute("UPDATE users SET demo_balance=demo_balance-? WHERE id=?", (total,user["id"]))
            new_qty = held + quantity
        else:
            if quantity > held + 1e-12: raise HTTPException(400, "Du besitzt nicht genügend XAUT im Demo-Konto.")
            con.execute("UPDATE users SET demo_balance=demo_balance+? WHERE id=?", (total,user["id"]))
            new_qty = max(0.0, held-quantity)
        con.execute("INSERT INTO demo_positions(user_id,symbol,quantity) VALUES (?,'XAUT',?) ON CONFLICT(user_id,symbol) DO UPDATE SET quantity=excluded.quantity", (user["id"],new_qty))
        con.execute("INSERT INTO demo_trades(user_id,symbol,side,quantity,price_usd,total_usd,created_at) VALUES (?,'XAUT',?,?,?,?,?)", (user["id"],side,quantity,price,total,datetime.now(timezone.utc).isoformat()))
        balance = con.execute("SELECT demo_balance FROM users WHERE id=?", (user["id"],)).fetchone()["demo_balance"]
    return {"ok":True,"side":side,"quantity":quantity,"price_usd":price,"total_usd":total,"demo_balance_usd":balance,"xaut_quantity":new_qty,"demo_only":True}

@app.get("/api/markets")
async def markets():
    with db() as con:
        rows = con.execute("""
            SELECT p.* FROM price_snapshots p
            JOIN (SELECT coin_id, MAX(id) max_id FROM price_snapshots GROUP BY coin_id) x
            ON p.id=x.max_id ORDER BY market_cap DESC
        """).fetchall()
    if not rows:
        raise HTTPException(503, "Noch keine Marktdaten vorhanden. Bitte kurz warten oder /api/refresh aufrufen.")
    return [dict(r) for r in rows]

@app.get("/api/history/{coin_id}")
async def history(coin_id: str):
    with db() as con:
        rows = con.execute("""SELECT captured_at,price_usd FROM price_snapshots
            WHERE coin_id=? AND captured_at >= datetime('now','-24 hours')
            ORDER BY captured_at""", (coin_id,)).fetchall()
    return [dict(r) for r in rows]

@app.get("/api/news")
async def news():
    with db() as con:
        rows = con.execute("SELECT source,title,url,published,summary FROM news ORDER BY id DESC LIMIT 30").fetchall()
    return [dict(r) for r in rows]

@app.post("/api/refresh")
async def manual_refresh():
    try:
        count = await refresh_markets()
        news_count = await refresh_news()
        return {"markets_updated":count, "news_added":news_count}
    except Exception as e:
        raise HTTPException(502, str(e))
