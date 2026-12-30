from flask import Blueprint, render_template, request, session, g, flash, redirect, url_for, jsonify, current_app
import sqlite3
import os
import uuid
from werkzeug.utils import secure_filename

# Get db helper locally to avoid circular dependencies
def get_db():
    if not hasattr(g, 'sqlite_db'):
        db_path = current_app.config['DATABASE']
        g.sqlite_db = sqlite3.connect(db_path)
        g.sqlite_db.row_factory = sqlite3.Row
    return g.sqlite_db

work_orders_bp = Blueprint('work_orders_bp', __name__, url_prefix='/work_orders')

VALID_WO_STATUSES = ['Open', 'In Progress', 'Completed', 'Closed']


@work_orders_bp.route('/')
def index():
    if not session.get('logged_in'):
        return redirect(url_for('admin_bp.login'))

    search_query = request.args.get('search', '').strip()
    status_filter = request.args.get('status', '').strip()
    db = get_db()

    query = '''
        SELECT w.*, c.name as customer_name,
          (SELECT COUNT(*) FROM work_order_tasks WHERE work_order_id = w.id) as task_total,
          (SELECT COUNT(*) FROM work_order_tasks WHERE work_order_id = w.id AND status = 'Complete') as task_complete,
          COALESCE((SELECT SUM(labor_time) FROM work_order_logs WHERE work_order_id = w.id), 0.0) as total_labor,
          COALESCE((SELECT SUM(tp.quantity) FROM task_parts tp JOIN work_order_tasks t ON tp.task_id = t.id WHERE t.work_order_id = w.id), 0) as parts_total
        FROM work_orders w
        LEFT JOIN customers c ON w.customer_id = c.id
        WHERE 1=1
    '''
    params = []

    if search_query:
        query += ' AND (w.title LIKE ? OR w.description LIKE ? OR c.name LIKE ?)'
        wildcard_search = f'%{search_query}%'
        params.extend([wildcard_search, wildcard_search, wildcard_search])

    if status_filter in VALID_WO_STATUSES:
        query += ' AND w.status = ?'
        params.append(status_filter)

    query += ' ORDER BY w.created_at DESC'

    cur = db.execute(query, params)
    work_orders = cur.fetchall()

    # Status counts for filter tabs
    cur_counts = db.execute('SELECT status, COUNT(*) as cnt FROM work_orders GROUP BY status')
    status_counts = {row['status']: row['cnt'] for row in cur_counts.fetchall()}
    total_wo_count = sum(status_counts.values())

    cur_cust = db.execute('SELECT id, name FROM customers ORDER BY name ASC')
    customers = cur_cust.fetchall()
    return render_template(
        'work_orders/index.html',
        work_orders=work_orders,
        customers=customers,
        search_query=search_query,
        status_filter=status_filter,
        status_counts=status_counts,
        total_wo_count=total_wo_count,
    )


@work_orders_bp.route('/create', methods=['POST'])
def create():
    if not session.get('logged_in'):
        return redirect(url_for('admin_bp.login'))

    title = (request.form.get('title') or '').strip()
    description = request.form.get('description')
    customer_id = request.form.get('customer_id')
    if not customer_id:
        customer_id = None

    if not title:
        flash('Title is required to create a work order.', 'error')
        return redirect(url_for('work_orders_bp.index'))

    db = get_db()
    db.execute('INSERT INTO work_orders (title, description, customer_id) VALUES (?, ?, ?)', [title, description, customer_id])
    db.commit()
    flash('Work order created successfully.', 'success')

    return redirect(url_for('work_orders_bp.index'))


