import os, sqlite3, json, uuid, base64
from datetime import datetime, timedelta
from flask import (Flask, render_template, request, session, redirect,
                   url_for, jsonify, send_from_directory)
from werkzeug.utils import secure_filename
from functools import wraps

app = Flask(__name__)
app.secret_key = 'stracker-xk9-mz72-qw'
app.config['UPLOAD_FOLDER'] = 'uploads'
app.config['PROFILE_FOLDER'] = 'profiles'
app.config['CAPTURE_FOLDER'] = 'captures'
app.config['MAX_CONTENT_LENGTH'] = 80 * 1024 * 1024
DATABASE = 'study_tracker.db'

for f in [app.config['UPLOAD_FOLDER'], app.config['PROFILE_FOLDER'], app.config['CAPTURE_FOLDER']]:
    os.makedirs(f, exist_ok=True)

# ── Database helpers ──────────────────────────────────────────────────
def get_db():
    db = sqlite3.connect(DATABASE)
    db.row_factory = sqlite3.Row
    return db

def init_db():
    db = get_db()
    db.executescript('''
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            password TEXT NOT NULL,
            role TEXT NOT NULL CHECK(role IN ('teacher','student')),
            name TEXT NOT NULL,
            email TEXT DEFAULT '',
            profile_img TEXT DEFAULT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS courses (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            teacher_id INTEGER NOT NULL,
            subject TEXT NOT NULL,
            year TEXT NOT NULL,
            semester TEXT NOT NULL,
            class_name TEXT NOT NULL,
            unit TEXT DEFAULT '',
            enroll_code TEXT UNIQUE NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(teacher_id) REFERENCES users(id)
        );
        CREATE TABLE IF NOT EXISTS enrollments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            student_id INTEGER NOT NULL,
            course_id INTEGER NOT NULL,
            enrolled_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(student_id) REFERENCES users(id),
            FOREIGN KEY(course_id) REFERENCES courses(id),
            UNIQUE(student_id, course_id)
        );
        CREATE TABLE IF NOT EXISTS materials (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            course_id INTEGER NOT NULL,
            title TEXT NOT NULL,
            mtype TEXT NOT NULL CHECK(mtype IN ('pdf','url')),
            content TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(course_id) REFERENCES courses(id)
        );
        CREATE TABLE IF NOT EXISTS study_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            student_id INTEGER NOT NULL,
            course_id INTEGER NOT NULL,
            material_id INTEGER,
            start_time TIMESTAMP NOT NULL,
            end_time TIMESTAMP,
            duration INTEGER DEFAULT 0,
            FOREIGN KEY(student_id) REFERENCES users(id),
            FOREIGN KEY(course_id) REFERENCES courses(id)
        );
        CREATE TABLE IF NOT EXISTS tests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            course_id INTEGER NOT NULL,
            title TEXT NOT NULL,
            questions TEXT NOT NULL,
            duration_min INTEGER DEFAULT 30,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(course_id) REFERENCES courses(id)
        );
        CREATE TABLE IF NOT EXISTS test_submissions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            test_id INTEGER NOT NULL,
            student_id INTEGER NOT NULL,
            answers TEXT NOT NULL,
            score INTEGER DEFAULT 0,
            total INTEGER DEFAULT 0,
            submitted_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(test_id) REFERENCES tests(id),
            FOREIGN KEY(student_id) REFERENCES users(id),
            UNIQUE(test_id, student_id)
        );
        CREATE TABLE IF NOT EXISTS behavior_captures (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            student_id INTEGER NOT NULL,
            session_id INTEGER,
            video_path TEXT NOT NULL,
            attention REAL DEFAULT 0,
            status TEXT DEFAULT 'unknown',
            captured_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(student_id) REFERENCES users(id),
            FOREIGN KEY(session_id) REFERENCES study_sessions(id)
        );
    ''')
    db.commit()
    db.close()

# ── Decorators ────────────────────────────────────────────────────────
def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if 'user_id' not in session:
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated

def role_required(role):
    def decorator(f):
        @wraps(f)
        def decorated(*args, **kwargs):
            if session.get('role') != role:
                return redirect(url_for('login'))
            return f(*args, **kwargs)
        return decorated
    return decorator

