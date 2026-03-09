import os
import sqlite3
from datetime import datetime, date
import shutil
from io import BytesIO

from flask import Flask, request, jsonify, session, send_file, render_template
from werkzeug.security import generate_password_hash, check_password_hash
from fpdf import FPDF
from openpyxl import Workbook

app = Flask(__name__)
app.secret_key = 'super_secret_school_key'
DB_PATH = 'school.db'
BACKUP_DIR = 'backups'

os.makedirs(BACKUP_DIR, exist_ok=True)

def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_db()
    c = conn.cursor()
    
    # Users table
    c.execute('''CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT UNIQUE NOT NULL,
        password TEXT NOT NULL,
        role TEXT NOT NULL
    )''')
    
    # Employees table
    c.execute('''CREATE TABLE IF NOT EXISTS employees (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        first_name TEXT NOT NULL,
        last_name TEXT NOT NULL,
        rank TEXT,
        subject TEXT,
        phone TEXT,
        email TEXT,
        emp_type TEXT NOT NULL
    )''')
    
    # Attendance table (Absences, Lates, etc)
    c.execute('''CREATE TABLE IF NOT EXISTS attendance (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        employee_id INTEGER,
        type TEXT NOT NULL, -- "absence", "late", "early_leave"
        date TEXT NOT NULL,
        time TEXT NOT NULL,
        justified BOOLEAN NOT NULL DEFAULT 0,
        reason TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY(employee_id) REFERENCES employees(id)
    )''')
    
    # Seed default Admin user if not exists
    c.execute('SELECT * FROM users WHERE username = ?', ('admin',))
    if not c.fetchone():
        hashed_pw = generate_password_hash('admin123')
        c.execute('INSERT INTO users (username, password, role) VALUES (?, ?, ?)',
                  ('admin', hashed_pw, 'admin'))

    c.execute('SELECT * FROM users WHERE username = ?', ('hr',))
    if not c.fetchone():
        hashed_pw = generate_password_hash('hr123')
        c.execute('INSERT INTO users (username, password, role) VALUES (?, ?, ?)',
                  ('hr', hashed_pw, 'hr'))

    c.execute('SELECT * FROM users WHERE username = ?', ('principal',))
    if not c.fetchone():
        hashed_pw = generate_password_hash('principal123')
        c.execute('INSERT INTO users (username, password, role) VALUES (?, ?, ?)',
                  ('principal', hashed_pw, 'principal'))
                  
    conn.commit()
    conn.close()

init_db()

def require_auth(roles):
    def decorator(f):
        def wrapped(*args, **kwargs):
            if 'user_id' not in session:
                return jsonify({'error': 'Unauthorized'}), 401
            if session['role'] not in roles:
                return jsonify({'error': 'Forbidden access'}), 403
            return f(*args, **kwargs)
        wrapped.__name__ = f.__name__
        return wrapped
    return decorator

@app.route('/')
def index():
    return render_template('index.html')

# -- AUTHENTICATION --
@app.route('/api/login', methods=['POST'])
def login():
    data = request.json
    username = data.get('username')
    password = data.get('password')
    
    conn = get_db()
    c = conn.cursor()
    c.execute('SELECT * FROM users WHERE username = ?', (username,))
    user = c.fetchone()
    conn.close()
    
    if user and check_password_hash(user['password'], password):
        session['user_id'] = user['id']
        session['role'] = user['role']
        session['username'] = user['username']
        return jsonify({'message': 'Logged in successfully', 'role': user['role'], 'username': user['username']})
    
    return jsonify({'error': 'Invalid credentials'}), 401

@app.route('/api/logout', methods=['POST'])
def logout():
    session.clear()
    return jsonify({'message': 'Logged out'})

@app.route('/api/me', methods=['GET'])
def me():
    if 'user_id' in session:
        return jsonify({'username': session['username'], 'role': session['role']})
    return jsonify({'error': 'Not logged in'}), 401

@app.route('/api/change_password', methods=['POST'])
@require_auth(['admin', 'principal', 'hr'])
def change_password():
    data = request.json
    old_pw = data.get('old_password')
    new_pw = data.get('new_password')
    
    conn = get_db()
    c = conn.cursor()
    c.execute('SELECT * FROM users WHERE id = ?', (session['user_id'],))
    user = c.fetchone()
    
    if not check_password_hash(user['password'], old_pw):
        return jsonify({'error': 'Old password incorrect'}), 400
        
    c.execute('UPDATE users SET password = ? WHERE id = ?', (generate_password_hash(new_pw), session['user_id']))
    conn.commit()
    conn.close()
    
    return jsonify({'message': 'Password changed successfully'})