@work_orders_bp.route('/<int:work_order_id>')
def view(work_order_id):
    if not session.get('logged_in'):
        return redirect(url_for('admin_bp.login'))

    db = get_db()
    cur = db.execute(
        'SELECT w.*, c.name as customer_name FROM work_orders w LEFT JOIN customers c ON w.customer_id = c.id WHERE w.id = ?',
        [work_order_id]
    )
    work_order = cur.fetchone()

    if not work_order:
        flash('Work order not found.', 'error')
        return redirect(url_for('work_orders_bp.index'))

    # Get Tasks
    cur = db.execute('SELECT * FROM work_order_tasks WHERE work_order_id = ? ORDER BY created_at ASC', [work_order_id])
    tasks = cur.fetchall()

    # Get parts (with live stock & location) and attachments for each task
    tasks_dict = [dict(t) for t in tasks]
    for task in tasks_dict:
        cur = db.execute('''
            SELECT tp.id, tp.part_id, tp.quantity, p.barcode, p.description, p.part_number,
                   p.location, p.stock_quantity, p.reorder_level, p.uom
            FROM task_parts tp
            JOIN parts p ON tp.part_id = p.id
            WHERE tp.task_id = ?
        ''', [task['id']])
        task['parts'] = cur.fetchall()

        cur = db.execute('SELECT * FROM work_order_attachments WHERE task_id = ?', [task['id']])
        task['attachments'] = cur.fetchall()

    # Aggregated parts summary across the entire work order
    cur = db.execute('''
        SELECT p.id as part_id, p.barcode, p.part_number, p.description, p.location, p.uom,
               p.stock_quantity, p.reorder_level, SUM(tp.quantity) as total_required
        FROM task_parts tp
        JOIN work_order_tasks t ON tp.task_id = t.id
        JOIN parts p ON tp.part_id = p.id
        WHERE t.work_order_id = ?
        GROUP BY p.id, p.barcode, p.part_number, p.description, p.location, p.uom, p.stock_quantity, p.reorder_level
        ORDER BY p.part_number ASC, p.description ASC
    ''', [work_order_id])
    wo_parts_summary = cur.fetchall()

    # Get Logs
    cur = db.execute('SELECT * FROM work_order_logs WHERE work_order_id = ? ORDER BY created_at DESC', [work_order_id])
    logs = cur.fetchall()

    total_labor = 0.0
    logs_dict = [dict(l) for l in logs]
    for log in logs_dict:
        if log.get('labor_time'):
            total_labor += log['labor_time']
        cur = db.execute('SELECT * FROM work_order_attachments WHERE log_id = ?', [log['id']])
        log['attachments'] = cur.fetchall()

    # Get general work order attachments
    cur = db.execute('SELECT * FROM work_order_attachments WHERE work_order_id = ? AND log_id IS NULL AND task_id IS NULL', [work_order_id])
    attachments = cur.fetchall()

    # Get all parts for shared datalist selection
    cur = db.execute('SELECT barcode, part_number, description, stock_quantity, location FROM parts ORDER BY part_number ASC, description ASC')
    all_parts = cur.fetchall()

    # Get customers for edit modal
    cur = db.execute('SELECT id, name FROM customers ORDER BY name ASC')
    customers = cur.fetchall()

    return render_template(
        'work_orders/view.html',
        work_order=work_order,
        tasks=tasks_dict,
        wo_parts_summary=wo_parts_summary,
        logs=logs_dict,
        attachments=attachments,
        total_labor=total_labor,
        all_parts=all_parts,
        customers=customers,
    )


@work_orders_bp.route('/<int:work_order_id>/edit', methods=['POST'])
def edit(work_order_id):
    if not session.get('logged_in'):
        return redirect(url_for('admin_bp.login'))

    title = (request.form.get('title') or '').strip()
    description = request.form.get('description')
    customer_id = request.form.get('customer_id') or None
    status = request.form.get('status')

    if not title:
        flash('Title is required.', 'error')
        return redirect(url_for('work_orders_bp.view', work_order_id=work_order_id))

    db = get_db()
    if status in VALID_WO_STATUSES:
        db.execute(
            'UPDATE work_orders SET title = ?, description = ?, customer_id = ?, status = ? WHERE id = ?',
            [title, description, customer_id, status, work_order_id]
        )
    else:
        db.execute(
            'UPDATE work_orders SET title = ?, description = ?, customer_id = ? WHERE id = ?',
            [title, description, customer_id, work_order_id]
        )
    db.commit()
    flash('Work order updated.', 'success')
    return redirect(url_for('work_orders_bp.view', work_order_id=work_order_id))


@work_orders_bp.route('/<int:work_order_id>/delete', methods=['POST'])
def delete(work_order_id):
    if not session.get('logged_in'):
        return redirect(url_for('admin_bp.login'))

    db = get_db()
    cur = db.execute('SELECT title FROM work_orders WHERE id = ?', [work_order_id])
    wo = cur.fetchone()
    if not wo:
        flash('Work order not found.', 'error')
        return redirect(url_for('work_orders_bp.index'))

    # Clean up attachment files on disk
    cur = db.execute('SELECT filepath FROM work_order_attachments WHERE work_order_id = ?', [work_order_id])
    for att in cur.fetchall():
        try:
            full_path = os.path.join(current_app.config['UPLOAD_FOLDER'], att['filepath'])
            if os.path.exists(full_path):
                os.remove(full_path)
        except OSError:
            pass

    # Explicitly delete child records in case foreign_keys pragma is off
    db.execute('DELETE FROM task_parts WHERE task_id IN (SELECT id FROM work_order_tasks WHERE work_order_id = ?)', [work_order_id])
    db.execute('DELETE FROM work_order_attachments WHERE work_order_id = ?', [work_order_id])
    db.execute('DELETE FROM work_order_tasks WHERE work_order_id = ?', [work_order_id])
    db.execute('DELETE FROM work_order_logs WHERE work_order_id = ?', [work_order_id])
    db.execute('DELETE FROM work_orders WHERE id = ?', [work_order_id])
    db.commit()

    flash(f"Work order '{wo['title']}' deleted.", 'success')
    return redirect(url_for('work_orders_bp.index'))