# ── Auth Routes ───────────────────────────────────────────────────────
@app.route('/')
def index():
    if 'user_id' in session:
        return redirect(url_for('teacher_page') if session['role'] == 'teacher' else url_for('student_page'))
    return redirect(url_for('login'))

@app.route('/login')
def login():
    return render_template('login.html')

@app.route('/register', methods=['POST'])
def register():
    db = get_db()
    username = request.form.get('username', '').strip()
    password = request.form.get('password', '').strip()
    name = request.form.get('name', '').strip()
    role = request.form.get('role', '').strip()
    email = request.form.get('email', '').strip()
    if not all([username, password, name, role in ('teacher', 'student')]):
        db.close()
        return jsonify(ok=False, msg='All fields are required')
    if db.execute('SELECT id FROM users WHERE username=?', (username,)).fetchone():
        db.close()
        return jsonify(ok=False, msg='Username already taken')
    profile_img = None
    if 'profile_img' in request.files:
        f = request.files['profile_img']
        if f.filename:
            ext = f.filename.rsplit('.', 1)[-1].lower()
            if ext in ('png', 'jpg', 'jpeg', 'gif', 'webp'):
                fname = f"{uuid.uuid4().hex}.{ext}"
                f.save(os.path.join(app.config['PROFILE_FOLDER'], fname))
                profile_img = fname
    db.execute(
        'INSERT INTO users(username,password,role,name,email,profile_img) VALUES(?,?,?,?,?,?)',
        (username, password, role, name, email, profile_img)
    )
    db.commit()
    db.close()
    return jsonify(ok=True, msg='Registered successfully')

@app.route('/login/post', methods=['POST'])
def login_post():
    db = get_db()
    u = request.form.get('username', '').strip()
    p = request.form.get('password', '').strip()
    row = db.execute('SELECT * FROM users WHERE username=? AND password=?', (u, p)).fetchone()
    if not row:
        db.close()
        return jsonify(ok=False, msg='Invalid credentials')
    session['user_id'] = row['id']
    session['username'] = row['username']
    session['role'] = row['role']
    session['name'] = row['name']
    session['profile_img'] = row['profile_img']
    db.close()
    return jsonify(ok=True, role=row['role'])

@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('login'))

# ── Profile image serving ────────────────────────────────────────────
@app.route('/profiles/<fname>')
def serve_profile(fname):
    return send_from_directory(app.config['PROFILE_FOLDER'], fname)

# ── Teacher Routes ────────────────────────────────────────────────────
@app.route('/teacher')
@login_required
@role_required('teacher')
def teacher_page():
    return render_template('teacher.html')

@app.route('/teacher/profile', methods=['POST'])
@login_required
@role_required('teacher')
def teacher_profile_update():
    db = get_db()
    name = request.form.get('name', '').strip()
    email = request.form.get('email', '').strip()
    if name:
        db.execute('UPDATE users SET name=?, email=? WHERE id=?', (name, email, session['user_id']))
    if 'profile_img' in request.files:
        f = request.files['profile_img']
        if f.filename:
            ext = f.filename.rsplit('.', 1)[-1].lower()
            if ext in ('png', 'jpg', 'jpeg', 'gif', 'webp'):
                fname = f"{uuid.uuid4().hex}.{ext}"
                f.save(os.path.join(app.config['PROFILE_FOLDER'], fname))
                db.execute('UPDATE users SET profile_img=? WHERE id=?', (fname, session['user_id']))
                session['profile_img'] = fname
    db.commit()
    db.close()
    return jsonify(ok=True)

@app.route('/teacher/courses', methods=['GET', 'POST'])
@login_required
@role_required('teacher')
def teacher_courses():
    db = get_db()
    if request.method == 'POST':
        subj = request.form.get('subject', '').strip()
        yr = request.form.get('year', '').strip()
        sem = request.form.get('semester', '').strip()
        cls = request.form.get('class_name', '').strip()
        unit = request.form.get('unit', '').strip()
        if not all([subj, yr, sem, cls]):
            db.close()
            return jsonify(ok=False, msg='Fill all required fields')
        code = uuid.uuid4().hex[:8].upper()
        db.execute(
            'INSERT INTO courses(teacher_id,subject,year,semester,class_name,unit,enroll_code) VALUES(?,?,?,?,?,?,?)',
            (session['user_id'], subj, yr, sem, cls, unit, code)
        )
        db.commit()
        rows = db.execute('SELECT * FROM courses WHERE teacher_id=? ORDER BY id DESC', (session['user_id'],)).fetchall()
        db.close()
        return jsonify(ok=True, courses=[dict(r) for r in rows])
    rows = db.execute('SELECT * FROM courses WHERE teacher_id=? ORDER BY id DESC', (session['user_id'],)).fetchall()
    db.close()
    return jsonify([dict(r) for r in rows])

