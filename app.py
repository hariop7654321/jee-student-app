"""
JEE Student App — Streamlit + SQLite + Anthropic
Run:
  pip install -r requirements.txt
  Set ANTHROPIC_API_KEY for AI features.
  Set ADMIN_EMAIL and ADMIN_PASSWORD to enable protected admin access.
  Optional SMS OTP: set TWILIO_SID, TWILIO_TOKEN, TWILIO_FROM.
  streamlit run app.py

For local testing only, OTP is displayed in the app when Twilio is not configured.
Do not use development OTP mode for a public deployment.
"""
import os
import json
import time
import random
import sqlite3
import hashlib
import hmac
import secrets
import datetime as dt
from pathlib import Path

import pandas as pd
import streamlit as st

APP_DIR = Path(__file__).resolve().parent
DB_PATH = Path(os.getenv("JEE_DB_PATH", APP_DIR / "jee_app.db"))
MODEL = os.getenv("ANTHROPIC_MODEL", "claude-sonnet-4-6")
OTP_TTL = 300
MAX_OTP_TRIES = 3

SYLLABUS = {
    "Physics": [
        "Units & Measurements", "Kinematics", "Laws of Motion", "Work, Energy & Power",
        "Rotational Motion", "Gravitation", "Properties of Solids & Liquids",
        "Thermodynamics", "Kinetic Theory", "Oscillations & Waves", "Electrostatics",
        "Current Electricity", "Magnetic Effects & Magnetism",
        "Electromagnetic Induction & AC", "EM Waves", "Ray & Wave Optics",
        "Dual Nature of Matter", "Atoms & Nuclei", "Semiconductors & Electronics"
    ],
    "Chemistry": [
        "Some Basic Concepts", "Atomic Structure", "Chemical Bonding", "States of Matter",
        "Thermodynamics", "Chemical & Ionic Equilibrium", "Redox & Electrochemistry",
        "Chemical Kinetics", "Solutions", "Surface Chemistry", "Periodic Table",
        "s & p Block", "d & f Block", "Coordination Compounds",
        "Metallurgy & Environmental", "GOC", "Hydrocarbons", "Haloalkanes & Haloarenes",
        "Alcohols, Phenols & Ethers", "Aldehydes, Ketones & Acids", "Amines",
        "Biomolecules & Polymers", "Practical Chemistry"
    ],
    "Mathematics": [
        "Sets & Relations", "Complex Numbers", "Quadratic Equations",
        "Matrices & Determinants", "Permutations & Combinations", "Binomial Theorem",
        "Sequences & Series", "Limits & Continuity", "Differentiation",
        "Applications of Derivatives", "Integrals", "Differential Equations",
        "Straight Lines", "Circles", "Conic Sections", "3D Geometry", "Vectors",
        "Trigonometry", "Probability", "Statistics", "Mathematical Reasoning"
    ],
}

QUOTES = [
    "Small consistent efforts create extraordinary results.",
    "Focus on progress, not perfection.",
    "Every difficult question is a chance to improve.",
    "Your preparation becomes stronger one concept at a time.",
]

def get_conn():
    con = sqlite3.connect(DB_PATH, timeout=20, check_same_thread=False)
    con.row_factory = sqlite3.Row
    return con

def query(sql, params=(), one=False, commit=False):
    with get_conn() as con:
        cur = con.execute(sql, params)
        rows = cur.fetchall()
        if commit:
            con.commit()
        return (rows[0] if rows else None) if one else rows