# -- EMPLOYEES --
@app.route('/api/employees', methods=['GET', 'POST'])
@require_auth(['admin', 'principal', 'hr'])
def manage_employees():
    conn = get_db()
    c = conn.cursor()
    
    if request.method == 'GET':
        query = request.args.get('q', '')
        if query:
            c.execute('SELECT * FROM employees WHERE first_name LIKE ? OR last_name LIKE ?', (f'%{query}%', f'%{query}%'))
        else:
            c.execute('SELECT * FROM employees ORDER BY id DESC')
        emps = [dict(row) for row in c.fetchall()]
        conn.close()
        return jsonify(emps)
        
    if request.method == 'POST':
        # HR and Admin can add
        if session['role'] not in ['admin', 'hr']:
            return jsonify({'error': 'Forbidden'}), 403
            
        data = request.json
        c.execute('''INSERT INTO employees 
                     (first_name, last_name, rank, subject, phone, email, emp_type)
                     VALUES (?, ?, ?, ?, ?, ?, ?)''', 
                  (data.get('first_name'), data.get('last_name'), data.get('rank'),
                   data.get('subject'), data.get('phone'), data.get('email'), data.get('emp_type')))
        conn.commit()
        last_id = c.lastrowid
        conn.close()
        return jsonify({'message': 'Employee added', 'id': last_id})

@app.route('/api/employees/<int:emp_id>', methods=['PUT', 'DELETE'])
@require_auth(['admin', 'hr'])
def edit_employee(emp_id):
    conn = get_db()
    c = conn.cursor()
    
    if request.method == 'PUT':
        data = request.json
        c.execute('''UPDATE employees SET 
                     first_name=?, last_name=?, rank=?, subject=?, phone=?, email=?, emp_type=?
                     WHERE id=?''', 
                  (data.get('first_name'), data.get('last_name'), data.get('rank'),
                   data.get('subject'), data.get('phone'), data.get('email'), data.get('emp_type'), emp_id))
        conn.commit()
        conn.close()
        return jsonify({'message': 'Employee updated'})
        
    if request.method == 'DELETE':
        # Cannot delete if they have attendance records (or decide to cascade)
        c.execute('DELETE FROM employees WHERE id=?', (emp_id,))
        c.execute('DELETE FROM attendance WHERE employee_id=?', (emp_id,))
        conn.commit()
        conn.close()
        return jsonify({'message': 'Employee deleted'})

# -- ATTENDANCE --
@app.route('/api/attendance', methods=['GET', 'POST'])
@require_auth(['admin', 'principal', 'hr'])
def manage_attendance():
    conn = get_db()
    c = conn.cursor()
    
    if request.method == 'GET':
        # Filtering logic
        month = request.args.get('month')
        emp_id = request.args.get('employee_id')
        
        query = '''
            SELECT a.*, e.first_name, e.last_name, e.emp_type
            FROM attendance a
            JOIN employees e ON a.employee_id = e.id
            WHERE 1=1
        '''
        params = []
        if month:
            query += ' AND a.date LIKE ?'
            params.append(f'{month}%')
        if emp_id:
            query += ' AND a.employee_id = ?'
            params.append(emp_id)
            
        query += ' ORDER BY a.date DESC, a.time DESC'
        
        c.execute(query, params)
        records = [dict(row) for row in c.fetchall()]
        conn.close()
        return jsonify(records)
        
    if request.method == 'POST':
        # Principal and Admin can add attendance
        if session['role'] not in ['admin', 'principal']:
            return jsonify({'error': 'Forbidden'}), 403
            
        data = request.json
        c.execute('''INSERT INTO attendance (employee_id, type, date, time, justified, reason)
                     VALUES (?, ?, ?, ?, ?, ?)''',
                  (data.get('employee_id'), data.get('type'), data.get('date'),
                   data.get('time'), data.get('justified', False), data.get('reason')))
        conn.commit()
        
        # Check if we need to alert (e.g. > 3 absences)
        c.execute("SELECT COUNT(*) as count FROM attendance WHERE employee_id=? AND type='absence'", (data.get('employee_id'),))
        absence_count = c.fetchone()['count']
        
        c.execute("SELECT first_name, last_name FROM employees WHERE id=?", (data.get('employee_id'),))
        emp = c.fetchone()
        
        alert = None
        if absence_count > 3:
            alert = f"تنبيه! لقد تجاوز {emp['first_name']} {emp['last_name']} الحد المسموح من الغيابات."
            
        conn.close()
        res = {'message': 'Attendance recorded'}
        if alert:
            res['alert'] = alert
            
        return jsonify(res)

@app.route('/api/attendance/<int:att_id>', methods=['DELETE'])
@require_auth(['admin', 'principal'])
def delete_attendance(att_id):
    conn = get_db()
    c = conn.cursor()
    c.execute('DELETE FROM attendance WHERE id=?', (att_id,))
    conn.commit()
    conn.close()
    return jsonify({'message': 'Record deleted'})