@app.route('/teacher/courses/<int:cid>/delete', methods=['DELETE'])
@login_required
@role_required('teacher')
def delete_course(cid):
    db = get_db()
    db.execute('DELETE FROM courses WHERE id=? AND teacher_id=?', (cid, session['user_id']))
    db.commit()
    db.close()
    return jsonify(ok=True)

# ── Materials ─────────────────────────────────────────────────────────
@app.route('/teacher/materials', methods=['POST'])
@login_required
@role_required('teacher')
def add_material():
    db = get_db()
    cid = request.form.get('course_id', '')
    title = request.form.get('title', '').strip()
    mtype = request.form.get('mtype', '')
    content = ''
    if mtype == 'pdf':
        if 'file' not in request.files or not request.files['file'].filename:
            db.close()
            return jsonify(ok=False, msg='No PDF file selected')
        f = request.files['file']
        if not f.filename.lower().endswith('.pdf'):
            db.close()
            return jsonify(ok=False, msg='Only PDF files are allowed')
        fname = secure_filename(f.filename)
        f.save(os.path.join(app.config['UPLOAD_FOLDER'], fname))
        content = fname
    else:
        content = request.form.get('url', '').strip()
    if not all([cid, title, mtype, content]):
        db.close()
        return jsonify(ok=False, msg='Fill all fields')
    db.execute('INSERT INTO materials(course_id,title,mtype,content) VALUES(?,?,?,?)', (cid, title, mtype, content))
    db.commit()
    rows = db.execute('SELECT * FROM materials WHERE course_id=? ORDER BY id DESC', (cid,)).fetchall()
    db.close()
    return jsonify(ok=True, materials=[dict(r) for r in rows])

@app.route('/teacher/materials/<int:cid>')
@login_required
@role_required('teacher')
def get_materials(cid):
    db = get_db()
    rows = db.execute('SELECT * FROM materials WHERE course_id=? ORDER BY id DESC', (cid,)).fetchall()
    db.close()
    return jsonify([dict(r) for r in rows])

@app.route('/teacher/materials/<int:mid>/delete', methods=['DELETE'])
@login_required
@role_required('teacher')
def delete_material(mid):
    db = get_db()
    mat = db.execute('SELECT * FROM materials WHERE id=?', (mid,)).fetchone()
    if mat and mat['mtype'] == 'pdf':
        fp = os.path.join(app.config['UPLOAD_FOLDER'], mat['content'])
        if os.path.exists(fp):
            os.remove(fp)
    db.execute('DELETE FROM materials WHERE id=?', (mid,))
    db.commit()
    db.close()
    return jsonify(ok=True)

@app.route('/uploads/<fname>')
def serve_upload(fname):
    return send_from_directory(app.config['UPLOAD_FOLDER'], fname)

# ── Tests ─────────────────────────────────────────────────────────────
@app.route('/teacher/tests', methods=['POST'])
@login_required
@role_required('teacher')
def create_test():
    db = get_db()
    cid = request.form.get('course_id', '')
    title = request.form.get('title', '').strip()
    duration = int(request.form.get('duration', '30'))
    questions = request.form.get('questions', '[]')
    if not all([cid, title]):
        db.close()
        return jsonify(ok=False, msg='Fill required fields')
    db.execute(
        'INSERT INTO tests(course_id,title,questions,duration_min) VALUES(?,?,?,?)',
        (cid, title, questions, duration)
    )
    db.commit()
    db.close()
    return jsonify(ok=True, msg='Test created')

