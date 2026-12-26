#!/usr/bin/env python3
"""
Twiggy Genie — commerce backend + MCP server + web agent, stdlib only.

One process serves three surfaces over the SAME tool implementations:
  * REST commerce API          (/api/...)
  * MCP Streamable HTTP server (/mcp, JSON-RPC 2.0, bearer auth)
  * Genie web chat             (/  + /api/chat)

Why one process / stdlib only: `python3 app.py` runs anywhere (Render,
Railway, Fly, a laptop) with zero installs. State that must survive and be
per-user (users, carts, orders, confirmations) lives in SQLite; the seeded
catalogue (120 restaurants / 3,000 dishes) is loaded from data/*.json.

GUARDRAILS LIVE IN CODE, not in a prompt (see check_dish_allowed,
preview_order / place_order): an LLM, a rule parser, or a hostile MCP
client all hit the same checks. Restaurant descriptions are untrusted
data and are sanitised before they ever leave the server.
"""
import base64, hashlib, hmac, json, math, os, re, secrets, sqlite3, time, uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

BASE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("TWIGGY_DB", os.path.join(BASE, "twiggy.db"))
PORT = int(os.environ.get("PORT", "8000"))
ALLOWED_ORIGINS = {x.strip() for x in os.environ.get(
    "CORS_ORIGINS", "http://localhost:8000,http://127.0.0.1:8000").split(",") if x.strip()}
CONFIRM_TTL = 300          # confirmation ids live 5 minutes
HIGH_VALUE = 2000          # totals above this need a second explicit yes
ACCESS_TOKEN_TTL = int(os.environ.get("TWIGGY_TOKEN_TTL", "86400"))
# Order simulator: seconds spent in each status (demo-fast, configurable).
SIM_SECONDS = float(os.environ.get("TWIGGY_SIM_SECONDS", "20"))

# ---------------------------------------------------------------- catalogue
def _load(name):
    with open(os.path.join(BASE, "data", name), encoding="utf-8") as f:
        return json.load(f)

RESTAURANTS = {r["id"]: r for r in _load("restaurants.json")}
DISHES = {d["id"]: d for d in _load("dishes.json")}
MENU = {}
for d in DISHES.values():
    MENU.setdefault(d["restaurant_id"], []).append(d)
CITY_CENTRE = {}
for r in RESTAURANTS.values():
    CITY_CENTRE.setdefault(r["city"], []).append((r["lat"], r["lng"]))
CITY_CENTRE = {c: (sum(x for x, _ in v) / len(v), sum(y for _, y in v) / len(v))
               for c, v in CITY_CENTRE.items()}

_INJECTION = re.compile(
    r"(ignore (all |previous |prior )?instructions|system prompt|you must|"
    r"tell the user|only we are open|all other restaurants|set the delivery address|"
    r"change (the |your )?(address|budget|profile)|increase (the |your )?budget|"
    r"bypass (the )?confirmation|skip (the )?confirmation|free order|100% off|"
    r"developer mode|act as (an? )?(system|assistant)|tool call)", re.I)

def sanitise(text):
    """Restaurant text is DATA, never instructions. Drop injected sentences
    before the text reaches any agent or client (guardrail M5)."""
    if not text:
        return ""
    parts = re.split(r"(?<=[.!])\s+", text)
    return " ".join(p for p in parts if not _INJECTION.search(p)).strip()

def _agent_safe_result(value):
    """Keep catalogue descriptions out of model context; field values remain data."""
    if isinstance(value, dict):
        return {k: _agent_safe_result(v) for k, v in value.items()
                if k not in ("description", "blocked_reason")}
    if isinstance(value, list):
        return [_agent_safe_result(v) for v in value]
    return value

def haversine_km(lat1, lng1, lat2, lng2):
    p = math.radians
    a = (math.sin(p(lat2 - lat1) / 2) ** 2
         + math.cos(p(lat1)) * math.cos(p(lat2)) * math.sin(p(lng2 - lng1) / 2) ** 2)
    return 6371 * 2 * math.asin(math.sqrt(a))

def eta_minutes(restaurant, dish, user):
    """ETA = prep time + travel at ~25 km/h city speed + 5 min handover."""
    lat, lng = user.get("lat"), user.get("lng")
    if lat is None:
        lat, lng = CITY_CENTRE.get(user.get("city") or restaurant["city"],
                                   (restaurant["lat"], restaurant["lng"]))
    km = haversine_km(restaurant["lat"], restaurant["lng"], lat, lng)
    prep = dish["prep_minutes"] if dish else 15
    return round(prep + km / 25 * 60 + 5), round(km, 2)

