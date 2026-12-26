import os
import io
import sqlite3
import hashlib
import hmac
from datetime import date, datetime, timedelta
from contextlib import contextmanager

import pandas as pd
import streamlit as st

APP_TITLE = "West Side High | Student Register & Attendance"
DB_PATH = os.environ.get("WSH_DB_PATH", "west_side_register.db")
GRADES = [f"Grade {n}" for n in range(7, 12)]
TERMS = ["Term 1", "Term 2", "Term 3"]
STATUSES = ["Present", "Absent", "Late", "Excused"]
SCHOOL = "WEST SIDE HIGH"
MOTTO = "STRENGTH IN KNOWLEDGE, POWER IN UNITY"

st.set_page_config(page_title=APP_TITLE, page_icon="🎓", layout="wide")

st.markdown("""
<style>
html, body, [class*="st-"], [data-testid="stMarkdownContainer"] {font-size:17px;}
h1 {font-size:2.1rem !important;}
h2 {font-size:1.65rem !important;}
h3 {font-size:1.3rem !important;}
[data-testid="stWidgetLabel"] p, label {font-size:16px !important;}
.wsh-header {background:#173b60;color:white;padding:22px 24px;border-radius:12px;margin-bottom:18px;}
.wsh-header h1 {color:white;margin:0;}
.wsh-header p {color:#e5edf5;margin:5px 0 0 0;}
</style>
""", unsafe_allow_html=True)


@contextmanager
def db():
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db():
    with db() as con:
        con.executescript("""
        CREATE TABLE IF NOT EXISTS students (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            admission_no TEXT NOT NULL UNIQUE,
            surname TEXT NOT NULL,
            first_name TEXT NOT NULL,
            age INTEGER,
            current_grade TEXT NOT NULL,
            registration_date TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'Active',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS terms (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            academic_year TEXT NOT NULL,
            term_name TEXT NOT NULL,
            start_date TEXT NOT NULL,
            end_date TEXT NOT NULL,
            UNIQUE(academic_year, term_name)
        );
        CREATE TABLE IF NOT EXISTS attendance (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            student_id INTEGER NOT NULL,
            attendance_date TEXT NOT NULL,
            session TEXT NOT NULL CHECK(session IN ('Morning','Afternoon')),
            status TEXT NOT NULL,
            marked_by TEXT,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(student_id, attendance_date, session),
            FOREIGN KEY(student_id) REFERENCES students(id)
        );
        CREATE TABLE IF NOT EXISTS balances (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            student_id INTEGER NOT NULL,
            academic_year TEXT NOT NULL,
            term_name TEXT NOT NULL,
            brought_forward REAL NOT NULL DEFAULT 0,
            UNIQUE(student_id, academic_year, term_name),
            FOREIGN KEY(student_id) REFERENCES students(id)
        );
        CREATE TABLE IF NOT EXISTS users (
            username TEXT PRIMARY KEY,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL CHECK(role IN ('Admin','Teacher')),
            display_name TEXT NOT NULL,
            active INTEGER NOT NULL DEFAULT 1
        );
        """)


def hash_password(password):
    return hashlib.sha256(password.encode("utf-8")).hexdigest()


def setup_users():
    # Configure credentials in Streamlit secrets before deployment.
    # Example:
    # [users.admin]
    # password = "a-long-unique-password"
    # role = "Admin"
    # display_name = "School Administrator"
    # [users.teacher1]
    # password = "another-long-unique-password"
    # role = "Teacher"
    # display_name = "Teacher Name"
    try:
        configured = st.secrets.get("users", {})
    except Exception:
        configured = {}
    if configured:
        with db() as con:
            for username, details in configured.items():
                password = str(details.get("password", ""))
                role = str(details.get("role", "Teacher")).title()
                display = str(details.get("display_name", username))
                if password and role in ("Admin", "Teacher"):
                    con.execute("""
                    INSERT INTO users(username,password_hash,role,display_name,active)
                    VALUES(?,?,?,?,1)
                    ON CONFLICT(username) DO UPDATE SET
                      password_hash=excluded.password_hash,
                      role=excluded.role, display_name=excluded.display_name, active=1
                    """, (username, hash_password(password), role, display))