@app.route('/teacher/tests/<int:cid>')
@login_required
@role_required('teacher')
def get_tests(cid):
    db = get_db()
    rows = db.execute('SELECT * FROM tests WHERE course_id=? ORDER BY id DESC', (cid,)).fetchall()
    db.close()
    return jsonify([dict(r) for r in rows])

@app.route('/teacher/tests/<int:tid>/results')
@login_required
@role_required('teacher')
def test_results(tid):
    db = get_db()
    subs = db.execute('''
        SELECT ts.*, u.name, u.username, u.profile_img
        FROM test_submissions ts JOIN users u ON ts.student_id=u.id
        WHERE ts.test_id=? ORDER BY ts.score DESC
    ''', (tid,)).fetchall()
    test = db.execute('SELECT * FROM tests WHERE id=?', (tid,)).fetchone()
    db.close()
    return jsonify(submissions=[dict(s) for s in subs], test=dict(test) if test else None)

@app.route('/teacher/students/<int:cid>')
@login_required
@role_required('teacher')
def course_students(cid):
    db = get_db()
    rows = db.execute('''
        SELECT u.id, u.name, u.username, u.profile_img, e.enrolled_at
        FROM enrollments e JOIN users u ON e.student_id=u.id
        WHERE e.course_id=?
    ''', (cid,)).fetchall()
    db.close()
    return jsonify([dict(r) for r in rows])

@app.route('/teacher/student/<int:sid>/behavior')
@login_required
@role_required('teacher')
def student_behavior(sid):
    db = get_db()
    caps = db.execute('''
        SELECT bc.*, c.subject, c.class_name
        FROM behavior_captures bc
        JOIN study_sessions ss ON bc.session_id=ss.id
        JOIN courses c ON ss.course_id=c.id
        WHERE bc.student_id=? AND c.teacher_id=?
        ORDER BY bc.captured_at DESC LIMIT 50
    ''', (sid, session['user_id'])).fetchall()
    stud = db.execute('SELECT name, username, profile_img FROM users WHERE id=?', (sid,)).fetchone()
    db.close()
    return jsonify(captures=[dict(c) for c in caps], student=dict(stud) if stud else None)

@app.route('/teacher/study-stats/<int:cid>')
@login_required
@role_required('teacher')
def teacher_study_stats(cid):
    """Teacher view of student study time per course — unique endpoint name"""
    db = get_db()
    rows = db.execute('''
        SELECT u.name, u.username, SUM(ss.duration) as total_time
        FROM study_sessions ss
        JOIN users u ON ss.student_id=u.id
        JOIN enrollments e ON e.student_id=u.id AND e.course_id=?
        WHERE ss.course_id=?
        GROUP BY ss.student_id ORDER BY total_time DESC
    ''', (cid, cid)).fetchall()
    db.close()
    return jsonify([dict(r) for r in rows])

# ── Teacher dashboard stats ───────────────────────────────────────────
@app.route('/teacher/dashboard-stats')
@login_required
@role_required('teacher')
def teacher_dash_stats():
    db = get_db()
    courses = db.execute('SELECT COUNT(*) as c FROM courses WHERE teacher_id=?', (session['user_id'],)).fetchone()['c']
    students = db.execute('''
        SELECT COUNT(DISTINCT student_id) as c FROM enrollments e
        JOIN courses c ON e.course_id=c.id WHERE c.teacher_id=?
    ''', (session['user_id'],)).fetchone()['c']
    materials = db.execute('''
        SELECT COUNT(*) as c FROM materials m
        JOIN courses c ON m.course_id=c.id WHERE c.teacher_id=?
    ''', (session['user_id'],)).fetchone()['c']
    tests = db.execute('''
        SELECT COUNT(*) as c FROM tests t
        JOIN courses c ON t.course_id=c.id WHERE c.teacher_id=?
    ''', (session['user_id'],)).fetchone()['c']
    recent = db.execute('''
        SELECT ts.score, ts.total, ts.submitted_at, u.name, t.title
        FROM test_submissions ts
        JOIN users u ON ts.student_id=u.id
        JOIN tests t ON ts.test_id=t.id
        JOIN courses c ON t.course_id=c.id
        WHERE c.teacher_id=?
        ORDER BY ts.submitted_at DESC LIMIT 10
    ''', (session['user_id'],)).fetchall()
    db.close()
    return jsonify(
        courses=courses, students=students, materials=materials, tests=tests,
        recent=[dict(r) for r in recent]
    )