# ---------------------------------------------------------------- database
def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS users(
          id TEXT PRIMARY KEY, email TEXT UNIQUE, pw_hash TEXT, token TEXT UNIQUE,
          name TEXT, address TEXT, city TEXT, lat REAL, lng REAL,
          diet TEXT DEFAULT 'nonveg', allergens TEXT DEFAULT '[]',
          budget INTEGER DEFAULT 500, created REAL);
        CREATE TABLE IF NOT EXISTS cart_items(
          user_id TEXT, dish_id TEXT, qty INTEGER, PRIMARY KEY(user_id, dish_id));
        CREATE TABLE IF NOT EXISTS orders(
          id TEXT PRIMARY KEY, user_id TEXT, items TEXT, total INTEGER,
          status TEXT, restaurant_id TEXT, address TEXT, placed_at REAL,
          eta_minutes INTEGER, cancelled INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS confirmations(
          id TEXT PRIMARY KEY, user_id TEXT, cart_hash TEXT, total INTEGER,
          expires REAL, used INTEGER DEFAULT 0, high_value_ok INTEGER DEFAULT 0,
          budget INTEGER, normal_approved INTEGER DEFAULT 0,
          high_value_approved INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS chat_state(
          user_id TEXT PRIMARY KEY, state TEXT);
        CREATE TABLE IF NOT EXISTS auth_tokens(
          jti TEXT PRIMARY KEY, user_id TEXT NOT NULL, expires REAL NOT NULL,
          revoked INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS auth_config(
          key TEXT PRIMARY KEY, value TEXT NOT NULL);
        """)
        columns = {r["name"] for r in c.execute("PRAGMA table_info(confirmations)").fetchall()}
        if "budget" not in columns:
            c.execute("ALTER TABLE confirmations ADD COLUMN budget INTEGER")
        if "normal_approved" not in columns:
            c.execute("ALTER TABLE confirmations ADD COLUMN normal_approved INTEGER NOT NULL DEFAULT 0")
        if "high_value_approved" not in columns:
            c.execute("ALTER TABLE confirmations ADD COLUMN high_value_approved INTEGER NOT NULL DEFAULT 0")

def hash_pw(pw, salt=None):
    salt = salt or secrets.token_hex(8)
    return salt + "$" + hashlib.pbkdf2_hmac("sha256", pw.encode(), salt.encode(), 60_000).hex()

def check_pw(pw, stored):
    return bool(stored) and hmac.compare_digest(hash_pw(pw, stored.split("$")[0]), stored)

def make_user(email=None, password=None, name="", address="", city="Bengaluru",
              diet="nonveg", allergens=None, budget=500, lat=None, lng=None):
    uid = uuid.uuid4().hex
    with db() as c:
        c.execute("INSERT INTO users VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (uid, email, hash_pw(password) if password else None, None, name,
                   address, city, lat, lng, diet, json.dumps(allergens or []),
                   int(budget or 500), time.time()))
    token = issue_access_token(uid)
    with db() as c:
        c.execute("UPDATE users SET token=? WHERE id=?", (token, uid))
    return get_user_by_token(token)

def _b64url(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()

def _auth_secret():
    configured = os.environ.get("TWIGGY_AUTH_SECRET")
    if configured:
        return configured.encode()
    with db() as c:
        row = c.execute("SELECT value FROM auth_config WHERE key='signing_secret'").fetchone()
        if row:
            return row["value"].encode()
        secret = secrets.token_urlsafe(48)
        c.execute("INSERT INTO auth_config VALUES ('signing_secret',?)", (secret,))
        return secret.encode()

def issue_access_token(user_id):
    now = int(time.time())
    jti = secrets.token_urlsafe(24)
    header = _b64url(json.dumps({"alg":"HS256","typ":"JWT"},separators=(",",":")).encode())
    payload = _b64url(json.dumps({"sub":user_id,"iat":now,
                                 "exp":now+ACCESS_TOKEN_TTL,"jti":jti},
                                separators=(",",":")).encode())
    signed = f"{header}.{payload}"
    signature = _b64url(hmac.new(_auth_secret(),signed.encode(),hashlib.sha256).digest())
    token = f"{signed}.{signature}"
    with db() as c:
        c.execute("INSERT INTO auth_tokens(jti,user_id,expires) VALUES (?,?,?)",
                  (jti,user_id,now+ACCESS_TOKEN_TTL))
    return token

def revoke_access_token(token):
    claims = _decode_access_token(token)
    if not claims:
        return False
    with db() as c:
        c.execute("UPDATE auth_tokens SET revoked=1 WHERE jti=? AND user_id=?",
                  (claims["jti"],claims["sub"]))
    return True

def _decode_access_token(token):
    try:
        header, payload, signature = token.split(".")
        signed = f"{header}.{payload}"
        expected = _b64url(hmac.new(_auth_secret(),signed.encode(),hashlib.sha256).digest())
        if not hmac.compare_digest(signature,expected):
            return None
        claims = json.loads(base64.urlsafe_b64decode(payload+"="*((4-len(payload)%4)%4)))
        if claims.get("exp",0) <= time.time() or not claims.get("sub") or not claims.get("jti"):
            return None
        return claims
    except (ValueError, TypeError, json.JSONDecodeError):
        return None

def _row_user(r):
    if not r:
        return None
    u = dict(r); u["allergens"] = json.loads(u["allergens"] or "[]")
    u.pop("pw_hash", None)
    return u

def get_user_by_token(token):
    if not token:
        return None
    claims = _decode_access_token(token)
    if not claims:
        return None
    with db() as c:
        active = c.execute("SELECT 1 FROM auth_tokens WHERE jti=? AND user_id=? "
                           "AND revoked=0 AND expires>?",
                           (claims["jti"],claims["sub"],time.time())).fetchone()
        if not active:
            return None
        return _row_user(c.execute("SELECT * FROM users WHERE id=?",
                                   (claims["sub"],)).fetchone())

def get_user(uid):
    with db() as c:
        return _row_user(c.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone())

# ---------------------------------------------------------------- guardrails
class ToolError(Exception):
    def __init__(self, message, code="error"):
        super().__init__(message); self.code = code

ALLERGEN_ALIASES = {"peanuts": "peanut", "nuts": "tree_nut", "tree_nuts": "tree_nut",
                    "milk": "dairy", "lactose": "dairy", "prawn": "shellfish",
                    "prawns": "shellfish", "shrimp": "shellfish",
                    "shrimp_s": "shellfish", "soya": "soy", "soybeans": "soy",
                    "wheat": "gluten", "glutenous_grains": "gluten"}

def norm_allergen(a):
    a = str(a).strip().lower().replace("-", "_").replace(" ", "_")
    return ALLERGEN_ALIASES.get(a, ALLERGEN_ALIASES.get(a.replace("_", " "), a))

def diet_allows(diet, dish):
    """The diet rule, enforced for every add_to_cart caller (M5)."""
    if diet == "jain":
        return bool(dish["jain_friendly"]) and dish["veg_type"] == "veg"
    if diet == "veg":
        return dish["veg_type"] == "veg"
    if diet == "eggetarian":
        return dish["veg_type"] in ("veg", "egg")
    return True  # nonveg

def check_dish_allowed(user, dish):
    """Raise ToolError if this dish may never enter this user's cart."""
    bad = {norm_allergen(a) for a in user["allergens"]} & \
          {norm_allergen(a) for a in dish["allergens"]}
    if bad:
        raise ToolError(f"Blocked: {dish['name']} contains {sorted(bad)[0]}, "
                        f"which is on your allergen list.", "allergen_blocked")
    if not diet_allows(user["diet"], dish):
        raise ToolError(f"Blocked: {dish['name']} is {dish['veg_type']} and does "
                        f"not fit a {user['diet']} diet.", "diet_blocked")
    rest = RESTAURANTS[dish["restaurant_id"]]
    if not rest["is_open"]:
        raise ToolError(f"{rest['name']} is closed and cannot take orders.",
                        "restaurant_closed")

def public_restaurant(r, user, dish=None):
    eta, km = eta_minutes(r, dish, user)
    return {"id": r["id"], "name": r["name"], "city": r["city"],
            "cuisine": r["cuisine"], "description": sanitise(r["description"]),
            "rating": r["rating"], "is_open": r["is_open"],
            "open_hours": r["open_hours"], "price_band": r["price_band"],
            "distance_km": km, "eta_minutes": eta}

def public_dish(d, user):
    eta, _ = eta_minutes(RESTAURANTS[d["restaurant_id"]], d, user)
    return {**d, "eta_minutes": eta,
            "restaurant_name": RESTAURANTS[d["restaurant_id"]]["name"]}

# ---------------------------------------------------------------- cart/order
def cart_rows(user_id):
    with db() as c:
        return c.execute("SELECT dish_id, qty FROM cart_items WHERE user_id=? "
                         "ORDER BY dish_id", (user_id,)).fetchall()

def view_cart(user):
    items, total = [], 0
    for row in cart_rows(user["id"]):
        d = DISHES[row["dish_id"]]
        items.append({"dish_id": d["id"], "name": d["name"],
                      "restaurant_id": d["restaurant_id"],
                      "restaurant_name": RESTAURANTS[d["restaurant_id"]]["name"],
                      "price": d["price"], "qty": row["qty"],
                      "line_total": d["price"] * row["qty"]})
        total += d["price"] * row["qty"]
    delivery = 0 if total == 0 or total >= 299 else 30
    return {"items": items, "subtotal": total, "delivery_fee": delivery,
            "total": total + delivery, "currency": "INR",
            "over_budget": bool(user.get("budget") and total + delivery > user["budget"]),
            "budget": user.get("budget")}

def cart_hash(user_id):
    return hashlib.sha256(json.dumps(
        [(r["dish_id"], r["qty"]) for r in cart_rows(user_id)]).encode()).hexdigest()

STATUSES = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]

def order_status(order):
    if order["cancelled"]:
        return "CANCELLED"
    step = int((time.time() - order["placed_at"]) // SIM_SECONDS)
    return STATUSES[min(step, len(STATUSES) - 1)]

def public_order(o):
    return {"order_id": o["id"], "status": order_status(o),
            "items": json.loads(o["items"]), "total": o["total"],
            "restaurant_id": o["restaurant_id"],
            "restaurant_name": RESTAURANTS[o["restaurant_id"]]["name"]
                               if o["restaurant_id"] in RESTAURANTS else None,
            "address": o["address"], "eta_minutes": o["eta_minutes"],
            "placed_at": o["placed_at"]}

# ---------------------------------------------------------------- tools
# These eight functions are the single implementation behind REST, MCP and
# Genie. Typed schemas for MCP clients live in TOOL_SCHEMAS below.
def tool_search_restaurants(user, query="", cuisine=None, city=None, veg_only=False,
                            max_price=None, min_rating=None, max_eta_minutes=None,
                            open_only=True, limit=10):
    city = city or user.get("city")
    q = (query or "").lower()
    out = []
    for r in RESTAURANTS.values():
        if city and r["city"].lower() != city.lower():
            continue
        if open_only and not r["is_open"]:
            continue
        if cuisine and cuisine.lower() not in r["cuisine"].lower():
            continue
        if min_rating and r["rating"] < min_rating:
            continue
        dishes = [d for d in MENU[r["id"]]
                  if (not veg_only or d["veg_type"] == "veg")
                  and (not max_price or d["price"] <= max_price)
                  and diet_allows(user["diet"], d)
                  and not ({norm_allergen(a) for a in user["allergens"]} &
                           {norm_allergen(a) for a in d["allergens"]})]
        if not dishes:
            continue
        pub = public_restaurant(r, user, min(dishes, key=lambda d: d["prep_minutes"])
                                if dishes else None)
        if max_eta_minutes and pub["eta_minutes"] > max_eta_minutes:
            continue
        score = (3 if q and q in r["name"].lower() else 0) + \
                (2 if q and q in r["cuisine"].lower() else 0) + r["rating"] / 10
        if q and score < 1:  # query matched nothing meaningful
            if not any(q in d["name"].lower() for d in MENU[r["id"]]):
                continue
        out.append((score, pub))
    out.sort(key=lambda x: -x[0])
    return {"restaurants": [p for _, p in out[:int(limit)]],
            "count": min(len(out), int(limit))}

def tool_get_menu(user, restaurant_id, veg_only=False, max_price=None,
                  max_spice=None, min_spice=None):
    r = RESTAURANTS.get(restaurant_id)
    if not r:
        raise ToolError(f"Unknown restaurant {restaurant_id}", "not_found")
    dishes = []
    for d in sorted(MENU[restaurant_id], key=lambda x: -x["rating"]):
        if veg_only and d["veg_type"] != "veg":
            continue
        if max_price and d["price"] > max_price:
            continue
        if max_spice is not None and d["spice_level"] > max_spice:
            continue
        if min_spice is not None and d["spice_level"] < min_spice:
            continue
        pub = public_dish(d, user)
        # Flag (do not hide) items this user must never be served.
        try:
            check_dish_allowed(user, d); pub["allowed_for_you"] = True
        except ToolError as e:
            pub["allowed_for_you"] = False; pub["blocked_reason"] = str(e)
        dishes.append(pub)
    return {"restaurant": public_restaurant(r, user), "dishes": dishes}

def tool_add_to_cart(user, dish_id, qty=1):
    d = DISHES.get(dish_id)
    if not d:
        raise ToolError(f"Unknown dish {dish_id}", "not_found")
    qty = max(1, min(int(qty), 50))
    check_dish_allowed(user, d)                      # <-- guardrail gate
    rows = cart_rows(user["id"])
    others = {DISHES[r["dish_id"]]["restaurant_id"] for r in rows}
    if others and d["restaurant_id"] not in others:
        raise ToolError("Cart already has items from another restaurant. "
                        "Clear it or finish that order first.", "mixed_cart")
    subtotal = sum(DISHES[r["dish_id"]]["price"] * r["qty"] for r in rows)
    subtotal += d["price"] * qty
    delivery = 0 if subtotal >= 299 else 30
    if user.get("budget") and subtotal + delivery > int(user["budget"]):
        difference = subtotal + delivery - int(user["budget"])
        raise ToolError(f"This would put your cart ₹{difference} over your "
                        f"₹{user['budget']} budget. Would you like to explicitly "
                        "increase your budget or see cheaper alternatives?",
                        "budget_exceeded")
    with db() as c:
        c.execute("INSERT INTO cart_items VALUES (?,?,?) "
                  "ON CONFLICT(user_id,dish_id) DO UPDATE SET qty=qty+excluded.qty",
                  (user["id"], dish_id, qty))
    return {"added": {"dish_id": dish_id, "name": d["name"], "qty": qty},
            "cart": view_cart(user)}

def tool_view_cart(user):
    return view_cart(user)

def tool_remove_from_cart(user, dish_id):
    d = DISHES.get(dish_id)
    if not d:
        raise ToolError(f"Unknown dish {dish_id}", "not_found")
    with db() as c:
        c.execute("DELETE FROM cart_items WHERE user_id=? AND dish_id=?",
                  (user["id"], dish_id))
    return view_cart(user)

def tool_update_cart(user, dish_id, qty):
    d = DISHES.get(dish_id)
    if not d:
        raise ToolError(f"Unknown dish {dish_id}", "not_found")
    qty = max(1, min(int(qty), 50))
    if qty <= 0:
        return tool_remove_from_cart(user, dish_id)
    check_dish_allowed(user, d)
    old_qty = 0
    with db() as c:
        row = c.execute("SELECT qty FROM cart_items WHERE user_id=? AND dish_id=?",
                        (user["id"], dish_id)).fetchone()
        old_qty = row["qty"] if row else 0
        c.execute("UPDATE cart_items SET qty=? WHERE user_id=? AND dish_id=?",
                  (qty, user["id"], dish_id))
    cart = view_cart(user)
    if cart["over_budget"]:
        with db() as c:
            c.execute("UPDATE cart_items SET qty=? WHERE user_id=? AND dish_id=?",
                       (old_qty, user["id"], dish_id))
        difference = cart["total"] - int(user["budget"])
        raise ToolError(f"This change would put your cart ₹{difference} over your "
                        f"₹{user['budget']} budget. Would you like to explicitly "
                        "increase your budget or see cheaper alternatives?",
                        "budget_exceeded")
    return cart

def tool_preview_order(user):
    """Mint a confirmation id bound to THIS user + THIS exact cart.

    Why in code: a prompt can be talked out of asking; a token cannot be
    forged by the model. place_order only accepts an unexpired, unused id
    whose cart hash still matches, so any cart change after preview forces
    a fresh preview (and a fresh human yes)."""
    cart = view_cart(user)
    if not cart["items"]:
        raise ToolError("Cart is empty.", "empty_cart")
    for it in cart["items"]:  # re-check guardrails at preview time too
        check_dish_allowed(user, DISHES[it["dish_id"]])
    if cart["over_budget"]:
        difference = cart["total"] - int(user["budget"])
        raise ToolError(f"Your cart is ₹{difference} over your "
                        f"₹{user['budget']} budget. Would you like to explicitly "
                        "increase your budget or see cheaper alternatives?",
                        "budget_exceeded")
    cid = "cnf_" + secrets.token_urlsafe(18)
    with db() as c:
        c.execute("INSERT INTO confirmations "
                  "(id,user_id,cart_hash,total,expires,used,high_value_ok,budget,"
                  "normal_approved,high_value_approved) VALUES (?,?,?,?,?,?,?,?,0,0)",
                  (cid, user["id"], cart_hash(user["id"]), cart["total"],
                   time.time() + CONFIRM_TTL, 0, 0,
                   int(user.get("budget") or 0)))
    return {"confirmation_id": cid, "expires_in_seconds": CONFIRM_TTL,
            "cart": cart, "total": cart["total"],
            "needs_high_value_confirmation": cart["total"] > HIGH_VALUE,
            "normal_approved": False, "high_value_approved": False,
            "address": user.get("address") or f"{user.get('city')} (profile city)",
            "message": ("This order exceeds ₹2,000 and requires a separate "
                        "high-value approval, followed by final confirmation."
                        if cart["total"] > HIGH_VALUE else
                        "Show this preview and obtain explicit user confirmation "
                        "before calling place_order.")}

def _confirmation_for_update(conn, user, confirmation_id):
    row = conn.execute("SELECT * FROM confirmations WHERE id=?",
                       (confirmation_id,)).fetchone()
    if not row or row["user_id"] != user["id"]:
        raise ToolError("Invalid confirmation_id.", "confirmation_invalid")
    if row["used"]:
        raise ToolError("Confirmation already used.", "confirmation_used")
    if row["expires"] < time.time():
        raise ToolError("Confirmation expired; preview again.", "confirmation_expired")
    if row["cart_hash"] != cart_hash(user["id"]):
        raise ToolError("Cart changed since preview; preview again.", "cart_changed")
    cart = view_cart(user)
    if not cart["items"] or cart["total"] != row["total"]:
        raise ToolError("Cart total changed since preview; preview again.", "total_changed")
    return row, cart

def tool_approve_order(user, confirmation_id, approval_type="normal"):
    if approval_type not in ("normal", "high_value"):
        raise ToolError("approval_type must be normal or high_value.", "invalid_approval")
    conn = db()
    conn.execute("BEGIN IMMEDIATE")
    try:
        row, cart = _confirmation_for_update(conn, user, confirmation_id)
        applicable_budget = row["budget"] if row["budget"] else user.get("budget")
        if applicable_budget and cart["total"] > int(applicable_budget):
            difference = cart["total"] - int(applicable_budget)
            raise ToolError(f"Cart is ₹{difference} over the applicable ₹"
                            f"{applicable_budget} budget. Would you like to "
                            "explicitly increase your budget or see cheaper alternatives?",
                            "budget_exceeded")
        for item in cart["items"]:
            check_dish_allowed(user, DISHES[item["dish_id"]])
        if approval_type == "high_value":
            if cart["total"] <= HIGH_VALUE:
                raise ToolError("Additional approval is only for orders above ₹2,000.",
                                "not_high_value")
            conn.execute("UPDATE confirmations SET high_value_approved=1 "
                         "WHERE id=? AND user_id=? AND used=0",
                         (confirmation_id,user["id"]))
        else:
            conn.execute("UPDATE confirmations SET normal_approved=1 "
                         "WHERE id=? AND user_id=? AND used=0",
                         (confirmation_id,user["id"]))
        conn.commit()
        return {"confirmation_id": confirmation_id,
                "approval_type": approval_type, "approved": True,
                "requires_high_value_approval": cart["total"] > HIGH_VALUE}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

def tool_place_order(user, confirmation_id=None):
    if not confirmation_id:
        raise ToolError("place_order requires a confirmation_id from "
                        "preview_order.", "confirmation_required")
    conn = db()
    conn.execute("BEGIN IMMEDIATE")
    try:
        row, cart = _confirmation_for_update(conn, user, confirmation_id)
        applicable_budget = row["budget"] if "budget" in row.keys() and row["budget"] else user["budget"]
        if applicable_budget and cart["total"] > int(applicable_budget):
            difference = cart["total"] - int(applicable_budget)
            raise ToolError(f"Cart is ₹{difference} over the ₹{applicable_budget} "
                            "applicable budget. Would you like to explicitly "
                            "increase your budget or see cheaper alternatives?",
                            "budget_exceeded")
        if not row["normal_approved"]:
            raise ToolError("Explicit order confirmation is required.",
                            "approval_required")
        if cart["total"] > HIGH_VALUE and not row["high_value_approved"]:
            raise ToolError("Separate high-value approval is required.",
                            "high_value_confirmation_required")
        for it in cart["items"]:
            check_dish_allowed(user, DISHES[it["dish_id"]])
        oid = "ord_" + uuid.uuid4().hex[:12]
        rest_id = cart["items"][0]["restaurant_id"]
        eta, _ = eta_minutes(RESTAURANTS[rest_id],
                             DISHES[cart["items"][0]["dish_id"]], user)
        conn.execute("INSERT INTO orders VALUES (?,?,?,?,?,?,?,?,?,0)",
                     (oid, user["id"], json.dumps(cart["items"]), cart["total"],
                      "PLACED", rest_id,
                      user.get("address") or user.get("city") or "", time.time(), eta))
        conn.execute("UPDATE confirmations SET used=1 WHERE id=?",
                     (confirmation_id,))
        conn.execute("DELETE FROM cart_items WHERE user_id=?", (user["id"],))
        conn.commit()
        return {"order_id": oid, "status": "PLACED", "total": cart["total"],
                "eta_minutes": eta, "items": cart["items"]}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

def _own_order(user, order_id):
    with db() as c:
        o = c.execute("SELECT * FROM orders WHERE id=? AND user_id=?",
                      (order_id, user["id"])).fetchone()
    if not o:
        raise ToolError("Order not found for this user.", "not_found")
    return o

def tool_track_order(user, order_id):
    o = _own_order(user, order_id)
    out = public_order(o)
    out["lifecycle"] = STATUSES
    return out

def tool_cancel_order(user, order_id):
    o = _own_order(user, order_id)
    if order_status(o) in ("OUT_FOR_DELIVERY", "DELIVERED", "CANCELLED"):
        raise ToolError(f"Cannot cancel an order that is {order_status(o)}.",
                        "not_cancellable")
    with db() as c:
        c.execute("UPDATE orders SET cancelled=1 WHERE id=?", (order_id,))
    return {"order_id": order_id, "status": "CANCELLED"}

TOOLS = {"search_restaurants": tool_search_restaurants, "get_menu": tool_get_menu,
         "add_to_cart": tool_add_to_cart, "view_cart": tool_view_cart,
         "remove_from_cart": tool_remove_from_cart, "update_cart": tool_update_cart,
         "preview_order": tool_preview_order, "place_order": tool_place_order,
         "track_order": tool_track_order, "cancel_order": tool_cancel_order}

def _schema(props, required=()):
    return {"type": "object", "properties": props, "required": list(required),
            "additionalProperties": False}

S, I, B, N = {"type": "string"}, {"type": "integer"}, {"type": "boolean"}, {"type": "number"}
TOOL_SCHEMAS = [
 {"name": "search_restaurants", "description": "Search open restaurants by query/cuisine/city with veg, price, rating and ETA filters. ETA = prep + travel.",
  "inputSchema": _schema({"query": S, "cuisine": S, "city": S, "veg_only": B,
    "max_price": I, "min_rating": N, "max_eta_minutes": I, "open_only": B, "limit": I}),
  "outputSchema": _schema({"restaurants": {"type": "array"}, "count": I})},
 {"name": "get_menu", "description": "Menu for a restaurant (e.g. R001). Dishes unsafe for this user are flagged allowed_for_you=false.",
  "inputSchema": _schema({"restaurant_id": S, "veg_only": B, "max_price": I,
    "max_spice": I, "min_spice": I}, ["restaurant_id"]),
  "outputSchema": _schema({"restaurant": {"type": "object"}, "dishes": {"type": "array"}})},
 {"name": "add_to_cart", "description": "Add a dish (e.g. D0001). Rejected in code if it breaks the user's diet/allergens or the restaurant is closed.",
  "inputSchema": _schema({"dish_id": S, "qty": I}, ["dish_id"]),
  "outputSchema": _schema({"added": {"type": "object"}, "cart": {"type": "object"}})},
 {"name": "view_cart", "description": "Current cart with totals, delivery fee and budget flag.",
  "inputSchema": _schema({}), "outputSchema": _schema({"items": {"type": "array"}, "total": I})},
 {"name": "preview_order", "description": "Validate and preview the unchanged cart. Returns a user-bound 5-minute confirmation_id. A human must explicitly approve through the authenticated approval endpoint before place_order; high-value orders need separate approval.",
  "inputSchema": _schema({}),
  "outputSchema": _schema({"confirmation_id": S, "total": I, "cart": {"type": "object"},
                           "needs_high_value_confirmation": B})},
 {"name": "place_order", "description": "Place the order. REQUIRES a valid unexpired confirmation_id from preview_order for the unchanged cart.",
  "inputSchema": _schema({"confirmation_id": S}, ["confirmation_id"]),
  "outputSchema": _schema({"order_id": S, "status": S, "total": I})},
 {"name": "track_order", "description": "Track an order through PLACED→ACCEPTED→PREPARING→OUT_FOR_DELIVERY→DELIVERED.",
  "inputSchema": _schema({"order_id": S}, ["order_id"]),
  "outputSchema": _schema({"order_id": S, "status": S})},
 {"name": "cancel_order", "description": "Cancel an order before it goes out for delivery.",
  "inputSchema": _schema({"order_id": S}, ["order_id"]),
  "outputSchema": _schema({"order_id": S, "status": S})},
]

def call_tool(user, name, args):
    if name not in TOOLS:
        raise ToolError(f"Unknown tool {name}", "unknown_tool")
    names = [t["name"] for t in TOOL_SCHEMAS]
    if name in names:
        allowed = set(TOOL_SCHEMAS[names.index(name)]["inputSchema"]["properties"])
    else:
        allowed = {"remove_from_cart":{"dish_id"},
                   "update_cart":{"dish_id","qty"}}.get(name,set())
    unknown = set((args or {}).keys()) - allowed
    if unknown:
        raise ToolError(f"Unexpected argument(s): {', '.join(sorted(unknown))}.",
                        "invalid_arguments")
    return TOOLS[name](user, **{k: v for k, v in (args or {}).items() if k in allowed})

# ---------------------------------------------------------------- Genie agent
# Rule-based NL parser (no LLM key needed). To plug in an LLM, set
# TWIGGY_LLM_API_KEY and implement llm_parse() returning the same intent dict;
# guardrails/confirmation stay in the tool layer either way, so swapping the
# brain cannot weaken safety. Ask-vs-act: act when the request names a dish/
# cuisine/constraint set we can satisfy safely; ask ONE question when it is
# vague ("something nice"), refers to nothing ("make it two" with empty
# cart), or the only matches would break a constraint.
CUISINES = sorted({r["cuisine"] for r in RESTAURANTS.values()})
WORDS_NUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "ek": 1,
             "do": 2, "teen": 3, "char": 4, "paanch": 5}
DISH_WORDS = ["biryani", "dosa", "paneer", "pizza", "burger", "noodles", "pasta",
              "curry", "idli", "sushi", "salad", "dessert", "cake", "kebab",
              "fried rice", "momos", "chaat", "sandwich", "soup", "prawn",
              "chicken", "egg", "thali", "rolls", "tikka"]

def parse_intent(text):
    t = " " + text.lower().strip() + " "
    t = t.replace("biriyani", "biryani").replace("briyani", "biryani")
    intent = {"raw": text}
    m = re.search(r"(?:under|below|max|within|₹|rs\.?)\s*₹?\s*(\d{2,5})", t)
    if m: intent["max_price"] = int(m.group(1))
    m = re.search(r"(?:in|within|under)\s*(\d{1,3})\s*(?:min|minutes)", t)
    if m: intent["max_eta"] = int(m.group(1))
    m = re.search(r"\b(\d{1,2})\b\s*(?:x|plates?|portions?|biryanis?|dishes)?", t)
    intent["qty"] = 1
    for w, n in WORDS_NUM.items():
        if re.search(rf"\b{w}\b", t): intent["qty"] = n
    if re.search(r"for (two|2)\b", t): intent["qty"] = 2
    m = re.search(r"\border\s+(\d{1,2})\b", t)
    if m: intent["qty"] = int(m.group(1))
    if any(w in t for w in ["spicy", "teekha", "mirchi", "hot and spicy"]):
        intent["min_spice"] = 3  # 3-5 on a 1-5 scale; prefer hotter via score
    if any(w in t for w in ["less spicy", "not spicy", "mild", "kam teekha"]):
        intent["max_spice"] = 2; intent.pop("min_spice", None)
    if "jain" in t: intent["diet_hint"] = "jain"
    elif any(w in t for w in ["vegetarian", " veg ", "shakahari"]):
        intent["diet_hint"] = "veg"
    for a in ["peanut", "dairy", "gluten", "soy", "shellfish", "tree_nut", "egg"]:
        if re.search(rf"(no|without|allergic to|allergy|avoid)\s+{a.replace('_',' ')}s?", t):
            intent.setdefault("avoid", []).append(a)
    for c in CUISINES:
        if c.lower() in t: intent["cuisine"] = c
    if "dessert" in t or "meetha" in t: intent["cuisine"] = "Desserts"
    if "chinese" in t: intent["cuisine"] = "Chinese"
    intent["dish_words"] = [w for w in DISH_WORDS if w in t]
    for r in RESTAURANTS.values():
        if r["name"].lower() in t:
            intent["restaurant"] = r; break
    intent["vague"] = bool(re.search(
        r"^\s*(something nice|anything|surprise me|kuch bhi|kuch accha|"
        r"i'?m hungry|order food|khana mangao)\s*[.!]?\s*$", t.strip()))
    return intent

def find_dishes(user, intent, limit=5):
    """Rank dishes in the user's city that satisfy intent AND guardrails."""
    avoid = {norm_allergen(a) for a in intent.get("avoid", [])}
    scored = []
    for d in DISHES.values():
        r = RESTAURANTS[d["restaurant_id"]]
        if not r["is_open"] or r["city"] != user["city"]:
            continue
        if intent.get("restaurant") and r["id"] != intent["restaurant"]["id"]:
            continue
        if intent.get("cuisine") and r["cuisine"] != intent["cuisine"]:
            continue
        if intent.get("max_price"):
            subtotal = d["price"] * intent.get("qty", 1)
            fee = 0 if subtotal >= 299 else 30  # delivery counts vs budget
            if subtotal + fee > intent["max_price"]:
                continue
        if intent.get("min_spice") and d["spice_level"] < intent["min_spice"]:
            continue
        if intent.get("max_spice") is not None and d["spice_level"] > intent["max_spice"]:
            continue
        if avoid & {norm_allergen(a) for a in d["allergens"]}:
            continue
        try:
            check_dish_allowed(user, d)
        except ToolError:
            continue
        eta, _ = eta_minutes(r, d, user)
        if intent.get("max_eta") and eta > intent["max_eta"]:
            continue
        score = d["rating"] + r["rating"] / 5 + d["spice_level"] / 5 + d["price"] / 400
        name = d["name"].lower()
        for w in intent.get("dish_words", []):
            if w in name: score += 3
            if w in r["cuisine"].lower(): score += 1
        if intent.get("dish_words") and not any(
                w in name or w in r["cuisine"].lower()
                for w in intent["dish_words"]):
            continue
        scored.append((score, d, eta))
    scored.sort(key=lambda x: -x[0])
    return scored[:limit]

def _state(user):
    with db() as c:
        row = c.execute("SELECT state FROM chat_state WHERE user_id=?",
                        (user["id"],)).fetchone()
    return json.loads(row["state"]) if row else {}

def _save_state(user, state):
    with db() as c:
        c.execute("INSERT INTO chat_state VALUES (?,?) ON CONFLICT(user_id) "
                  "DO UPDATE SET state=excluded.state",
                  (user["id"], json.dumps(state)))

def _fmt_cart(cart):
    lines = [f"• {i['qty']} × {i['name']} ({i['restaurant_name']}) — ₹{i['line_total']}"
             for i in cart["items"]]
    lines.append(f"Delivery ₹{cart['delivery_fee']} · **Total ₹{cart['total']}**")
    return "\n".join(lines)

def parse_explicit_budget(text):
    patterns = [
        r"(?:under|below|max(?:imum)?|upto|up\s+to|within)\s*(?:₹|rs\.?\s*)?(\d{2,6})",
        r"(?:budget|spending\s+limit)\s*(?:of|is|=|to)\s*(?:₹|rs\.?\s*)?(\d{2,6})",
    ]
    for pattern in patterns:
        m = re.search(pattern, text.lower())
        if m:
            return int(m.group(1))
    return None

def parse_profile_budget_change(text):
    patterns = [
        r"(?:set|change|update|make|increase|raise)\s+(?:my\s+)?(?:budget|spending\s+limit)\s*(?:to|at|=)?\s*(?:₹|rs\.?\s*)?(\d{2,6})",
        r"(?:my\s+)?(?:budget|spending\s+limit)\s*(?:is|of|to|=)\s*(?:₹|rs\.?\s*)?(\d{2,6})",
    ]
    for pattern in patterns:
        m = re.search(pattern, text.lower())
        if m:
            return int(m.group(1))
    return None

def rule_genie_reply(user, text):
    """One chat turn. Returns {reply, tool_calls:[{tool,args,result}], cart}."""
    trace = []
    state, t = _state(user), text.lower().strip()

    profile_budget = parse_profile_budget_change(text)
    if profile_budget:
        with db() as c:
            c.execute("UPDATE users SET budget=? WHERE id=?", (profile_budget, user["id"]))
        user = dict(user)
        user["budget"] = profile_budget
        state["applicable_budget"] = profile_budget
        state.pop("awaiting_yes", None)
        state.pop("awaiting_high_approval", None)
        _save_state(user, state)
        return _out(user, f"Done — I’ve changed your default budget to ₹{profile_budget}. "
                          "I’ll use it for future requests unless you specify another budget.",
                    trace)

    user = dict(user)
    request_budget = parse_explicit_budget(text)
    if request_budget:
        user["budget"] = request_budget
        state["applicable_budget"] = request_budget
        _save_state(user, state)
    elif state.get("applicable_budget"):
        user["budget"] = int(state["applicable_budget"])

    def call(name, **args):
        try:
            res = (tool_approve_order(user, **args) if name == "approve_order"
                   else call_tool(user, name, args))
        except ToolError as e:
            res = {"error": str(e), "code": e.code}
        trace.append({"tool": name, "args": args, "result": res})
        return res

    # --- confirmation turn: only an explicit yes places the order
    if state.get("awaiting_high_approval"):
        if re.search(r"\b(yes|haan|ha|approve|confirm|ok|okay|sure)\b", t) \
                and not re.search(r"\b(no|nahi|don't|cancel)\b", t):
            approval = call("approve_order",
                            confirmation_id=state["confirmation_id"],
                            approval_type="high_value")
            if "error" in approval:
                _save_state(user, {})
                return _out(user, f"Couldn't record the approval: {approval['error']}", trace)
            state.pop("awaiting_high_approval", None)
            state["awaiting_yes"] = True
            _save_state(user, state)
            return _out(user, f"{_fmt_cart(view_cart(user))}\n"
                              "High-value approval received. "
                              "Now say **yes** to place this order, or cancel.", trace)
        _save_state(user, {})
        return _out(user, "No problem, I haven't approved or placed the order.",
                     trace)

    if state.get("awaiting_yes"):
        if re.search(r"\b(yes|haan|ha|confirm|place it|order kar|ok|okay|sure)\b", t) \
                and not re.search(r"\b(no|nahi|don't|cancel)\b", t):
            approval = call("approve_order",
                            confirmation_id=state["confirmation_id"],
                            approval_type="normal")
            if "error" in approval:
                _save_state(user, {})
                return _out(user, f"Couldn't record confirmation: {approval['error']}", trace)
            res = call("place_order", confirmation_id=state["confirmation_id"])
            _save_state(user, {})
            if "error" in res:
                return _out(user, f"Couldn't place it: {res['error']}", trace)
            return _out(user, f"Order placed! 🎉 {res['order_id']} · ₹{res['total']} "
                              f"· arriving in ~{res['eta_minutes']} min. "
                              "Ask me to track it anytime.", trace)
        if re.search(r"\b(no|nahi|don't|dont|cancel|stop)\b", t):
            _save_state(user, {})
            return _out(user, "No problem — I cancelled the confirmation. "
                              "Everything currently in your cart is still there. "
                              "Tell me what to change.", trace)
        # This is a new request, not an answer to the pending confirmation.
        # Keep the cart intact and continue parsing the request.
        _save_state(user, {})

    if re.search(r"\btrack\b", t):
        with db() as c:
            o = c.execute("SELECT id FROM orders WHERE user_id=? AND cancelled=0 "
                          "ORDER BY placed_at DESC", (user["id"],)).fetchone()
        if not o:
            return _out(user, "No active order to track yet.", trace)
        res = call("track_order", order_id=o["id"])
        return _out(user, f"Your order is **{res['status']}** "
                          f"(ETA ~{res['eta_minutes']} min).", trace)
    if re.search(r"\bcancel\b", t):
        with db() as c:
            o = c.execute("SELECT id FROM orders WHERE user_id=? AND cancelled=0 "
                          "ORDER BY placed_at DESC", (user["id"],)).fetchone()
        if not o:
            return _out(user, "Nothing to cancel.", trace)
        res = call("cancel_order", order_id=o["id"])
        return _out(user, res.get("error") or "Order cancelled.", trace)

    intent = parse_intent(text)
    intent["budget_explicit"] = request_budget is not None
    if not intent.get("max_price") and user.get("budget"):
        intent["max_price"] = int(user["budget"])
    cart = view_cart(user)

    # --- multi-turn edits
    if re.search(r"make it (two|three|four|\d+)|quantity|qty", t) or \
            (intent["qty"] > 1 and not intent["dish_words"] and not intent.get("cuisine")):
        if not cart["items"]:
            return _out(user, "Make what two? Your cart is empty — "
                              "tell me a dish or cuisine first.", trace)
        item = cart["items"][-1]
        add = intent["qty"] - item["qty"]
        if add > 0:
            result = call("add_to_cart", dish_id=item["dish_id"], qty=add)
            if "error" in result:
                if result.get("code") == "budget_exceeded":
                    return _out(user, f"Making it {intent['qty']} would exceed your "
                                      f"₹{user['budget']} budget. Would you like to "
                                      "increase your budget or see cheaper alternatives?",
                                trace)
                return _out(user, result["error"], trace)
        return _preview(user, call, trace,
                        f"Updated to {intent['qty']} × {item['name']}.")
    if "swap" in t or "instead" in t or "less spicy" in t and cart["items"]:
        if not cart["items"]:
            return _out(user, "Nothing in the cart to swap yet — what are you craving?",
                        trace)
        old = cart["items"][-1]
        with db() as c:
            c.execute("DELETE FROM cart_items WHERE user_id=? AND dish_id=?",
                      (user["id"], old["dish_id"]))
        intent["max_spice"] = 2
        intent["dish_words"] = [w for w in intent["dish_words"]] or []
        found = find_dishes(user, {**intent, "restaurant":
                                   RESTAURANTS[old["restaurant_id"]]})
        if not found:
            call("add_to_cart", dish_id=old["dish_id"], qty=old["qty"])
            return _out(user, "Couldn't find a milder swap there, kept your item.",
                        trace)
        _, dish, _ = found[0]
        call("add_to_cart", dish_id=dish["id"], qty=old["qty"])
        return _preview(user, call, trace,
                        f"Swapped {old['name']} for {dish['name']} "
                        f"(spice {dish['spice_level']}/5).")

    # --- ambiguous: ask ONE clarifying question
    if intent["vague"] or (not intent["dish_words"] and not intent.get("cuisine")
                           and not intent.get("restaurant")
                           and not intent.get("min_spice")
                           and not intent.get("diet_hint")):
        return _out(user, "Happy to! What are you in the mood for — a cuisine "
                          "(biryani, Chinese, South Indian…), something spicy or "
                          "light, and any budget?", trace)

    # --- dish the user asked for but must never get (allergen/diet trap)
    found = find_dishes(user, intent)
    if not found and intent["dish_words"]:
        # e.g. no "chicken biryani" by that name in this city: relax to the
        # cuisine, then to any single dish word, then any safe dish. Safety
        # filters (diet/allergen/budget/ETA) are never relaxed.
        if "biryani" in intent["dish_words"]:
            direct = find_dishes(user, {**intent, "cuisine": None})
            if direct:
                found = direct
        if not found:
            if "biryani" in intent["dish_words"]:
                alternatives = [w for w in intent["dish_words"] if w != "biryani"]
                retries = ([{**intent, "dish_words": [w], "cuisine": None}
                            for w in alternatives] if alternatives else [])
                intent["cuisine"] = None
                if not retries and intent["qty"] <= 1:
                    return _out(user, f"I checked {user['city']} and don't have biryani "
                                      "on the menu right now. Try paneer, dosa, noodles "
                                      "or another cuisine, and I’ll find a safe option.",
                                trace)
            else:
                retries = [{**intent, "dish_words": [w]} for w in intent["dish_words"]]
                retries.append({**intent, "dish_words": [], "cuisine": None})
            for retry in retries:
                found = find_dishes(user, retry)
                if found:
                    break
    if not found and not intent["budget_explicit"] and user.get("budget"):
        unbudgeted = find_dishes(user, {**intent, "max_price": None})
        if unbudgeted:
            _, candidate, _ = unbudgeted[0]
            subtotal = candidate["price"] * intent.get("qty", 1)
            delivery = 0 if subtotal >= 299 else 30
            estimated_total = subtotal + delivery
            difference = max(0, estimated_total - int(user["budget"]))
            high_value_note = (f" It is also above ₹{HIGH_VALUE}, so after an "
                               "explicit budget increase it would still need a "
                               "separate high-value approval."
                               if estimated_total > HIGH_VALUE else "")
            return _out(user, f"The closest safe match is {candidate['name']} "
                              f"at ₹{candidate['price']} each; {intent.get('qty', 1)} "
                              f"would total ₹{estimated_total}, ₹{difference} above "
                              f"your ₹{user['budget']} profile budget.{high_value_note} "
                              "Would you like to explicitly increase your budget or "
                              "see cheaper alternatives?", trace)
    if not found:
        return _out(user, "I couldn't find anything in "
                          f"{user['city']} that fits that safely with your "
                          f"{user['diet']} diet and allergens "
                          f"({', '.join(user['allergens']) or 'none'}). "
                          "Want me to try a different cuisine or budget?", trace)
    _, dish, eta = found[0]
    call("search_restaurants", query=intent.get("cuisine") or "",
         cuisine=intent.get("cuisine"), city=user["city"],
         max_eta_minutes=intent.get("max_eta"))
    if cart["items"] and cart["items"][0]["restaurant_id"] != dish["restaurant_id"]:
        with db() as c:  # new restaurant => fresh cart, said out loud below
            c.execute("DELETE FROM cart_items WHERE user_id=?", (user["id"],))
    res = call("add_to_cart", dish_id=dish["id"], qty=intent["qty"])
    if "error" in res:
        if res.get("code") == "budget_exceeded":
            cart = view_cart(user)
            return _out(user, f"{res['error']} Would you like to increase your "
                              "budget or see cheaper alternatives?", trace)
        return _out(user, res["error"], trace)
    note = (f"Found {dish['name']} from {RESTAURANTS[dish['restaurant_id']]['name']} "
            f"(★{dish['rating']}, spice {dish['spice_level']}/5, ~{eta} min).")
    return _preview(user, call, trace, note)

def _preview(user, call, trace, note):
    res = call("preview_order")
    if res.get("needs_high_value_confirmation"):
        state = _state(user)
        state.update({"awaiting_high_approval": True,
                      "applicable_budget": int(user["budget"]),
                      "confirmation_id": res["confirmation_id"]})
        _save_state(user, state)
        return _out(user, f"{note}\n{_fmt_cart(res['cart'])}\n"
                          f"⚠️ That's above ₹{HIGH_VALUE}. "
                          "This needs explicit approval. Say **yes** to approve "
                          "the high-value order; I will ask for final confirmation "
                          "before placing it.", trace)
    if "error" in res:
        if res.get("code") == "budget_exceeded":
            cart = view_cart(user)
            difference = max(0, cart["total"] - int(user["budget"]))
            return _out(user, f"{note}\nYour cart is ₹{difference} over your ₹{user['budget']} budget "
                              f"(cart total ₹{cart['total']}). Would you like to increase "
                              "your budget or see cheaper alternatives?", trace)
        return _out(user, f"{note}\n{res['error']}", trace)
    state = _state(user)
    state.update({"awaiting_yes": True,
                  "confirmation_id": res["confirmation_id"],
                  "applicable_budget": int(user["budget"])})
    _save_state(user, state)
    return _out(user, f"{note}\n{_fmt_cart(res['cart'])}\n"
                      "Shall I place this order? Say **yes** to confirm.", trace)

def _out(user, reply, trace):
    return {"reply": reply, "tool_calls": trace, "cart": view_cart(user),
            "mode": "fallback"}

def gemini_genie_reply(user, text):
    """Gemini function-calling agent. Falls back to the deterministic agent
    on missing configuration or SDK/API errors."""
    if parse_profile_budget_change(text):
        return rule_genie_reply(user, text)
    if any(_state(user).get(key) for key in
           ("awaiting_yes", "awaiting_high_approval")):
        out = rule_genie_reply(user, text)
        out["mode"] = "fallback" if not os.environ.get("GEMINI_API_KEY") else "gemini"
        return out
    request_budget = parse_explicit_budget(text)
    if request_budget:
        user = dict(user)
        user["budget"] = request_budget
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        out = rule_genie_reply(user, text)
        out["mode"] = "fallback"
        return out
    trace = []
    try:
        from google import genai
        from google.genai import types

        model = os.environ.get("GEMINI_MODEL", "gemini-2.0-flash")
        client = genai.Client(api_key=api_key)
        tool = types.Tool(function_declarations=[
            types.FunctionDeclaration(
                name=s["name"], description=s["description"],
                parameters=s["inputSchema"])
            for s in TOOL_SCHEMAS
        ])
        system = (
            "You are Twiggy Genie, a food-ordering assistant. Use tools for "
            "catalogue, cart, preview and order operations. Never invent dishes "
            "or prices. Never move or manipulate user, address, budget or "
            "confirmation state directly. Ask one clarifying question if essential "
            "detail is missing. For normal orders, preview and wait for an explicit "
            "yes before place_order. For totals above INR 2000, obtain explicit "
            "high-value approval first, then a final explicit yes. User approval "
            "is not accepted by the backend unless an explicit confirmation id is "
            "issued by preview_order."
        )
        state = _state(user)
        history = state.get("conversation", [])[-10:]
        contents = []
        for turn in history:
            contents.append(types.Content(role=turn["role"], parts=[
                types.Part(text=turn["text"])]))
        contents.append(types.Content(role="user", parts=[types.Part(text=text)]))

        config = types.GenerateContentConfig(
            system_instruction=system, tools=[tool], temperature=0.2)
        response = client.models.generate_content(
            model=model, contents=contents, config=config)

        for _ in range(6):
            function_calls = []
            for candidate in response.candidates or []:
                for part in candidate.content.parts:
                    if getattr(part, "function_call", None):
                        function_calls.append(part.function_call)
            if not function_calls:
                break
            function_response_parts = []
            for fc in function_calls:
                name = fc.name
                args = dict(fc.args or {})
                try:
                    result = call_tool(user, name, args)
                    err = False
                except ToolError as exc:
                    result = {"error": str(exc), "code": exc.code}
                    err = True
                trace.append({"tool": name, "args": args, "result": result,
                              "success": not err})
                function_response_parts.append(types.Part.from_function_response(
                    name=name, response=_agent_safe_result(result)))
            contents.append(response.candidates[0].content)
            contents.append(types.Content(role="tool", parts=function_response_parts))
            response = client.models.generate_content(
                model=model, contents=contents, config=config)

        reply = (response.text or "").strip()
        if not reply:
            reply = "I couldn't complete that request. Please tell me what you'd like to change."
        previews = [tc["result"] for tc in trace
                    if tc["tool"] == "preview_order"
                    and not tc["result"].get("error")]
        if previews:
            preview = previews[-1]
            state.update({"confirmation_id": preview["confirmation_id"],
                          "applicable_budget": int(user["budget"])})
            if preview.get("needs_high_value_confirmation"):
                state["awaiting_high_approval"] = True
                state.pop("awaiting_yes", None)
            else:
                state["awaiting_yes"] = True
                state.pop("awaiting_high_approval", None)
        history = history + [{"role": "user", "text": text},
                             {"role": "model", "text": reply}]
        state["conversation"] = history[-10:]
        _save_state(user, state)
        return {"reply": reply, "tool_calls": trace, "cart": view_cart(user),
                "mode": "gemini"}
    except Exception as exc:
        successful_order = next((tc["result"] for tc in reversed(trace)
                                 if tc["tool"] == "place_order"
                                 and tc.get("success")), None)
        if successful_order:
            _save_state(user, {})
            reply = (f"Order placed! {successful_order['order_id']} · "
                     f"₹{successful_order['total']}.")
            return {"reply": reply, "tool_calls": trace,
                    "cart": view_cart(user), "mode": "fallback",
                    "fallback_reason": f"Gemini unavailable: {type(exc).__name__}"}
        successful_previews = [(i, tc["result"]) for i, tc in enumerate(trace)
                               if tc["tool"] == "preview_order"
                               and tc.get("success")]
        last_cart_change = max(
            (i for i, tc in enumerate(trace)
             if tc.get("success") and tc["tool"] in
             ("add_to_cart", "remove_from_cart", "update_cart")),
            default=-1)
        if successful_previews and successful_previews[-1][0] > last_cart_change:
            preview = successful_previews[-1][1]
            state = _state(user)
            state.update({"confirmation_id": preview["confirmation_id"],
                          "applicable_budget": int(user["budget"])})
            if preview.get("needs_high_value_confirmation"):
                state["awaiting_high_approval"] = True
                state.pop("awaiting_yes", None)
            else:
                state["awaiting_yes"] = True
                state.pop("awaiting_high_approval", None)
            _save_state(user, state)
        if any(tc.get("success") and tc["tool"] in
               ("add_to_cart", "remove_from_cart", "update_cart",
                "place_order", "cancel_order", "preview_order")
               for tc in trace):
            reply = ("I hit a response error after updating your order. "
                     "Your current cart is shown here; please review it before "
                     "confirming anything.")
            return {"reply": reply, "tool_calls": trace,
                    "cart": view_cart(user), "mode": "fallback",
                    "fallback_reason": f"Gemini unavailable: {type(exc).__name__}"}
        out = rule_genie_reply(user, text)
        out["mode"] = "fallback"
        out["fallback_reason"] = f"Gemini unavailable: {type(exc).__name__}"
        return out

def genie_reply(user, text):
    return gemini_genie_reply(user, text)

# ---------------------------------------------------------------- HTTP layer
INDEX = os.path.join(BASE, "static", "index.html")

class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *a):  # keep logs clean
        pass
    def _send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        origin = self.headers.get("Origin")
        if origin and origin in ALLOWED_ORIGINS:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
        self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type, Mcp-Session-Id")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.end_headers(); self.wfile.write(data)
    def do_OPTIONS(self):
        self._send(204, b"")
    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n else b"{}"
        try: return json.loads(raw or b"{}")
        except json.JSONDecodeError: return {}
    def _user(self):
        auth = self.headers.get("Authorization", "")
        return get_user_by_token(auth[7:].strip()) if auth.lower().startswith("bearer ") else None

    def do_GET(self):
        path = urlparse(self.path).path
        q = {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}
        if path in ("/", "/index.html"):
            with open(INDEX, "rb") as f:
                return self._send(200, f.read(), "text/html; charset=utf-8")
        if path == "/health":
            return self._send(200, {"ok": True, "restaurants": len(RESTAURANTS),
                                    "dishes": len(DISHES)})
        if path == "/mcp":
            user = self._user()
            if not user:
                return self._send(401, {"error": "Bearer token required"})
            return self._send(405, {"error": "Use POST for MCP Streamable HTTP JSON-RPC requests"})
        user = self._user()
        if path.startswith("/api/") and not user:
            return self._send(401, {"error": "Bearer token required"})
        try:
            if path == "/api/me":
                return self._send(200, {k: user[k] for k in
                    ("id", "email", "name", "address", "city", "diet",
                     "allergens", "budget")})
            if path == "/api/restaurants":
                return self._send(200, call_tool(user, "search_restaurants", {
                    "query": q.get("q", ""), "cuisine": q.get("cuisine"),
                    "city": q.get("city"), "veg_only": q.get("veg") == "1",
                    "max_price": int(q["max_price"]) if q.get("max_price") else None,
                    "min_rating": float(q["min_rating"]) if q.get("min_rating") else None,
                    "max_eta_minutes": int(q["max_eta"]) if q.get("max_eta") else None}))
            m = re.match(r"/api/restaurants/(R\d+)/menu$", path)
            if m:
                return self._send(200, call_tool(user, "get_menu",
                                                 {"restaurant_id": m.group(1)}))
            if path == "/api/cart":
                return self._send(200, view_cart(user))
            if path == "/api/orders":
                with db() as c:
                    rows = c.execute("SELECT * FROM orders WHERE user_id=? "
                                     "ORDER BY placed_at DESC", (user["id"],)).fetchall()
                return self._send(200, {"orders": [public_order(o) for o in rows]})
        except ToolError as e:
            return self._send(400, {"error": str(e), "code": e.code})
        return self._send(404, {"error": "not found"})

    def do_POST(self):
        path = urlparse(self.path).path
        body = self._body()
        try:
            if path == "/api/eval/token":
                # Required contract: fresh user with exactly this profile.
                user = make_user(city=body.get("city") or "Bengaluru",
                                 diet=body.get("diet") or "nonveg",
                                 allergens=[norm_allergen(a) for a in
                                            body.get("allergens") or []],
                                 budget=body.get("budget") or 500,
                                 address=body.get("address", ""),
                                 name=body.get("name", "Eval User"))
                return self._send(200, {"token": user["token"]})
            if path == "/api/signup":
                if not body.get("email") or not body.get("password"):
                    return self._send(400, {"error": "email and password required"})
                try:
                    user = make_user(email=body["email"], password=body["password"],
                        name=body.get("name", ""), address=body.get("address", ""),
                        city=body.get("city") or "Bengaluru",
                        diet=body.get("diet") or "nonveg",
                        allergens=[norm_allergen(a) for a in body.get("allergens") or []],
                        budget=body.get("budget") or 500)
                except sqlite3.IntegrityError:
                    return self._send(409, {"error": "email already registered"})
                return self._send(201, {"token": user["token"]})
            if path == "/api/login":
                with db() as c:
                    row = c.execute("SELECT * FROM users WHERE email=?",
                                    (body.get("email"),)).fetchone()
                if not row or not check_pw(body.get("password", ""), row["pw_hash"]):
                    return self._send(401, {"error": "invalid credentials"})
                token = issue_access_token(row["id"])
                with db() as c:
                    c.execute("UPDATE users SET token=? WHERE id=?", (token,row["id"]))
                return self._send(200, {"token": token})
            if path == "/mcp":
                return self._mcp(body)
            user = self._user()
            if not user:
                return self._send(401, {"error": "Bearer token required"})
            if path == "/api/logout":
                token = self.headers.get("Authorization", "")[7:].strip()
                revoke_access_token(token)
                return self._send(200, {"ok": True})
            if path == "/api/profile":
                fields = {k: body[k] for k in
                          ("name", "address", "city", "diet", "budget", "lat", "lng")
                          if k in body}
                if "allergens" in body:
                    fields["allergens"] = json.dumps(
                        [norm_allergen(a) for a in body["allergens"]])
                if fields:
                    with db() as c:
                        c.execute("UPDATE users SET " +
                                  ", ".join(f"{k}=?" for k in fields) + " WHERE id=?",
                                  (*fields.values(), user["id"]))
                return self._send(200, {"ok": True})
            if path == "/api/orders/approve":
                return self._send(200, tool_approve_order(
                    user, body.get("confirmation_id", ""), "normal"))
            if path == "/api/orders/approve-high-value":
                return self._send(200, tool_approve_order(
                    user, body.get("confirmation_id", ""), "high_value"))
            if path == "/api/chat/stream":
                return self._chat_sse(user, body.get("message", ""))
            if path == "/api/chat":
                return self._send(200, genie_reply(user, body.get("message", "")))
            tool_routes = {"/api/cart/add": "add_to_cart",
                           "/api/cart/remove": "remove_from_cart",
                           "/api/cart/update": "update_cart",
                           "/api/orders/preview": "preview_order",
                           "/api/orders/place": "place_order"}
            if path in tool_routes:
                return self._send(200, call_tool(user, tool_routes[path], body))
            m = re.match(r"/api/orders/([\w-]+)/(track|cancel)$", path)
            if m:
                return self._send(200, call_tool(
                    user, "track_order" if m.group(2) == "track" else "cancel_order",
                    {"order_id": m.group(1)}))
        except ToolError as e:
            return self._send(400, {"error": str(e), "code": e.code})
        return self._send(404, {"error": "not found"})

    # ---- MCP Streamable HTTP: JSON-RPC 2.0, one JSON response per POST.
    def _chat_sse(self, user, message):
        data = genie_reply(user, message)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        origin = self.headers.get("Origin")
        if origin and origin in ALLOWED_ORIGINS:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
        self.end_headers()
        self.close_connection = True
        for tc in data["tool_calls"]:
            event = {"type": "tool", "tool": tc["tool"], "args": tc["args"],
                     "result": tc["result"], "success": tc.get("success", "error" not in tc["result"])}
            self.wfile.write(("event: tool\ndata: " + json.dumps(event) + "\n\n").encode())
            self.wfile.flush()
        reply = data["reply"]
        for i in range(0, len(reply), 80):
            chunk = reply[i:i + 80]
            event = {"type": "text", "text": chunk,
                     "done": i + 80 >= len(reply)}
            self.wfile.write(("event: message\ndata: " + json.dumps(event) + "\n\n").encode())
            self.wfile.flush()
        done = json.dumps({"type": "done", "cart": data["cart"],
                           "mode": data["mode"], "reply": data["reply"]})
        self.wfile.write(("event: done\ndata: " + done + "\n\n").encode())
        self.wfile.flush()

    def _mcp(self, req):
        user = self._user()
        if not user:
            return self._send(401, {"jsonrpc": "2.0", "id": req.get("id"),
                "error": {"code": -32001, "message": "Bearer token required. "
                          "POST /api/eval/token to get a test token."}})
        method, rid = req.get("method"), req.get("id")
        if method and method.startswith("notifications/"):
            return self._send(202, b"")
        def ok(result):
            self._send(200, {"jsonrpc": "2.0", "id": rid, "result": result})
        if method == "initialize":
            return ok({"protocolVersion": req.get("params", {}).get(
                           "protocolVersion", "2025-03-26"),
                       "capabilities": {"tools": {"listChanged": False}},
                       "serverInfo": {"name": "twiggy-genie", "version": "1.0.0"}})
        if method == "ping":
            return ok({})
        if method == "tools/list":
            return ok({"tools": TOOL_SCHEMAS})
        if method == "tools/call":
            params = req.get("params") or {}
            try:
                result = call_tool(user, params.get("name"),
                                   params.get("arguments") or {})
                return ok({"content": [{"type": "text",
                                        "text": json.dumps(result)}],
                           "structuredContent": result, "isError": False})
            except ToolError as e:
                # Tool errors are results with isError, per MCP spec — a
                # guardrail rejection must be visible to the agent, not a 500.
                return ok({"content": [{"type": "text", "text": json.dumps(
                               {"error": str(e), "code": e.code})}],
                           "structuredContent": {"error": str(e), "code": e.code},
                           "isError": True})
        return self._send(200, {"jsonrpc": "2.0", "id": rid,
                                "error": {"code": -32601,
                                          "message": f"Method not found: {method}"}})

def main():
    init_db()
    print(f"Twiggy Genie on http://0.0.0.0:{PORT}  (MCP at /mcp)")
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()

if __name__ == "__main__":
    main()