@work_orders_bp.route('/<int:work_order_id>/generate_pick_list', methods=['POST'])
def generate_pick_list(work_order_id):
    if not session.get('logged_in'):
        return redirect(url_for('admin_bp.login'))

    db = get_db()
    cur = db.execute('SELECT id, title FROM work_orders WHERE id = ?', [work_order_id])
    wo = cur.fetchone()
    if not wo:
        flash('Work order not found.', 'error')
        return redirect(url_for('work_orders_bp.index'))

    cur = db.execute('''
        SELECT tp.part_id, SUM(tp.quantity) as total_qty
        FROM task_parts tp
        JOIN work_order_tasks t ON tp.task_id = t.id
        WHERE t.work_order_id = ?
        GROUP BY tp.part_id
    ''', [work_order_id])
    required_parts = cur.fetchall()

    if not required_parts:
        flash('This work order has no parts assigned to tasks yet.', 'error')
        return redirect(url_for('work_orders_bp.view', work_order_id=work_order_id))

    base_name = f"WO #{wo['id']} - {wo['title']}"
    list_name = base_name
    suffix = 2
    while db.execute('SELECT 1 FROM lists WHERE name = ?', [list_name]).fetchone():
        list_name = f"{base_name} ({suffix})"
        suffix += 1

    cur = db.execute('INSERT INTO lists (name) VALUES (?)', [list_name])
    new_list_id = cur.lastrowid

    for row in required_parts:
        db.execute(
            'INSERT INTO list_items (list_id, part_id, quantity) VALUES (?, ?, ?)',
            [new_list_id, row['part_id'], row['total_qty']]
        )

    db.commit()
    session['active_list_id'] = new_list_id
    flash(f"Created pick list '{list_name}' with {len(required_parts)} part(s).", 'success')
    return redirect(url_for('core_bp.index'))


@work_orders_bp.route('/<int:work_order_id>/consume_parts', methods=['POST'])
def consume_parts(work_order_id):
    if not session.get('logged_in'):
        return redirect(url_for('admin_bp.login'))

    allow_short = request.form.get('allow_short') == 'on'
    db = get_db()
    cur = db.execute('SELECT id, title FROM work_orders WHERE id = ?', [work_order_id])
    wo = cur.fetchone()
    if not wo:
        flash('Work order not found.', 'error')
        return redirect(url_for('work_orders_bp.index'))

    cur = db.execute('''
        SELECT p.id as part_id, p.barcode, p.description, p.stock_quantity, SUM(tp.quantity) as total_qty
        FROM task_parts tp
        JOIN work_order_tasks t ON tp.task_id = t.id
        JOIN parts p ON tp.part_id = p.id
        WHERE t.work_order_id = ?
        GROUP BY p.id, p.barcode, p.description, p.stock_quantity
    ''', [work_order_id])
    required_parts = cur.fetchall()

    if not required_parts:
        flash('No parts assigned to this work order.', 'error')
        return redirect(url_for('work_orders_bp.view', work_order_id=work_order_id))

    shortages = []
    for item in required_parts:
        current_stock = item['stock_quantity'] or 0
        if current_stock < item['total_qty']:
            shortages.append(f"{item['barcode']} (need {item['total_qty']}, have {current_stock})")

    if shortages and not allow_short:
        flash('Insufficient stock for: ' + '; '.join(shortages) + '. Enable "Allow short stock" in the dialog to proceed anyway.', 'error')
        return redirect(url_for('work_orders_bp.view', work_order_id=work_order_id))

    summary_lines = []
    total_units = 0
    for item in required_parts:
        current_stock = item['stock_quantity'] or 0
        deduct = item['total_qty']
        new_stock = max(0, current_stock - deduct)
        db.execute('UPDATE parts SET stock_quantity = ? WHERE id = ?', [new_stock, item['part_id']])
        db.execute(
            'INSERT INTO audit_log (part_id, action, details) VALUES (?, ?, ?)',
            (item['part_id'], 'Work Order Consumed', f"Consumed {deduct} for WO #{wo['id']} ({wo['title']}); stock {current_stock} -> {new_stock}")
        )
        summary_lines.append(f"{deduct}x {item['barcode']}")
        total_units += deduct

    db.execute(
        'INSERT INTO work_order_logs (work_order_id, labor_time, description) VALUES (?, ?, ?)',
        [work_order_id, 0.0, f"Consumed parts from inventory: {', '.join(summary_lines)}"]
    )
    db.commit()
    flash(f"Deducted {total_units} unit(s) across {len(required_parts)} part(s) from inventory.", 'success')
    return redirect(url_for('work_orders_bp.view', work_order_id=work_order_id))