# ── Student Routes ────────────────────────────────────────────────────
@app.route('/student')
@login_required
@role_required('student')
def student_page():
    return render_template('student.html')

@app.route('/student/enroll', methods=['POST'])
@login_required
@role_required('student')
def enroll():
    db = get_db()
    code = request.form.get('code', '').strip().upper()
    course = db.execute('SELECT * FROM courses WHERE enroll_code=?', (code,)).fetchone()
    if not course:
        db.close()
        return jsonify(ok=False, msg='Invalid enrollment code')
    exists = db.execute(
        'SELECT id FROM enrollments WHERE student_id=? AND course_id=?',
        (session['user_id'], course['id'])
    ).fetchone()
    if exists:
        db.close()
        return jsonify(ok=False, msg='Already enrolled in this course')
    db.execute('INSERT INTO enrollments(student_id,course_id) VALUES(?,?)',
               (session['user_id'], course['id']))
    db.commit()
    db.close()
    return jsonify(ok=True, msg='Enrolled successfully')

@app.route('/student/courses')
@login_required
@role_required('student')
def student_courses():
    db = get_db()
    rows = db.execute('''
        SELECT c.*, u.name as teacher_name FROM courses c
        JOIN enrollments e ON e.course_id=c.id
        JOIN users u ON c.teacher_id=u.id
        WHERE e.student_id=? ORDER BY c.id DESC
    ''', (session['user_id'],)).fetchall()
    db.close()
    return jsonify([dict(r) for r in rows])

@app.route('/student/materials/<int:cid>')
@login_required
@role_required('student')
def student_materials(cid):
    db = get_db()
    rows = db.execute('SELECT * FROM materials WHERE course_id=? ORDER BY id DESC', (cid,)).fetchall()
    db.close()
    return jsonify([dict(r) for r in rows])

@app.route('/student/study/start', methods=['POST'])
@login_required
@role_required('student')
def study_start():
    db = get_db()
    cid = request.form.get('course_id', '')
    mid = request.form.get('material_id', '')
    now = datetime.now().isoformat()
    cur = db.execute(
        'INSERT INTO study_sessions(student_id,course_id,material_id,start_time) VALUES(?,?,?,?)',
        (session['user_id'], cid, mid, now)
    )
    db.commit()
    db.close()
    return jsonify(ok=True, session_id=cur.lastrowid, start=now)

@app.route('/student/study/end', methods=['POST'])
@login_required
@role_required('student')
def study_end():
    db = get_db()
    sid = request.form.get('session_id', '')
    start_str = request.form.get('start_time', '')
    now = datetime.now()
    try:
        start = datetime.fromisoformat(start_str)
        dur = int((now - start).total_seconds())
    except Exception:
        dur = 0
    db.execute(
        'UPDATE study_sessions SET end_time=?, duration=? WHERE id=? AND student_id=?',
        (now.isoformat(), dur, sid, session['user_id'])
    )
    db.commit()
    db.close()
    return jsonify(ok=True, duration=dur)

@app.route('/student/study/stats')
@login_required
@role_required('student')
def student_study_stats():
    """Student view of own study stats — unique endpoint name to avoid collision"""
    db = get_db()
    rows = db.execute('''
        SELECT c.subject, c.id as course_id, SUM(ss.duration) as total_time,
               COUNT(ss.id) as sessions
        FROM study_sessions ss
        JOIN courses c ON ss.course_id=c.id
        WHERE ss.student_id=? AND ss.duration>0
        GROUP BY ss.course_id ORDER BY total_time DESC
    ''', (session['user_id'],)).fetchall()
    daily = []
    for i in range(6, -1, -1):
        d = (datetime.now() - timedelta(days=i)).strftime('%Y-%m-%d')
        total = db.execute('''
            SELECT COALESCE(SUM(duration),0) as t FROM study_sessions
            WHERE student_id=? AND DATE(start_time)=?
        ''', (session['user_id'], d)).fetchone()['t']
        daily.append({'date': d, 'seconds': total})
    db.close()
    return jsonify(courses=[dict(r) for r in rows], daily=daily)