def login():
    if "auth_user" in st.session_state:
        return True
    st.markdown(f'<div class="wsh-header"><h1>{SCHOOL}</h1><p>{MOTTO}</p><h3>Student Register & Attendance System</h3></div>', unsafe_allow_html=True)
    st.subheader("Sign in")
    with st.form("login_form"):
        username = st.text_input("Username")
        password = st.text_input("Password", type="password")
        submitted = st.form_submit_button("Sign in", type="primary")
    if submitted:
        with db() as con:
            user = con.execute("SELECT * FROM users WHERE username=? AND active=1", (username.strip(),)).fetchone()
        if user and hmac.compare_digest(user["password_hash"], hash_password(password)):
            st.session_state.auth_user = {
                "username": user["username"],
                "role": user["role"],
                "display_name": user["display_name"]
            }
            st.rerun()
        st.error("The username or password is incorrect, or the account is inactive.")
    try:
        has_users = bool(st.secrets.get("users", {}))
    except Exception:
        has_users = False
    if not has_users:
        st.warning("Login accounts are not configured yet. Add administrator and teacher accounts in Streamlit app Settings → Secrets before using the system.")
    return False


def get_students(grade=None, active_only=False):
    query = "SELECT * FROM students WHERE 1=1"
    args = []
    if grade and grade != "All grades":
        query += " AND current_grade=?"
        args.append(grade)
    if active_only:
        query += " AND status='Active'"
    query += " ORDER BY current_grade, surname, first_name"
    with db() as con:
        return pd.read_sql_query(query, con, params=args)


def add_student(adm, surname, first, age, grade, reg_date):
    with db() as con:
        con.execute("""INSERT INTO students
        (admission_no,surname,first_name,age,current_grade,registration_date,status)
        VALUES(?,?,?,?,?,?, 'Active')""",
        (adm.strip(), surname.strip(), first.strip(), age, grade, reg_date.isoformat()))


def current_term():
    with db() as con:
        row = con.execute("SELECT * FROM terms ORDER BY start_date DESC LIMIT 1").fetchone()
    return dict(row) if row else None


def ensure_balance(student_id, year, term):
    with db() as con:
        con.execute("""INSERT OR IGNORE INTO balances
        (student_id,academic_year,term_name,brought_forward)
        VALUES(?,?,?,0)""", (student_id, year, term))


def attendance_totals(student_id, start_date, end_date):
    with db() as con:
        rows = con.execute("""
        SELECT session,status FROM attendance
        WHERE student_id=? AND attendance_date BETWEEN ? AND ?
        """, (student_id, start_date, end_date)).fetchall()
    present_units = sum(0.5 for r in rows if r["status"] in ("Present", "Late"))
    absent_sessions = sum(1 for r in rows if r["status"] == "Absent")
    excused_sessions = sum(1 for r in rows if r["status"] == "Excused")
    present_sessions = sum(1 for r in rows if r["status"] in ("Present", "Late"))
    return present_units, present_sessions, absent_sessions, excused_sessions


def save_attendance(mark_date, grade, session, marks, marker):
    with db() as con:
        for student_id, status in marks.items():
            con.execute("""
            INSERT INTO attendance(student_id,attendance_date,session,status,marked_by)
            VALUES(?,?,?,?,?)
            ON CONFLICT(student_id,attendance_date,session) DO UPDATE SET
              status=excluded.status, marked_by=excluded.marked_by,
              updated_at=CURRENT_TIMESTAMP
            """, (int(student_id), mark_date.isoformat(), session, status, marker))


def import_register(uploaded, grade):
    raw = pd.read_excel(uploaded, sheet_name=0, header=None, dtype=object)
    imported = 0
    skipped = []
    for _, row in raw.iloc[3:].iterrows():
        adm = row.iloc[0] if len(row) > 0 else None
        surname = row.iloc[1] if len(row) > 1 else None
        first = row.iloc[2] if len(row) > 2 else None
        age = row.iloc[3] if len(row) > 3 else None
        if pd.isna(adm) or pd.isna(surname) or pd.isna(first):
            continue
        adm_text = str(adm).strip()
        if adm_text.endswith(".0"):
            adm_text = adm_text[:-2]
        age_value = None
        try:
            age_value = int(float(age)) if pd.notna(age) else None
        except (ValueError, TypeError):
            pass
        try:
            with db() as con:
                con.execute("""INSERT INTO students
                (admission_no,surname,first_name,age,current_grade,registration_date,status)
                VALUES(?,?,?,?,?,?, 'Active')
                ON CONFLICT(admission_no) DO UPDATE SET
                surname=excluded.surname, first_name=excluded.first_name,
                age=excluded.age, current_grade=excluded.current_grade""",
                (adm_text, str(surname).strip(), str(first).strip(), age_value,
                 grade, date.today().isoformat()))
            imported += 1
        except Exception:
            skipped.append(adm_text)
    return imported, skipped