@work_orders_bp.route('/<int:work_order_id>/update_status', methods=['POST'])
def update_status(work_order_id):
    if not session.get('logged_in'):
        return redirect(url_for('admin_bp.login'))

    status = request.form.get('status')
    if status not in VALID_WO_STATUSES:
        flash('Invalid status.', 'error')
        return redirect(url_for('work_orders_bp.view', work_order_id=work_order_id))

    db = get_db()
    db.execute('UPDATE work_orders SET status = ? WHERE id = ?', [status, work_order_id])
    db.commit()
    flash('Work order status updated.', 'success')

    return redirect(url_for('work_orders_bp.view', work_order_id=work_order_id))


@work_orders_bp.route('/<int:work_order_id>/add_task', methods=['POST'])
def add_task(work_order_id):
    if not session.get('logged_in'):
        return redirect(url_for('admin_bp.login'))

    description = (request.form.get('description') or '').strip()

    if not description:
        flash('Task description is required.', 'error')
        return redirect(url_for('work_orders_bp.view', work_order_id=work_order_id))

    db = get_db()
    db.execute('INSERT INTO work_order_tasks (work_order_id, description) VALUES (?, ?)', [work_order_id, description])
    db.commit()
    flash('Task added successfully.', 'success')

    return redirect(url_for('work_orders_bp.view', work_order_id=work_order_id))


@work_orders_bp.route('/<int:work_order_id>/update_task/<int:task_id>', methods=['POST'])
def update_task_status(work_order_id, task_id):
    if not session.get('logged_in'):
        return redirect(url_for('admin_bp.login'))

    status = request.form.get('status')
    if status not in ['TBD', 'In Progress', 'Complete']:
        flash('Invalid task status.', 'error')
        return redirect(url_for('work_orders_bp.view', work_order_id=work_order_id))

    db = get_db()
    db.execute('UPDATE work_order_tasks SET status = ? WHERE id = ? AND work_order_id = ?', [status, task_id, work_order_id])
    db.commit()
    flash('Task status updated.', 'success')

    return redirect(url_for('work_orders_bp.view', work_order_id=work_order_id))


@work_orders_bp.route('/<int:work_order_id>/task/<int:task_id>/add_part', methods=['POST'])
def add_task_part(work_order_id, task_id):
    if not session.get('logged_in'):
        return redirect(url_for('admin_bp.login'))

    barcode = (request.form.get('barcode') or '').strip()
    quantity = request.form.get('quantity', 1, type=int)

    if not barcode:
        flash('Part barcode is required.', 'error')
        return redirect(url_for('work_orders_bp.view', work_order_id=work_order_id))

    db = get_db()
    cur = db.execute('SELECT id FROM parts WHERE barcode = ?', [barcode])
    part = cur.fetchone()
    if not part:
        cur = db.execute('SELECT id FROM parts WHERE part_number = ? LIMIT 1', [barcode])
        part = cur.fetchone()

    if not part:
        flash('Part not found.', 'error')
        return redirect(url_for('work_orders_bp.view', work_order_id=work_order_id))

    db.execute('INSERT INTO task_parts (task_id, part_id, quantity) VALUES (?, ?, ?)', [task_id, part['id'], quantity])
    db.commit()
    flash('Part added to task.', 'success')

    return redirect(url_for('work_orders_bp.view', work_order_id=work_order_id))


@work_orders_bp.route('/<int:work_order_id>/add_log', methods=['POST'])
def add_log(work_order_id):
    if not session.get('logged_in'):
        return redirect(url_for('admin_bp.login'))

    labor_time = request.form.get('labor_time', 0.0, type=float)
    description = (request.form.get('description') or '').strip()

    if not description:
        flash('Log description is required.', 'error')
        return redirect(url_for('work_orders_bp.view', work_order_id=work_order_id))

    db = get_db()
    db.execute('INSERT INTO work_order_logs (work_order_id, labor_time, description) VALUES (?, ?, ?)', [work_order_id, labor_time, description])
    db.commit()
    flash('Log entry added.', 'success')

    return redirect(url_for('work_orders_bp.view', work_order_id=work_order_id))