# ── Student Tests ─────────────────────────────────────────────────────
@app.route('/student/tests')
@login_required
@role_required('student')
def student_tests():
    db = get_db()
    rows = db.execute('''
        SELECT t.*, c.subject, c.class_name,
               (SELECT id FROM test_submissions WHERE test_id=t.id AND student_id=?) as submitted
        FROM tests t
        JOIN enrollments e ON e.course_id=t.course_id
        JOIN courses c ON t.course_id=c.id
        WHERE e.student_id=?
        ORDER BY t.created_at DESC
    ''', (session['user_id'], session['user_id'])).fetchall()
    db.close()
    return jsonify([dict(r) for r in rows])

@app.route('/student/tests/<int:tid>')
@login_required
@role_required('student')
def get_test_detail(tid):
    db = get_db()
    t = db.execute('SELECT * FROM tests WHERE id=?', (tid,)).fetchone()
    sub = db.execute(
        'SELECT * FROM test_submissions WHERE test_id=? AND student_id=?',
        (tid, session['user_id'])
    ).fetchone()
    db.close()
    if not t:
        return jsonify(ok=False, msg='Test not found')
    return jsonify(ok=True, test=dict(t), submission=dict(sub) if sub else None)

@app.route('/student/tests/<int:tid>/submit', methods=['POST'])
@login_required
@role_required('student')
def submit_test(tid):
    db = get_db()
    answers = request.form.get('answers', '[]')
    t = db.execute('SELECT * FROM tests WHERE id=?', (tid,)).fetchone()
    if not t:
        db.close()
        return jsonify(ok=False, msg='Test not found')
    exists = db.execute(
        'SELECT id FROM test_submissions WHERE test_id=? AND student_id=?',
        (tid, session['user_id'])
    ).fetchone()
    if exists:
        db.close()
        return jsonify(ok=False, msg='Already submitted')
    questions = json.loads(t['questions'])
    ans_list = json.loads(answers)
    score = 0
    for i, q in enumerate(questions):
        if i < len(ans_list) and str(ans_list[i]) == str(q.get('correct', '')):
            score += 1
    db.execute(
        'INSERT INTO test_submissions(test_id,student_id,answers,score,total) VALUES(?,?,?,?,?)',
        (tid, session['user_id'], answers, score, len(questions))
    )
    db.commit()
    db.close()
    pct = round(score / len(questions) * 100, 1) if questions else 0
    return jsonify(ok=True, score=score, total=len(questions), pct=pct)

@app.route('/student/results')
@login_required
@role_required('student')
def student_results():
    db = get_db()
    rows = db.execute('''
        SELECT ts.*, t.title as test_title, t.duration_min, c.subject, c.class_name
        FROM test_submissions ts
        JOIN tests t ON ts.test_id=t.id
        JOIN courses c ON t.course_id=c.id
        WHERE ts.student_id=? ORDER BY ts.submitted_at DESC
    ''', (session['user_id'],)).fetchall()
    db.close()
    return jsonify([dict(r) for r in rows])

# ── Behavior Capture ──────────────────────────────────────────────────
@app.route('/student/capture', methods=['POST'])
@login_required
@role_required('student')
def capture_behavior():
    if 'video' not in request.files:
        return jsonify(ok=False, msg='No video data')
    f = request.files['video']
    sid = request.form.get('session_id', '')
    attention = float(request.form.get('attention', '0'))
    fname = f"{uuid.uuid4().hex}.webm"
    f.save(os.path.join(app.config['CAPTURE_FOLDER'], fname))
    status = 'active' if attention > 30 else ('low' if attention > 10 else 'inactive')
    db = get_db()
    db.execute(
        'INSERT INTO behavior_captures(student_id,session_id,video_path,attention,status) VALUES(?,?,?,?,?)',
        (session['user_id'], sid, fname, attention, status)
    )
    db.commit()
    db.close()
    return jsonify(ok=True)

@app.route('/captures/<fname>')
@login_required
def serve_capture(fname):
    return send_from_directory(app.config['CAPTURE_FOLDER'], fname)

# ── Init & Run ───────────────────────────────────────────────────────
init_db()
if __name__ == '__main__':
    app.run(debug=True, port=5000)