def export_register(grade, term):
    students = get_students(grade, active_only=False)
    records = []
    if term:
        for _, s in students.iterrows():
            units, present_sessions, absent_sessions, excused_sessions = attendance_totals(
                s["id"], term["start_date"], term["end_date"])
            with db() as con:
                b = con.execute("""SELECT brought_forward FROM balances
                WHERE student_id=? AND academic_year=? AND term_name=?""",
                (int(s["id"]), term["academic_year"], term["term_name"])).fetchone()
            brought = float(b["brought_forward"]) if b else 0.0
            records.append({
                "Admission No.": s["admission_no"],
                "Surname": s["surname"],
                "First Name": s["first_name"],
                "Age": s["age"],
                "Grade": s["current_grade"],
                "Present this term (days)": units,
                "Brought forward": brought,
                "Total attendance balance": brought + units,
                "Present sessions": present_sessions,
                "Absent sessions": absent_sessions,
                "Excused sessions": excused_sessions
            })
    return pd.DataFrame(records)


init_db()
setup_users()

st.markdown(f'<div class="wsh-header"><h1>{SCHOOL}</h1><p>{MOTTO}</p><h3>Student Registration & Attendance Management</h3></div>', unsafe_allow_html=True)

if not login():
    st.stop()

user = st.session_state.auth_user
with st.sidebar:
    st.write(f"Signed in as **{user['display_name']}**")
    st.caption(f"Role: {user['role']}")
    if st.button("Sign out"):
        del st.session_state["auth_user"]
        st.rerun()
    st.divider()
    page = st.radio("Navigation", [
        "Dashboard", "Student Registration", "Attendance Marking",
        "Attendance Balances", "Registers & Reports", "Term Setup"
    ])

if user["role"] == "Teacher":
    allowed = ["Dashboard", "Attendance Marking", "Attendance Balances", "Registers & Reports"]
    if page not in allowed:
        st.warning("This section is available to administrators only.")
        st.stop()

if page == "Dashboard":
    st.title("School Dashboard")
    students = get_students(active_only=True)
    c1, c2, c3 = st.columns(3)
    c1.metric("Active students", len(students))
    c2.metric("Grades", students["current_grade"].nunique() if not students.empty else 0)
    term = current_term()
    c3.metric("Current term", term["term_name"] if term else "Not set")
    if not students.empty:
        st.subheader("Students by grade")
        counts = students.groupby("current_grade").size().reindex(GRADES, fill_value=0).rename("Students")
        st.bar_chart(counts)
    if term:
        st.info(f"Current register: {term['academic_year']} · {term['term_name']} · {term['start_date']} to {term['end_date']}")
    else:
        st.warning("No academic term has been configured. An administrator must set up the term before attendance can be recorded.")