def init_db():
    with get_conn() as con:
        con.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS students(
            phone TEXT PRIMARY KEY, name TEXT NOT NULL, class TEXT NOT NULL,
            school TEXT DEFAULT '', email TEXT NOT NULL, city TEXT DEFAULT '',
            created TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS otps(
            phone TEXT PRIMARY KEY, hash TEXT NOT NULL, salt TEXT NOT NULL,
            exp REAL NOT NULL, tries INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS resources(
            id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL,
            subject TEXT NOT NULL, topic TEXT NOT NULL, filename TEXT NOT NULL,
            text TEXT NOT NULL, created TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS results(
            id INTEGER PRIMARY KEY AUTOINCREMENT, phone TEXT NOT NULL,
            subject TEXT NOT NULL, topic TEXT NOT NULL, score REAL NOT NULL,
            total REAL NOT NULL, correct INTEGER NOT NULL, attempted INTEGER NOT NULL,
            question_count INTEGER NOT NULL, ts TEXT NOT NULL
        );
        """)

def normalize_phone(phone):
    return "".join(ch for ch in phone.strip() if ch.isdigit() or ch == "+")

def send_otp(phone):
    code = f"{secrets.randbelow(1_000_000):06d}"
    salt = secrets.token_hex(16)
    digest = hashlib.sha256((salt + code).encode()).hexdigest()
    query("INSERT OR REPLACE INTO otps(phone,hash,salt,exp,tries) VALUES(?,?,?,?,0)",
          (phone, digest, salt, time.time() + OTP_TTL), commit=True)
    sid, token, sender = (os.getenv(k) for k in ("TWILIO_SID", "TWILIO_TOKEN", "TWILIO_FROM"))
    if sid and token and sender:
        from twilio.rest import Client
        Client(sid, token).messages.create(
            to=phone, from_=sender,
            body=f"Your JEE Student App verification code is {code}. It expires in 5 minutes."
        )
        return None
    return code

def verify_otp(phone, code):
    record = query("SELECT * FROM otps WHERE phone=?", (phone,), one=True)
    if not record:
        return "No active code. Please request a new one."
    if time.time() > record["exp"]:
        query("DELETE FROM otps WHERE phone=?", (phone,), commit=True)
        return "Code expired. Please request a new one."
    if record["tries"] >= MAX_OTP_TRIES:
        return "Too many attempts. Please request a new code."
    query("UPDATE otps SET tries=tries+1 WHERE phone=?", (phone,), commit=True)
    digest = hashlib.sha256((record["salt"] + code.strip()).encode()).hexdigest()
    if hmac.compare_digest(digest, record["hash"]):
        query("DELETE FROM otps WHERE phone=?", (phone,), commit=True)
        return None
    return f"Incorrect code. {MAX_OTP_TRIES-record['tries']-1} attempt(s) left."

def call_ai(system, prompt, max_tokens=3500):
    if not os.getenv("ANTHROPIC_API_KEY"):
        raise RuntimeError("AI is not configured. Add ANTHROPIC_API_KEY to your environment.")
    import anthropic
    client = anthropic.Anthropic()
    messages = prompt if isinstance(prompt, list) else [{"role": "user", "content": prompt}]
    response = client.messages.create(
        model=MODEL, max_tokens=max_tokens, system=system, messages=messages
    )
    return "".join(block.text for block in response.content if getattr(block, "type", "") == "text")

def resource_context(subject, topic, limit=14000):
    rows = query("SELECT text FROM resources WHERE subject=? AND topic=? ORDER BY id DESC",
                 (subject, topic))
    return "\n\n".join(r["text"] for r in rows)[:limit]

def generate_test(subject, topic, mcq_count, numerical_count, duration):
    context = resource_context(subject, topic)
    prompt = f"""
Create a JEE Main/Advanced practice test for {subject} — {topic}.
Return ONLY valid JSON in this exact structure:
{{
 "questions": [
  {{"type":"mcq","q":"question","options":["A","B","C","D"],"answer":0,"solution":"step-by-step solution"}},
  {{"type":"num","q":"question","answer":12.5,"solution":"step-by-step solution"}}
 ]
}}
Requirements:
- Generate exactly {mcq_count} MCQs and {numerical_count} numerical questions.
- MCQ answer must be an integer from 0 to 3.
- Numerical answer must be a number.
- Make questions unambiguous and mathematically consistent.
- Give a clear solution for every question.
- Use the uploaded material as the primary source. Do not claim a question came from it unless it does.
UPLOADED MATERIAL:
{context or "(No topic-specific material has been uploaded.)"}
"""
    raw = call_ai("You are a careful JEE question setter. Output valid JSON only.", prompt, 6500)
    raw = raw.strip()
    if raw.startswith("```"):
        raw = raw.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
    data = json.loads(raw)
    questions = data.get("questions", [])
    expected = mcq_count + numerical_count
    if len(questions) != expected:
        raise ValueError(f"AI returned {len(questions)} questions; expected {expected}. Please regenerate.")
    for item in questions:
        if item.get("type") not in ("mcq", "num") or not item.get("q") or not item.get("solution"):
            raise ValueError("A question is missing required information.")
        if item["type"] == "mcq":
            if len(item.get("options", [])) != 4 or item.get("answer") not in range(4):
                raise ValueError("An MCQ has invalid options or answer key.")
        elif not isinstance(item.get("answer"), (int, float)):
            raise ValueError("A numerical answer is not a valid number.")
    random.shuffle(questions)
    return questions

def is_admin():
    return bool(st.session_state.get("admin"))

def page_login():
    st.title("🎯 JEE Student App")
    st.caption("Learn • Practise • Analyse • Improve")
    st.info(random.choice(QUOTES))
    if "pending_phone" not in st.session_state:
        with st.form("register_form"):
            st.subheader("Create your student account")
            name = st.text_input("Full name")
            student_class = st.selectbox("Class", ["11th", "12th", "Dropper"])
            school = st.text_input("School / Coaching (optional)")
            city = st.text_input("City (optional)")
            email = st.text_input("Email address")
            phone = st.text_input("Mobile number with country code", placeholder="+919876543210")
            submitted = st.form_submit_button("Continue with OTP", use_container_width=True)
        if submitted:
            phone = normalize_phone(phone)
            if not name.strip() or "@" not in email or not phone.startswith("+") or len(phone) < 11:
                st.error("Enter your name, a valid email, and phone number with country code.")
            else:
                query("""INSERT INTO students(phone,name,class,school,email,city,created)
                         VALUES(?,?,?,?,?,?,?)
                         ON CONFLICT(phone) DO UPDATE SET name=excluded.name,class=excluded.class,
                         school=excluded.school,email=excluded.email,city=excluded.city""",
                      (phone, name.strip(), student_class, school.strip(), email.strip().lower(),
                       city.strip(), str(dt.date.today())), commit=True)
                try:
                    dev_code = send_otp(phone)
                    st.session_state.pending_phone = phone
                    st.session_state.dev_code = dev_code
                    st.rerun()
                except Exception as exc:
                    st.error(f"Could not send OTP: {exc}")
    else:
        st.subheader("Verify your number")
        st.write(f"Code sent to **{st.session_state.pending_phone}**")
        if st.session_state.get("dev_code"):
            st.warning(f"Local development code: {st.session_state.dev_code}")
        with st.form("verify_form"):
            code = st.text_input("6-digit OTP", max_chars=6)
            verify = st.form_submit_button("Verify and sign in", use_container_width=True)
        if verify:
            error = verify_otp(st.session_state.pending_phone, code)
            if error:
                st.error(error)
            else:
                student = query("SELECT * FROM students WHERE phone=?",
                                (st.session_state.pending_phone,), one=True)
                st.session_state.update(
                    phone=student["phone"], name=student["name"],
                    email=student["email"], admin=False
                )
                st.session_state.pop("pending_phone", None)
                st.session_state.pop("dev_code", None)
                st.rerun()
        if st.button("Change number / go back"):
            st.session_state.pop("pending_phone", None)
            st.session_state.pop("dev_code", None)
            st.rerun()

def subject_topic_picker(prefix):
    subject = st.selectbox("Subject", list(SYLLABUS), key=f"{prefix}_subject")
    topic = st.selectbox("Topic", SYLLABUS[subject], key=f"{prefix}_topic")
    return subject, topic

def upload_resources(kind, subject, topic):
    if not is_admin():
        return
    with st.expander("🔐 Admin: upload study material"):
        uploaded = st.file_uploader("Upload PDF or TXT", type=["pdf", "txt"],
                                    key=f"upload_{kind}_{subject}_{topic}")
        if uploaded and st.button("Save material", key=f"save_{kind}_{subject}_{topic}"):
            try:
                if uploaded.name.lower().endswith(".pdf"):
                    from pypdf import PdfReader
                    pages = PdfReader(uploaded).pages
                    content = "\n".join(page.extract_text() or "" for page in pages)
                else:
                    content = uploaded.getvalue().decode("utf-8", errors="replace")
                if not content.strip():
                    st.error("No readable text was found in this file.")
                else:
                    query("""INSERT INTO resources(kind,subject,topic,filename,text,created)
                             VALUES(?,?,?,?,?,?)""",
                          (kind, subject, topic, uploaded.name, content,
                           dt.datetime.now().isoformat(timespec="seconds")), commit=True)
                    st.success("Material saved.")
                    st.rerun()
            except Exception as exc:
                st.error(f"Could not read this file: {exc}")
        records = query("SELECT id,filename,created FROM resources WHERE kind=? AND subject=? AND topic=? ORDER BY id DESC",
                        (kind, subject, topic))
        for item in records:
            left, right = st.columns([5, 1])
            left.write(f"📄 {item['filename']}")
            if right.button("Delete", key=f"delete_resource_{item['id']}"):
                query("DELETE FROM resources WHERE id=?", (item["id"],), commit=True)
                st.rerun()

def page_material(kind, heading):
    st.header(heading)
    subject, topic = subject_topic_picker(kind)
    upload_resources(kind, subject, topic)
    records = query("SELECT filename,text,created FROM resources WHERE kind=? AND subject=? AND topic=? ORDER BY id DESC",
                    (kind, subject, topic))
    if not records:
        st.info("No material has been uploaded for this topic yet.")
        return
    for record in records:
        with st.expander(f"📘 {record['filename']}"):
            st.caption(record["created"])
            st.text(record["text"][:15000])

def grade_test(test, phone):
    questions = test["questions"]
    correct = attempted = 0
    score = 0.0
    details = []
    for index, question in enumerate(questions):
        answer = st.session_state.get(f"answer_{test['id']}_{index}")
        is_attempted = answer not in (None, "")
        is_correct = False
        if is_attempted:
            attempted += 1
            if question["type"] == "mcq":
                is_correct = answer == question["answer"]
                score += 4 if is_correct else -1
                correct += int(is_correct)
            else:
                try:
                    expected = float(question["answer"])
                    actual = float(str(answer).strip())
                    is_correct = abs(actual-expected) <= 0.01 * max(1.0, abs(expected))
                except (ValueError, TypeError):
                    is_correct = False
                score += 4 if is_correct else 0
                correct += int(is_correct)
        details.append((question, answer, is_correct))
    total = 4 * len(questions)
    query("""INSERT INTO results(phone,subject,topic,score,total,correct,attempted,question_count,ts)
             VALUES(?,?,?,?,?,?,?,?,?)""",
          (phone, test["subject"], test["topic"], score, total, correct, attempted,
           len(questions), dt.datetime.now().isoformat(timespec="seconds")), commit=True)
    return score, total, correct, attempted, details

def page_test():
    st.header("📝 Mock Test")
    subject, topic = subject_topic_picker("test")
    upload_resources("test", subject, topic)
    with st.container(border=True):
        st.subheader("Build your practice test")
        c1, c2, c3 = st.columns(3)
        mcq = c1.number_input("MCQs", min_value=1, max_value=30, value=8)
        numerical = c2.number_input("Numericals", min_value=0, max_value=20, value=4)
        duration = c3.number_input("Minutes", min_value=5, max_value=180, value=30)
        if st.button("⚡ Generate test", type="primary", use_container_width=True):
            try:
                with st.spinner("Preparing and checking your questions..."):
                    questions = generate_test(subject, topic, int(mcq), int(numerical), int(duration))
                st.session_state.active_test = {
                    "id": secrets.token_hex(5), "subject": subject, "topic": topic,
                    "questions": questions, "end": time.time() + int(duration)*60,
                    "duration": int(duration), "submitted": False
                }
                st.rerun()
            except Exception as exc:
                st.error(f"Test could not be generated: {exc}")
    test = st.session_state.get("active_test")
    if not test:
        st.caption("Choose a subject and topic, then generate a test.")
        return
    if test["submitted"]:
        st.info("This test has already been submitted.")
        return
    remaining = max(0, int(test["end"] - time.time()))
    st.progress(remaining / (test["duration"] * 60))
    st.subheader(f"{test['subject']} · {test['topic']}")
    st.metric("Time remaining", f"{remaining//60:02d}:{remaining%60:02d}")
    if remaining == 0:
        st.warning("Time is up. Submit your answers to see the result.")
    with st.form(f"test_form_{test['id']}"):
        for i, question in enumerate(test["questions"]):
            st.markdown(f"**Q{i+1}. {question['q']}**")
            key = f"answer_{test['id']}_{i}"
            if question["type"] == "mcq":
                st.radio("Choose one answer", question["options"], index=None,
                         key=key, label_visibility="collapsed")
            else:
                st.text_input("Numerical answer", key=key)
            st.divider()
        submitted = st.form_submit_button("Submit test", type="primary", use_container_width=True)
    if submitted or remaining == 0:
        score, total, correct, attempted, details = grade_test(test, st.session_state.phone)
        test["submitted"] = True
        st.session_state.active_test = test
        st.session_state.last_result = {
            "score": score, "total": total, "correct": correct,
            "attempted": attempted, "details": details
        }
        st.rerun()
    # A refresh button avoids a blocking sleep loop and keeps the page responsive.
    if st.button("Refresh timer"):
        st.rerun()
    st.caption("The timer is checked when the page refreshes or the test is submitted.")

def page_result():
    result = st.session_state.get("last_result")
    if not result:
        st.info("Submit a mock test to see your answer review.")
        return
    st.header("📊 Test Result")
    c1, c2, c3 = st.columns(3)
    c1.metric("Score", f"{result['score']:g}/{result['total']:g}")
    c2.metric("Correct", result["correct"])
    c3.metric("Attempted", result["attempted"])
    st.write(f"Accuracy: **{(result['correct']/max(1,result['attempted']))*100:.1f}%**")
    st.subheader("Answer key & explanations")
    for i, (question, user_answer, correct) in enumerate(result["details"], 1):
        st.markdown(f"**Q{i}. {'Correct' if correct else 'Review this question'}**")
        st.write(question["q"])
        if question["type"] == "mcq":
            st.write("Correct answer:", question["options"][question["answer"]])
            if user_answer not in (None, ""):
                st.write("Your answer:", question["options"][user_answer])
        else:
            st.write("Correct answer:", question["answer"])
            st.write("Your answer:", user_answer if user_answer not in (None, "") else "Not attempted")
        st.write(question["solution"])
        st.divider()
    if st.button("Start another test", type="primary"):
        st.session_state.pop("active_test", None)
        st.session_state.pop("last_result", None)
        st.rerun()

def page_ask():
    st.header("🤖 Ask Om")
    st.caption("Ask JEE doubts and request step-by-step explanations.")
    if "chat" not in st.session_state:
        st.session_state.chat = []
    subject = st.selectbox("Context subject", ["Any"] + list(SYLLABUS))
    for message in st.session_state.chat:
        with st.chat_message(message["role"]):
            st.markdown(message["content"])
    prompt = st.chat_input("Type your JEE question...")
    if prompt:
        st.session_state.chat.append({"role": "user", "content": prompt})
        material = ""
        if subject != "Any":
            rows = query("SELECT text FROM resources WHERE subject=? ORDER BY id DESC LIMIT 3",
                         (subject,))
            material = "\n\n".join(r["text"][:2500] for r in rows)
        system = ("You are Om, a friendly JEE Main and Advanced tutor. Explain concepts step by step, "
                  "show calculations clearly, mention assumptions, and do not invent source references. "
                  "Use this uploaded material when relevant:\n" + material)
        try:
            answer = call_ai(system, st.session_state.chat[-12:], 1800)
        except Exception as exc:
            answer = f"AI tutor is unavailable: {exc}"
        st.session_state.chat.append({"role": "assistant", "content": answer})
        st.rerun()
    if st.session_state.chat and st.button("Clear chat"):
        st.session_state.chat = []
        st.rerun()

def page_performance():
    st.header("📈 Performance")
    records = query("SELECT * FROM results WHERE phone=? ORDER BY ts",
                    (st.session_state.phone,))
    if not records:
        st.info("Take your first mock test to start tracking your progress.")
        return
    df = pd.DataFrame([dict(row) for row in records])
    df["percentage"] = df["score"] / df["total"].replace(0, 1) * 100
    df["accuracy"] = df["correct"] / df["attempted"].clip(lower=1) * 100
    c1, c2, c3 = st.columns(3)
    c1.metric("Tests taken", len(df))
    c2.metric("Average score", f"{df['percentage'].mean():.1f}%")
    c3.metric("Average accuracy", f"{df['accuracy'].mean():.1f}%")
    st.subheader("Score trend")
    st.line_chart(df.set_index("ts")["percentage"])
    st.subheader("Subject-wise performance")
    st.bar_chart(df.groupby("subject")["percentage"].mean())
    weak = df.groupby(["subject", "topic"])["percentage"].mean().sort_values().head(5)
    st.subheader("Topics to revise")
    st.dataframe(weak.rename("Average score (%)"), use_container_width=True)
    if st.button("Generate AI study advice"):
        summary = df[["subject", "topic", "percentage", "accuracy"]].to_csv(index=False)
        try:
            with st.spinner("Reviewing your results..."):
                advice = call_ai("You are a supportive JEE study mentor. Give a realistic 7-day revision plan.",
                                 summary, 1000)
            st.markdown(advice)
        except Exception as exc:
            st.error(str(exc))

def page_profile():
    st.header("👤 My Profile")
    student = query("SELECT * FROM students WHERE phone=?", (st.session_state.phone,), one=True)
    if not student:
        st.error("Student profile not found.")
        return
    with st.form("profile_form"):
        name = st.text_input("Full name", student["name"])
        student_class = st.selectbox("Class", ["11th", "12th", "Dropper"],
                                     index=["11th", "12th", "Dropper"].index(student["class"]))
        school = st.text_input("School / Coaching", student["school"] or "")
        city = st.text_input("City", student["city"] or "")
        st.text_input("Phone", student["phone"], disabled=True)
        st.text_input("Email", student["email"], disabled=True)
        save = st.form_submit_button("Save changes")
    if save:
        if not name.strip():
            st.error("Name cannot be empty.")
        else:
            query("UPDATE students SET name=?,class=?,school=?,city=? WHERE phone=?",
                  (name.strip(), student_class, school.strip(), city.strip(), student["phone"]),
                  commit=True)
            st.session_state.name = name.strip()
            st.success("Profile updated.")

def page_admin():
    st.header("🛠 Admin Dashboard")
    st.subheader("Student accounts")
    students = query("SELECT name,class,school,email,city,created FROM students ORDER BY created DESC")
    st.dataframe(pd.DataFrame([dict(r) for r in students]), use_container_width=True)
    st.subheader("Test activity")
    results = query("SELECT subject,topic,score,total,correct,attempted,ts FROM results ORDER BY ts DESC LIMIT 200")
    st.dataframe(pd.DataFrame([dict(r) for r in results]), use_container_width=True)

def admin_login():
    st.sidebar.subheader("Admin access")
    with st.sidebar.form("admin_login"):
        email = st.text_input("Admin email")
        password = st.text_input("Admin password", type="password")
        submitted = st.form_submit_button("Admin sign in")
    if submitted:
        expected_email = os.getenv("ADMIN_EMAIL", "").strip().lower()
        expected_password = os.getenv("ADMIN_PASSWORD", "")
        if not expected_email or not expected_password:
            st.sidebar.error("Set ADMIN_EMAIL and ADMIN_PASSWORD in the deployment environment first.")
        elif hmac.compare_digest(email.strip().lower(), expected_email) and hmac.compare_digest(password, expected_password):
            st.session_state.admin = True
            st.session_state.email = expected_email
            st.rerun()
        else:
            st.sidebar.error("Incorrect admin credentials.")

def apply_style():
    st.markdown("""
    <style>
    .stApp {background: linear-gradient(145deg, #f4f7ff 0%, #eef2ff 55%, #fff7fb 100%);}
    [data-testid="stHeader"] {background: transparent;}
    .block-container {max-width: 1100px; padding-top: 2rem; padding-bottom: 3rem;}
    div[data-testid="stMetric"] {background: white; padding: 14px; border-radius: 14px;
      border: 1px solid #e6e9f2; box-shadow: 0 3px 12px #25315b0d;}
    .stButton>button, .stFormSubmitButton>button {border-radius: 10px; font-weight: 600;}
    </style>
    """, unsafe_allow_html=True)

def main():
    st.set_page_config(page_title="JEE Student App", page_icon="🎯",
                       layout="wide", initial_sidebar_state="expanded")
    init_db()
    apply_style()
    with st.sidebar:
        st.title("🎯 JEE Student")
        st.caption("Your preparation workspace")
        st.toggle("🌙 Dark mode", key="dark_mode", disabled=True,
                  help="Dark mode will be available in a future update.")
    if "phone" not in st.session_state and not is_admin():
        admin_login()
        page_login()
        return
    if is_admin() and "phone" not in st.session_state:
        with st.sidebar:
            st.success("Admin signed in")
            if st.button("Admin sign out"):
                st.session_state.clear()
                st.rerun()
        page_admin()
        return
    with st.sidebar:
        st.write(f"Welcome, **{st.session_state.get('name', 'Student')}**")
        st.caption(st.session_state.get("email", ""))
        if st.button("Log out", use_container_width=True):
            st.session_state.clear()
            st.rerun()
        if not os.getenv("ANTHROPIC_API_KEY"):
            st.warning("AI key not configured")
    tabs = st.tabs(["🏠 Dashboard", "📝 Mock Test", "📊 Results", "🧮 Formula Sheets",
                    "📚 Notes", "🤖 Ask Om", "📈 Performance", "👤 Profile"])
    with tabs[0]:
        st.title("Welcome to your JEE preparation hub")
        st.info(random.choice(QUOTES))
        a, b, c = st.columns(3)
        total_tests = query("SELECT COUNT(*) n FROM results WHERE phone=?",
                            (st.session_state.phone,), one=True)["n"]
        a.metric("Tests completed", total_tests)
        b.metric("Class", query("SELECT class FROM students WHERE phone=?",
                                (st.session_state.phone,), one=True)["class"])
        c.metric("Subjects", "3")
        st.markdown("### Your study workspace")
        st.write("Create topic-wise mock tests, revise uploaded notes and formulas, ask doubts, and track your progress.")
        st.button("Go to Mock Test tab", on_click=lambda: st.session_state.update(open_test_hint=True))
        if st.session_state.pop("open_test_hint", False):
            st.success("Select the Mock Test tab above to begin.")
    with tabs[1]:
        page_test()
    with tabs[2]:
        page_result()
    with tabs[3]:
        page_material("formulas", "🧮 Formula Sheets")
    with tabs[4]:
        page_material("notes", "📚 Notes")
    with tabs[5]:
        page_ask()
    with tabs[6]:
        page_performance()
    with tabs[7]:
        page_profile()

if __name__ == "__main__":
    main()
