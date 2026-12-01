"""Ground Station Operations Portal - internal IT ticketing (DARK APOGEE lab, Act I).

INTENTIONAL WEAKNESSES (educational, localhost-only lab):

1. PRIMARY - IDOR (broken object-level authorization).
   GET /tickets/<id>, GET /tickets/<id>/attachment and GET /tickets/<id>/attachment/<file>
   only check that the caller is authenticated, never that they OWN the ticket. Ticket 1000
   belongs to `ops-admin` and carries two plain files (see below). Any logged-in user can
   fetch both.

2. DECOY - weak JWT secret (JWT_SECRET below). Session cookie is HS256 signed with a
   guessable secret, so an `ops-admin` token can be forged. That unlocks /admin (stats +
   user list) but /admin does NOT expose the handover files; only the IDOR above does.
   Lesson: keep enumerating after a partial win.

Attachment delivery is deliberately NOT a zip: ticket 1000's primary attachment is
`notes.txt` (served as plain text), whose own body names a second file
(`groundnet-access.ovpn`) at a predictable second URL. This is "two files, one a note
pointing at the other" on purpose - no archive format in the loop, so every step can be
read with a plain `cat` and there is nothing to silently truncate or mis-serve as binary.
"""
import hashlib, hmac, base64, json, os, sqlite3, time
from flask import (Flask, Response, abort, g, redirect, render_template, request,
                   url_for, make_response, flash)

# INTENTIONAL WEAKNESS (decoy): weak, guessable HS256 secret. Cracks instantly with any wordlist.
JWT_SECRET = "changeme"

BASE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = "/tmp/portal.db"
NOTES_NAME = "notes.txt"
SECOND_FILES = {"groundnet-access.ovpn": "groundnet-access.ovpn"}  # 2nd-hop file(s), by name

app = Flask(__name__)
app.secret_key = os.urandom(16)  # only used for flash(); NOT the session mechanism

# ---------------------------------------------------------------- JWT (HS256, hand-rolled)
def _b64(b): return base64.urlsafe_b64encode(b).rstrip(b"=").decode()
def _unb64(s): return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))

def jwt_encode(payload):
    head = _b64(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode())
    body = _b64(json.dumps(payload, separators=(",", ":")).encode())
    sig = hmac.new(JWT_SECRET.encode(), f"{head}.{body}".encode(), hashlib.sha256).digest()
    return f"{head}.{body}.{_b64(sig)}"

def jwt_decode(tok):
    try:
        head, body, sig = tok.split(".")
        if json.loads(_unb64(head)).get("alg") != "HS256":
            return None
        good = hmac.new(JWT_SECRET.encode(), f"{head}.{body}".encode(), hashlib.sha256).digest()
        if not hmac.compare_digest(good, _unb64(sig)):
            return None
        return json.loads(_unb64(body))
    except Exception:
        return None

# ---------------------------------------------------------------- database
def db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
    return g.db

@app.teardown_appcontext
def _close(_):
    d = g.pop("db", None)
    if d: d.close()

DEMO_USERS = ["jlee", "mpatel", "tnguyen", "kosei", "rhughes", "dfischer", "asantos"]
SUBJECTS = [
    ("Password reset request", "User locked out after quarterly rotation."),
    ("Printer offline - ops floor", "Second-floor printer shows offline since morning."),
    ("Monitor flickering at console 4", "Replacement panel requested."),
    ("Badge access not working", "Badge reader rejects card at server room door."),
    ("Request: second display", "Need an extra display for the scheduling workstation."),
    ("Shared drive permissions", "Cannot write to /ops/shift-logs."),
    ("Laptop battery swelling", "Please arrange a replacement battery."),
    ("Email distribution list update", "Add new shift lead to ops-shift@ list."),
    ("VPN client install help", "Corporate client fails to launch on Windows 11."),
    ("Software license renewal", "Spreadsheet add-in license expires next month."),
]

def init_db():
    if os.path.exists(DB_PATH):
        os.remove(DB_PATH)
    c = sqlite3.connect(DB_PATH)
    c.executescript("""
      CREATE TABLE users(username TEXT PRIMARY KEY, password TEXT, role TEXT);
      CREATE TABLE tickets(id INTEGER PRIMARY KEY, owner TEXT, subject TEXT, body TEXT,
                           status TEXT, created INTEGER, attachment TEXT);
    """)
    # Plaintext passwords are fine here - NOT the taught vulnerability.
    c.execute("INSERT INTO users VALUES('ops-admin', ?, 'admin')", (os.urandom(8).hex(),))
    for u in DEMO_USERS:
        c.execute("INSERT INTO users VALUES(?, ?, 'user')", (u, os.urandom(6).hex()))
    now = int(time.time())
    # Ticket 1000: owned by ops-admin, carries the VPN handover (the IDOR target).
    c.execute("INSERT INTO tickets VALUES(1000,'ops-admin',?,?,?,?,?)", (
        "VPN access package for ground ops contractors",
        "Handover notes for the contractor onboarding. The notes attachment names the "
        "VPN profile file; fetch that one next.",
        "Closed", now - 86400 * 20, NOTES_NAME))
    for i, tid in enumerate(range(1001, 1051)):
        subj, body = SUBJECTS[i % len(SUBJECTS)]
        c.execute("INSERT INTO tickets VALUES(?,?,?,?,?,?,NULL)", (
            tid, DEMO_USERS[i % len(DEMO_USERS)], subj, body,
            ["Open", "Open", "In progress", "Closed"][i % 4], now - 3600 * (50 - i) * 3))
    c.commit(); c.close()