elif page == "Student Registration":
    st.title("Student Registration")
    tab1, tab2, tab3 = st.tabs(["Register student", "Manage students", "Import Excel register"])
    with tab1:
        with st.form("student_form", clear_on_submit=True):
            a, b = st.columns(2)
            adm = a.text_input("Admission number *")
            surname = b.text_input("Surname *")
            first = a.text_input("First name *")
            age = b.number_input("Age at end of term", min_value=3, max_value=30, value=12)
            grade = a.selectbox("Grade", GRADES)
            reg_date = b.date_input("Registration date", value=date.today())
            save = st.form_submit_button("Register student", type="primary")
        if save:
            if not adm.strip() or not surname.strip() or not first.strip():
                st.error("Admission number, surname and first name are required.")
            else:
                try:
                    add_student(adm, surname, first, int(age), grade, reg_date)
                    st.success(f"{first} {surname} has been registered.")
                except sqlite3.IntegrityError:
                    st.error("That admission number already exists. Use the Manage students tab to update the student.")
    with tab2:
        all_students = get_students()
        if all_students.empty:
            st.info("No students have been registered yet.")
        else:
            chosen_grade = st.selectbox("Filter by grade", ["All grades"] + GRADES)
            view = all_students if chosen_grade == "All grades" else all_students[all_students.current_grade == chosen_grade]
            st.dataframe(view[["admission_no","surname","first_name","age","current_grade","registration_date","status"]],
                         use_container_width=True, hide_index=True)
            st.download_button("Download student list (CSV)", view.to_csv(index=False).encode("utf-8"),
                               "west_side_student_list.csv", "text/csv")
            st.subheader("Update a student")
            student_id = st.selectbox("Select student", view.id.tolist(),
                format_func=lambda x: f"{view.loc[view.id==x,'admission_no'].iloc[0]} – {view.loc[view.id==x,'first_name'].iloc[0]} {view.loc[view.id==x,'surname'].iloc[0]}")
            selected = view[view.id == student_id].iloc[0]
            with st.form("edit_student"):
                e1,e2 = st.columns(2)
                new_surname = e1.text_input("Surname", selected.surname)
                new_first = e2.text_input("First name", selected.first_name)
                new_age = e1.number_input("Age", min_value=3, max_value=30, value=int(selected.age or 12))
                new_grade = e2.selectbox("Grade", GRADES, index=GRADES.index(selected.current_grade))
                new_status = st.selectbox("Status", ["Active","Transferred","Withdrawn"], index=["Active","Transferred","Withdrawn"].index(selected.status))
                update = st.form_submit_button("Save student changes")
            if update:
                with db() as con:
                    con.execute("UPDATE students SET surname=?,first_name=?,age=?,current_grade=?,status=? WHERE id=?",
                                (new_surname.strip(),new_first.strip(),int(new_age),new_grade,new_status,int(student_id)))
                st.success("Student record updated.")
                st.rerun()
    with tab3:
        st.write("Import the student list from the school's Excel register. This imports admission number, surname, first name and age; it does not import historic attendance.")
        upload = st.file_uploader("Upload Register format.xlsx", type=["xlsx"])
        import_grade = st.selectbox("Grade for imported students", GRADES, key="import_grade")
        if upload and st.button("Import student records", type="primary"):
            try:
                count, skipped = import_register(upload, import_grade)
                st.success(f"Imported or updated {count} student records.")
                if skipped:
                    st.warning("Some admission numbers could not be imported: " + ", ".join(skipped))
            except Exception as e:
                st.error(f"Could not import workbook: {e}")

elif page == "Attendance Marking":
    st.title("Weekly Attendance Marking")
    term = current_term()
    if not term:
        st.warning("The administrator must configure an academic term first.")
        st.stop()

    term_start = date.fromisoformat(term["start_date"])
    term_end = date.fromisoformat(term["end_date"])
    a, b = st.columns(2)
    grade = a.selectbox("Grade", GRADES, key="att_grade")
    chosen_day = b.date_input(
        "Choose any date in the week",
        value=min(max(date.today(), term_start), term_end),
        min_value=term_start,
        max_value=term_end,
        key="attendance_week_day",
        help="The system will display the Monday–Friday week containing this date."
    )
    week_start = chosen_day - timedelta(days=chosen_day.weekday())
    week_end = week_start + timedelta(days=4)
    st.caption(
        f"{grade} · Week: {week_start.strftime('%d %b %Y')} to "
        f"{week_end.strftime('%d %b %Y')} · {term['academic_year']} · {term['term_name']}"
    )
    students = get_students(grade, active_only=True)
    if students.empty:
        st.info("There are no active students in this grade.")
    else:
        weekday_names = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"]
        slot_columns = []
        for offset, day_name in enumerate(weekday_names):
            day_date = week_start + timedelta(days=offset)
            if term_start <= day_date <= term_end:
                slot_columns.extend([
                    (f"{day_name} AM", day_date, "Morning"),
                    (f"{day_name} PM", day_date, "Afternoon"),
                ])

        with db() as con:
            existing = con.execute(
                """SELECT student_id, attendance_date, session, status FROM attendance
                   WHERE attendance_date BETWEEN ? AND ?""",
                (max(week_start, term_start).isoformat(), min(week_end, term_end).isoformat())
            ).fetchall()
        old = {(int(r["student_id"]), r["attendance_date"], r["session"]): r["status"] for r in existing}

        table_rows = []
        for _, student in students.iterrows():
            record = {
                "Admission No.": student["admission_no"],
                "Surname": student["surname"],
                "First Name": student["first_name"],
            }
            for label, day_date, session_name in slot_columns:
                record[label] = old.get(
                    (int(student["id"]), day_date.isoformat(), session_name), "Not marked"
                )
            table_rows.append(record)

        editable = pd.DataFrame(table_rows, index=students["id"].astype(int).tolist())
        st.info(
            "Choose a status for each morning and afternoon session. "
            "Present and Late each count as 0.5 day; Absent and Excused count as 0 days. "
            "Leave a cell as Not marked if that session has not yet been recorded."
        )
        column_config = {
            "Admission No.": st.column_config.TextColumn(disabled=True),
            "Surname": st.column_config.TextColumn(disabled=True),
            "First Name": st.column_config.TextColumn(disabled=True),
        }
        for label, _, _ in slot_columns:
            column_config[label] = st.column_config.SelectboxColumn(
                label, options=["Not marked"] + STATUSES, required=True
            )

        with st.form("weekly_attendance_form"):
            edited = st.data_editor(
                editable,
                use_container_width=True,
                hide_index=True,
                column_config=column_config,
                disabled=["Admission No.", "Surname", "First Name"],
                key=f"weekly_editor_{grade}_{week_start.isoformat()}"
            )
            save_week = st.form_submit_button("Save weekly attendance", type="primary")

        if save_week:
            saved_count = 0
            for label, day_date, session_name in slot_columns:
                marks = {}
                for student_id, row in edited.iterrows():
                    status_value = row.get(label, "Not marked")
                    if status_value in STATUSES:
                        marks[int(student_id)] = status_value
                if marks:
                    save_attendance(day_date, grade, session_name, marks, user["display_name"])
                    saved_count += len(marks)
            st.success(f"Saved {saved_count} student-session entries for this Monday–Friday week.")
            st.rerun()