# -- DASHBOARD STATS --
@app.route('/api/stats', methods=['GET'])
@require_auth(['admin', 'principal', 'hr'])
def stats():
    conn = get_db()
    c = conn.cursor()
    
    c.execute('SELECT COUNT(*) as total FROM employees')
    total_emps = c.fetchone()['total']
    
    current_month = datetime.now().strftime('%Y-%m')
    c.execute("SELECT COUNT(*) as total FROM attendance WHERE type='absence' AND date LIKE ?", (f'{current_month}%',))
    monthly_absences = c.fetchone()['total']
    
    c.execute("SELECT COUNT(*) as total FROM attendance WHERE type='late' AND date LIKE ?", (f'{current_month}%',))
    monthly_lates = c.fetchone()['total']
    
    # Top offenders
    c.execute('''
        SELECT e.first_name, e.last_name, COUNT(a.id) as infractions
        FROM employees e
        JOIN attendance a ON e.id = a.employee_id
        WHERE a.date LIKE ?
        GROUP BY e.id
        ORDER BY infractions DESC
        LIMIT 5
    ''', (f'{current_month}%',))
    top_offenders = [dict(row) for row in c.fetchall()]
    
    conn.close()
    
    return jsonify({
        'total_employees': total_emps,
        'monthly_absences': monthly_absences,
        'monthly_lates': monthly_lates,
        'top_offenders': top_offenders
    })

# -- REPORTS EXPORT --
@app.route('/api/export/pdf', methods=['GET'])
@require_auth(['admin', 'principal', 'hr'])
def export_pdf():
    conn = get_db()
    c = conn.cursor()
    c.execute('''
        SELECT a.*, e.first_name, e.last_name 
        FROM attendance a
        JOIN employees e ON a.employee_id = e.id
        ORDER BY a.date DESC
    ''')
    records = c.fetchall()
    conn.close()
    
    pdf = FPDF()
    pdf.add_page()
    # Replace default font with a built-in one avoiding Arabic encoding issues for simplicity, 
    # but PDF export usually needs specific logic for Arabic. For now, we will handle ASCII equivalents or basic text.
    # In a full-blown production, we use a font supporting Arabic.
    pdf.set_font("Arial", size=12)
    pdf.cell(200, 10, txt="Rapport des Absences et Retards", ln=1, align='C')
    
    for r in records:
        txt = f"{r['date']} {r['time']} - {r['type'].upper()} : {r['first_name']} {r['last_name']} (Justifie: {r['justified']})"
        pdf.cell(200, 10, txt=txt, ln=1)
        
    pdf_out = BytesIO()
    pdf_string = pdf.output(dest='S').encode('latin-1', 'replace')
    pdf_out.write(pdf_string)
    pdf_out.seek(0)
    
    return send_file(pdf_out, as_attachment=True, download_name='rapport.pdf', mimetype='application/pdf')

@app.route('/api/export/excel', methods=['GET'])
@require_auth(['admin', 'principal', 'hr'])
def export_excel():
    conn = get_db()
    c = conn.cursor()
    c.execute('''
        SELECT e.first_name, e.last_name, a.type, a.date, a.time, a.justified, a.reason
        FROM attendance a
        JOIN employees e ON a.employee_id = e.id
        ORDER BY a.date DESC
    ''')
    records = c.fetchall()
    conn.close()
    
    wb = Workbook()
    ws = wb.active
    ws.title = "Absences"
    ws.append(["First Name", "Last Name", "Type", "Date", "Time", "Justified", "Reason"])
    
    for r in records:
        ws.append([r['first_name'], r['last_name'], r['type'], r['date'], r['time'], "Oui" if r['justified'] else "Non", r['reason']])
        
    excel_out = BytesIO()
    wb.save(excel_out)
    excel_out.seek(0)
    
    return send_file(excel_out, as_attachment=True, download_name='rapport.xlsx', mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')

# -- BACKUP & RESTORE --
@app.route('/api/backup', methods=['POST'])
@require_auth(['admin'])
def backup_db():
    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    backup_file = os.path.join(BACKUP_DIR, f'backup_{timestamp}.db')
    shutil.copy2(DB_PATH, backup_file)
    return jsonify({'message': f'تم النسخ الاحتياطي بنجاح: {backup_file}'})

@app.route('/api/restores', methods=['GET'])
@require_auth(['admin'])
def list_backups():
    files = [f for f in os.listdir(BACKUP_DIR) if f.endswith('.db')]
    return jsonify({'backups': files})

@app.route('/api/restore', methods=['POST'])
@require_auth(['admin'])
def restore_db():
    data = request.json
    filename = data.get('filename')
    backup_file = os.path.join(BACKUP_DIR, filename)
    if os.path.exists(backup_file):
        shutil.copy2(backup_file, DB_PATH)
        return jsonify({'message': 'تمت الاستعادة بنجاح'})
    return jsonify({'error': 'لا يوجد ملف بهذا الاسم'}), 404

if __name__ == '__main__':
    app.run(debug=True, port=5000)