def _seed_file(name: str) -> str:
    with open(os.path.join(BASE, "seed", name), "r") as f:
        return f.read()

# ---------------------------------------------------------------- auth helpers
def current_user():
    tok = request.cookies.get("session")
    return jwt_decode(tok) if tok else None   # {"user":..., "role":...}

def login_required(f):
    from functools import wraps
    @wraps(f)
    def w(*a, **k):
        u = current_user()
        if not u:
            return redirect(url_for("login"))
        g.user = u
        return f(*a, **k)
    return w

def issue(resp, username, role):
    resp.set_cookie("session", jwt_encode({"user": username, "role": role, "iat": int(time.time())}),
                    httponly=False)
    return resp

# ---------------------------------------------------------------- routes
@app.route("/")
@login_required
def index():
    d = db()
    open_week = d.execute("SELECT COUNT(*) FROM tickets WHERE status!='Closed' AND created>?",
                          (int(time.time()) - 7 * 86400,)).fetchone()[0]
    mine = d.execute("SELECT * FROM tickets WHERE owner=? ORDER BY id DESC", (g.user["user"],)).fetchall()
    return render_template("index.html", user=g.user, open_week=open_week, avg="3.2 h", tickets=mine)

@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        u, p = request.form.get("username", "").strip(), request.form.get("password", "")
        if not u or not p or len(u) > 32:
            flash("Username and password required.")
        else:
            try:
                db().execute("INSERT INTO users VALUES(?,?, 'user')", (u, p)); db().commit()
                return redirect(url_for("login"))
            except sqlite3.IntegrityError:
                flash("Username already taken.")
    return render_template("register.html", user=None)

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        u, p = request.form.get("username", ""), request.form.get("password", "")
        row = db().execute("SELECT * FROM users WHERE username=? AND password=?", (u, p)).fetchone()
        if row:
            return issue(make_response(redirect(url_for("index"))), row["username"], row["role"])
        flash("Invalid credentials.")
    return render_template("login.html", user=None)

@app.route("/logout")
def logout():
    r = make_response(redirect(url_for("login"))); r.delete_cookie("session"); return r

@app.route("/tickets/new", methods=["GET", "POST"])
@login_required
def new_ticket():
    if request.method == "POST":
        d = db()
        nid = d.execute("SELECT MAX(id)+1 FROM tickets").fetchone()[0]
        d.execute("INSERT INTO tickets VALUES(?,?,?,?, 'Open', ?, NULL)",
                  (nid, g.user["user"], request.form.get("subject", "")[:120],
                   request.form.get("body", "")[:2000], int(time.time())))
        d.commit()
        return redirect(url_for("ticket", tid=nid))
    return render_template("new.html", user=g.user)

@app.route("/tickets/<int:tid>")
@login_required
def ticket(tid):
    # INTENTIONAL WEAKNESS (IDOR): authenticated is enough; ownership is never checked.
    t = db().execute("SELECT * FROM tickets WHERE id=?", (tid,)).fetchone()
    if not t:
        abort(404)
    return render_template("ticket.html", user=g.user, t=t)

@app.route("/tickets/<int:tid>/attachment")
@login_required
def attachment(tid):
    # INTENTIONAL WEAKNESS (IDOR): same missing ownership check on the file download.
    # Plain text, not a zip: the student can `cat`/`curl | less` this directly, and its
    # body (seed/notes.txt) names the second file to fetch next.
    t = db().execute("SELECT * FROM tickets WHERE id=?", (tid,)).fetchone()
    if not t or not t["attachment"]:
        abort(404)
    return Response(_seed_file(t["attachment"]), mimetype="text/plain")


@app.route("/tickets/<int:tid>/attachment/<fname>")
@login_required
def attachment_file(tid, fname):
    # Second hop of the handover: same IDOR, same session - the only way to this path is
    # reading notes.txt above and curling what it told you. Still plain text (an .ovpn
    # profile is just PEM-encoded text), so nothing here is ever binary.
    t = db().execute("SELECT * FROM tickets WHERE id=?", (tid,)).fetchone()
    if not t or not t["attachment"] or fname not in SECOND_FILES:
        abort(404)
    return Response(_seed_file(SECOND_FILES[fname]), mimetype="text/plain")

@app.route("/admin")
@login_required
def admin():
    # Decoy: reachable by forging a JWT with role=admin (weak secret). Shows stats + users only;
    # it deliberately does not serve or link the groundnet-access package.
    if g.user.get("role") != "admin":
        abort(403)
    d = db()
    users = d.execute("SELECT username, role FROM users ORDER BY username").fetchall()
    stats = d.execute("SELECT status, COUNT(*) c FROM tickets GROUP BY status").fetchall()
    total = d.execute("SELECT COUNT(*) FROM tickets").fetchone()[0]
    return render_template("admin.html", user=g.user, users=users, stats=stats, total=total)

if __name__ == "__main__":
    init_db()
    # threaded=True: Flask's dev server is single-threaded by default, which can make a
    # second browser tab / curl request appear to hang behind a kept-alive connection.
    app.run(host="0.0.0.0", port=8090, threaded=True)