elif page == "Attendance Balances":
    st.title("Weekly & Term Attendance Balances")
    term = current_term()
    if not term:
        st.warning("The administrator must configure an academic term first.")
        st.stop()

    term_start = date.fromisoformat(term["start_date"])
    term_end = date.fromisoformat(term["end_date"])
    a, b = st.columns(2)
    grade = a.selectbox("Grade", ["All grades"] + GRADES, key="balance_grade")
    chosen_day = b.date_input(
        "Choose any date in the week",
        value=min(max(date.today(), term_start), term_end),
        min_value=term_start,
        max_value=term_end,
        key="balance_week_day",
        help="The system calculates Monday to Friday for the selected week."
    )
    week_start = chosen_day - timedelta(days=chosen_day.weekday())
    week_end = week_start + timedelta(days=4)
    week_query_start = max(week_start, term_start)
    week_query_end = min(week_end, term_end)
    students = get_students(None if grade == "All grades" else grade, active_only=False)
    rows = []
    for _, student in students.iterrows():
        week_units, week_present, week_absent, week_excused = attendance_totals(
            int(student["id"]), week_query_start.isoformat(), week_query_end.isoformat()
        )
        term_units, term_present, term_absent, term_excused = attendance_totals(
            int(student["id"]), term["start_date"], term["end_date"]
        )
        with db() as con:
            balance = con.execute(
                """SELECT brought_forward FROM balances
                   WHERE student_id=? AND academic_year=? AND term_name=?""",
                (int(student["id"]), term["academic_year"], term["term_name"])
            ).fetchone()
        brought = float(balance["brought_forward"]) if balance else 0.0
        rows.append({
            "Admission No.": student["admission_no"],
            "Surname": student["surname"],
            "First Name": student["first_name"],
            "Grade": student["current_grade"],
            "This Week (days)": week_units,
            "Term to Date (days)": term_units,
            "Brought Forward (days)": brought,
            "Cumulative Balance (days)": brought + term_units,
            "Present Sessions This Week": week_present,
            "Absent Sessions This Week": week_absent,
            "Excused Sessions This Week": week_excused,
        })
    result = pd.DataFrame(rows)
    st.caption(
        f"{term['academic_year']} · {term['term_name']} · Week "
        f"{week_start.strftime('%d %b %Y')} to {week_end.strftime('%d %b %Y')}"
    )
    st.info(
        "A full day is 1.0. Each Present or Late session adds 0.5 day. "
        "The cumulative balance is brought-forward days plus all attendance earned so far in the term."
    )
    st.dataframe(result, use_container_width=True, hide_index=True)
    st.download_button(
        "Download weekly attendance balances (CSV)",
        result.to_csv(index=False).encode("utf-8"),
        file_name=f"weekly_attendance_balances_{week_start.isoformat()}.csv",
        mime="text/csv"
    )