def _handle_upload(file):
    if file and file.filename:
        filename = secure_filename(file.filename)
        unique_filename = f"{uuid.uuid4().hex}_{filename}"
        os.makedirs(current_app.config['UPLOAD_FOLDER'], exist_ok=True)
        filepath = os.path.join(current_app.config['UPLOAD_FOLDER'], unique_filename)
        file.save(filepath)
        return unique_filename, filepath
    return None, None


@work_orders_bp.route('/<int:work_order_id>/upload', methods=['POST'])
def upload_attachment(work_order_id):
    if not session.get('logged_in'):
        return redirect(url_for('admin_bp.login'))

    log_id = request.form.get('log_id')
    task_id = request.form.get('task_id')
    file = request.files.get('file')

    filename, filepath = _handle_upload(file)

    if not filename:
        flash('No valid file selected.', 'error')
        return redirect(url_for('work_orders_bp.view', work_order_id=work_order_id))

    db = get_db()
    db.execute(
        'INSERT INTO work_order_attachments (work_order_id, log_id, task_id, filename, filepath) VALUES (?, ?, ?, ?, ?)',
        [work_order_id, log_id if log_id else None, task_id if task_id else None, file.filename, filename]
    )
    db.commit()
    flash('Attachment uploaded successfully.', 'success')

    return redirect(url_for('work_orders_bp.view', work_order_id=work_order_id))


@work_orders_bp.route('/<int:work_order_id>/delete_attachment/<int:attachment_id>', methods=['POST'])
def delete_attachment(work_order_id, attachment_id):
    if not session.get('logged_in'):
        return redirect(url_for('admin_bp.login'))

    db = get_db()
    cur = db.execute(
        'SELECT filepath FROM work_order_attachments WHERE id = ? AND work_order_id = ?',
        [attachment_id, work_order_id]
    )
    att = cur.fetchone()
    if att:
        try:
            full_path = os.path.join(current_app.config['UPLOAD_FOLDER'], att['filepath'])
            if os.path.exists(full_path):
                os.remove(full_path)
        except OSError:
            pass
        db.execute('DELETE FROM work_order_attachments WHERE id = ?', [attachment_id])
        db.commit()
        flash('Attachment deleted.', 'success')
    else:
        flash('Attachment not found.', 'error')

    return redirect(url_for('work_orders_bp.view', work_order_id=work_order_id))


@work_orders_bp.route('/<int:work_order_id>/delete_task/<int:task_id>', methods=['POST'])
def delete_task(work_order_id, task_id):
    if not session.get('logged_in'):
        return redirect(url_for('admin_bp.login'))

    db = get_db()
    db.execute('DELETE FROM task_parts WHERE task_id = ?', [task_id])
    db.execute('DELETE FROM work_order_attachments WHERE task_id = ?', [task_id])
    db.execute('DELETE FROM work_order_tasks WHERE id = ? AND work_order_id = ?', [task_id, work_order_id])
    db.commit()
    flash('Task deleted.', 'success')

    return redirect(url_for('work_orders_bp.view', work_order_id=work_order_id))


@work_orders_bp.route('/<int:work_order_id>/delete_task_part/<int:task_part_id>', methods=['POST'])
def delete_task_part(work_order_id, task_part_id):
    if not session.get('logged_in'):
        return redirect(url_for('admin_bp.login'))

    db = get_db()
    db.execute('DELETE FROM task_parts WHERE id = ?', [task_part_id])
    db.commit()
    flash('Part removed from task.', 'success')

    return redirect(url_for('work_orders_bp.view', work_order_id=work_order_id))


@work_orders_bp.route('/<int:work_order_id>/delete_log/<int:log_id>', methods=['POST'])
def delete_log(work_order_id, log_id):
    if not session.get('logged_in'):
        return redirect(url_for('admin_bp.login'))

    db = get_db()
    db.execute('DELETE FROM work_order_attachments WHERE log_id = ?', [log_id])
    db.execute('DELETE FROM work_order_logs WHERE id = ? AND work_order_id = ?', [log_id, work_order_id])
    db.commit()
    flash('Log entry deleted.', 'success')

    return redirect(url_for('work_orders_bp.view', work_order_id=work_order_id))