elif page == "Registers & Reports":
    st.title("Registers & Printable Reports")
    st.caption("Term totals remain available here; use Attendance Balances for the selected Monday–Friday weekly breakdown.")
    term = current_term()
    if not term:
        st.warning("The administrator must configure an academic term first.")
        st.stop()
    grade = st.selectbox("Grade", ["All grades"] + GRADES, key="report_grade")
    students = get_students(None if grade=="All grades" else grade, active_only=False)
    data = []
    for _,s in students.iterrows():
        units, p, a, e = attendance_totals(s["id"],term["start_date"],term["end_date"])
        with db() as con:
            b = con.execute("""SELECT brought_forward FROM balances WHERE student_id=?
            AND academic_year=? AND term_name=?""",(int(s.id),term["academic_year"],term["term_name"])).fetchone()
        bf = float(b["brought_forward"]) if b else 0.0
        data.append({"Admission No.":s.admission_no,"Surname":s.surname,"First Name":s.first_name,
                     "Age":s.age,"Grade":s.current_grade,"In This Term":units,
                     "Brought Forward":bf,"Total":bf+units,"Present Sessions":p,
                     "Absent Sessions":a,"Excused Sessions":e})
    report = pd.DataFrame(data)
    st.subheader("Printable attendance register")
    st.dataframe(report,use_container_width=True,hide_index=True)
    st.download_button("Download register as Excel", report.to_csv(index=False).encode("utf-8"),
                       "west_side_attendance_register.csv","text/csv")
    html = report.to_html(index=False, border=1)
    print_html = f"""<html><head><style>
    body{{font-family:Arial;margin:20px}}h1,h2{{text-align:center}}
    table{{border-collapse:collapse;width:100%;font-size:11px}}
    th,td{{border:1px solid #333;padding:6px;text-align:center}}
    th{{background:#e8eef5}}@page{{size:landscape;margin:12mm}}
    </style></head><body><h1>{SCHOOL}</h1><h2>Attendance Register</h2>
    <p>{term['academic_year']} · {term['term_name']} · {grade}</p>{html}</body></html>"""
    st.download_button("Download print-ready register (HTML)",print_html.encode("utf-8"),
                       "west_side_print_register.html","text/html")
    st.caption("Open the HTML file in a browser and use Print → Save as PDF or select your printer.")

elif page == "Term Setup":
    st.title("Academic Term Setup")
    if user["role"] != "Admin":
        st.error("Only administrators can configure terms and balances.")
        st.stop()
    st.write("Create the academic year and term dates. Attendance entries outside these dates will not be accepted.")
    with st.form("term_form"):
        year = st.text_input("Academic year", "2026–2027")
        term_name = st.selectbox("Term", TERMS)
        a,b = st.columns(2)
        start = a.date_input("Term start date", date.today())
        end = b.date_input("Term end date", date.today()+timedelta(days=90))
        save_term = st.form_submit_button("Save term", type="primary")
    if save_term:
        if end < start:
            st.error("The end date must be after the start date.")
        else:
            with db() as con:
                con.execute("""INSERT INTO terms(academic_year,term_name,start_date,end_date)
                VALUES(?,?,?,?) ON CONFLICT(academic_year,term_name) DO UPDATE SET
                start_date=excluded.start_date,end_date=excluded.end_date""",
                (year.strip(),term_name,start.isoformat(),end.isoformat()))
            st.success("Academic term saved.")
    st.divider()
    st.subheader("Set brought-forward balances")
    students = get_students(active_only=True)
    if students.empty:
        st.info("Register students before setting balances.")
    else:
        with st.form("bf_form"):
            bf_grade = st.selectbox("Grade",GRADES,key="bf_grade")
            bf_students = students[students.current_grade==bf_grade]
            if not bf_students.empty:
                chosen = st.selectbox("Student",bf_students.id.tolist(),
                    format_func=lambda x:f"{bf_students.loc[bf_students.id==x,'admission_no'].iloc[0]} – {bf_students.loc[bf_students.id==x,'first_name'].iloc[0]} {bf_students.loc[bf_students.id==x,'surname'].iloc[0]}")
            else:
                chosen = None
            bf_year = st.text_input("Academic year for balance","2026–2027")
            bf_term = st.selectbox("Term for balance",TERMS)
            bf_value = st.number_input("Brought-forward attendance (days)",min_value=0.0,step=0.5)
            save_bf = st.form_submit_button("Save brought-forward balance",disabled=chosen is None)
        if save_bf and chosen is not None:
            with db() as con:
                con.execute("""INSERT INTO balances(student_id,academic_year,term_name,brought_forward)
                VALUES(?,?,?,?) ON CONFLICT(student_id,academic_year,term_name)
                DO UPDATE SET brought_forward=excluded.brought_forward""",
                (int(chosen),bf_year.strip(),bf_term,float(bf_value)))
            st.success("Brought-forward balance saved.")

