# Mile Marker: 2025-09-16 - Extracted admin routes to admin_bp blueprint.

from flask import Blueprint, render_template, request, session, g, flash, redirect, url_for, send_from_directory, Response, jsonify
from flask import current_app as app
from werkzeug.utils import secure_filename
import sqlite3
import os
import csv
import io

# Utility functions imported or defined here as needed
# Using app.config logic here isn't strictly necessary for blueprints definition, but when called
# app context is active
def get_db():
    if not hasattr(g, 'sqlite_db'):
        db_path = app.config['DATABASE']
        g.sqlite_db = sqlite3.connect(db_path)
        g.sqlite_db.row_factory = sqlite3.Row
    return g.sqlite_db

ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'gif', 'pdf', 'zip', 'rar', '7z', 'cad', 'dxf'}

def allowed_file(filename):
    return '.' in filename and \
           filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS

admin_bp = Blueprint('admin_bp', __name__)


def _get_uploaded_files():
    """Collect uploaded files from either 'attachments' or 'files' form field."""
    files = []
    if 'attachments' in request.files:
        files.extend(request.files.getlist('attachments'))
    if 'files' in request.files:
        files.extend(request.files.getlist('files'))
    return [f for f in files if f and f.filename]


def _save_part_attachments(db, part_id, files):
    """Save uploaded attachments for a part, generating gallery thumbnails for images."""
    if not files:
        return
    os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)
    os.makedirs(app.config['THUMBNAIL_FOLDER'], exist_ok=True)
    from part_lister.app import create_thumbnail
    for file in files:
        if file and allowed_file(file.filename):
            filename = secure_filename(file.filename)
            if not filename:
                continue
            filepath = os.path.join(app.config['UPLOAD_FOLDER'], filename)
            file.save(filepath)

            if filename.lower().endswith(('.png', '.jpg', '.jpeg', '.gif')):
                thumb_filename = f"thumb_gallery_{filename}"
                thumb_path = os.path.join(app.config['THUMBNAIL_FOLDER'], thumb_filename)
                create_thumbnail(filepath, thumb_path)

            db.execute('INSERT INTO attachments (part_id, filename, filepath) VALUES (?, ?, ?)',
                       [part_id, filename, filename])
            db.execute('INSERT INTO audit_log (part_id, action, details) VALUES (?, ?, ?)',
                       (part_id, 'Attachment Added', f"Added file: {filename}"))


@admin_bp.route('/login', methods=['GET', 'POST'])
def login():
    error = None
    if request.method == 'POST':
        # ADMIN_PASSWORD needs to be accessed, assuming it's admin. Better to put in app config or local
        if request.form['password'] == app.config['ADMIN_PASSWORD']:
            session['logged_in'] = True
            flash('You were logged in')
            return redirect(url_for('admin_bp.admin'))
        else:
            error = 'Invalid password'
    return render_template('login.html', error=error)

@admin_bp.route('/logout')
def logout():
    session.pop('logged_in', None)
    flash('You were logged out')
    return redirect(url_for('core_bp.index'))

ADMIN_SORT_MAP = {
    'id_desc': 'p.id DESC',
    'barcode_asc': 'p.barcode ASC',
    'description_asc': 'p.description ASC',
    'part_number_asc': 'p.part_number ASC',
    'stock_asc': 'p.stock_quantity ASC',
    'stock_desc': 'p.stock_quantity DESC',
    'location_asc': 'p.location ASC',
}

@admin_bp.route('/admin')
def admin():
    if not session.get('logged_in'):
        return redirect(url_for('admin_bp.login'))

    search_query = request.args.get('search', '').strip()
    category_filter = request.args.get('category', '').strip()
    part_type_filter = request.args.get('part_type', '').strip()
    location_filter = request.args.get('location', '').strip()
    low_stock_filter = request.args.get('low_stock', '').strip()
    sort_by = request.args.get('sort', 'id_desc').strip()
    if sort_by not in ADMIN_SORT_MAP:
        sort_by = 'id_desc'

    page = max(1, request.args.get('page', 1, type=int))
    per_page = 50
    offset = (page - 1) * per_page

    db = get_db()

    # Build filtered WHERE clause
    where_clauses = ['1=1']
    params = []

    if search_query:
        where_clauses.append('(p.barcode LIKE ? OR p.description LIKE ? OR p.part_number LIKE ? OR p.location LIKE ?)')
        wildcard_search = f'%{search_query}%'
        params.extend([wildcard_search, wildcard_search, wildcard_search, wildcard_search])

    if category_filter:
        where_clauses.append('p.category = ?')
        params.append(category_filter)

    if part_type_filter:
        where_clauses.append('p.part_type = ?')
        params.append(part_type_filter)

    if location_filter:
        where_clauses.append('p.location = ?')
        params.append(location_filter)

    if low_stock_filter:
        where_clauses.append('p.reorder_level > 0 AND p.stock_quantity <= p.reorder_level')

    where_sql = ' AND '.join(where_clauses)

    cur = db.execute(f'SELECT COUNT(*) as cnt FROM parts p WHERE {where_sql}', params)
    filtered_count = cur.fetchone()['cnt']
    total_pages = max(1, (filtered_count + per_page - 1) // per_page)
    if page > total_pages:
        page = total_pages
        offset = (page - 1) * per_page

    order_sql = ADMIN_SORT_MAP[sort_by]
    cur = db.execute(f'''
        SELECT p.*, c.name as customer_name,
               (SELECT COUNT(*) FROM attachments a WHERE a.part_id = p.id) as attachment_count
        FROM parts p
        LEFT JOIN customers c ON p.customer_id = c.id
        WHERE {where_sql}
        ORDER BY {order_sql}
        LIMIT ? OFFSET ?
    ''', params + [per_page, offset])
    parts = cur.fetchall()

    # Filter dropdown values
    cur = db.execute('SELECT DISTINCT category FROM parts WHERE category IS NOT NULL AND category != "" ORDER BY category')
    categories = [row['category'] for row in cur.fetchall()]

    cur = db.execute('SELECT DISTINCT location FROM parts WHERE location IS NOT NULL AND location != "" ORDER BY location')
    locations = [row['location'] for row in cur.fetchall()]

    cur = db.execute('SELECT DISTINCT part_type FROM parts WHERE part_type IS NOT NULL AND part_type != "" ORDER BY part_type')
    part_types = [row['part_type'] for row in cur.fetchall()]

    cur = db.execute('SELECT id, name FROM customers ORDER BY name ASC')
    customers = cur.fetchall()

    # Dashboard KPI counts
    total_parts_count = db.execute('SELECT COUNT(*) as cnt FROM parts').fetchone()['cnt']
    low_stock_count = db.execute('SELECT COUNT(*) as cnt FROM parts WHERE reorder_level > 0 AND stock_quantity <= reorder_level').fetchone()['cnt']
    open_wo_count = db.execute("SELECT COUNT(*) as cnt FROM work_orders WHERE status IN ('Open', 'In Progress')").fetchone()['cnt']
    customers_count = len(customers)

    return render_template(
        'admin.html',
        parts=parts,
        search_query=search_query,
        categories=categories,
        current_category=category_filter,
        locations=locations,
        current_location=location_filter,
        part_types=part_types,
        current_part_type=part_type_filter,
        low_stock_filter=low_stock_filter,
        sort_by=sort_by,
        page=page,
        total_pages=total_pages,
        filtered_count=filtered_count,
        customers=customers,
        total_parts_count=total_parts_count,
        low_stock_count=low_stock_count,
        open_wo_count=open_wo_count,
        customers_count=customers_count,
    )


@admin_bp.route('/add_part_form')
def add_part_form():
    if not session.get('logged_in'):
        return redirect(url_for('admin_bp.login'))

    db = get_db()
    cur = db.execute('SELECT id, name FROM customers ORDER BY name ASC')
    customers = cur.fetchall()

    return render_template('add_part.html', customers=customers)

@admin_bp.route('/add_part', methods=['POST'])
def add_part():
    if not session.get('logged_in'):
        return redirect(url_for('admin_bp.login'))

    barcode = request.form['barcode']
    description = request.form['description']
    part_number = request.form.get('part_number', '')
    uom = request.form.get('uom', '')
    supplier_name = request.form.get('supplier_name', '')
    category = request.form.get('category', '')
    location = request.form.get('location', '')
    part_type = request.form.get('part_type', 'Purchased')
    customer_id = request.form.get('customer_id')
    if not customer_id:
        customer_id = None

    try:
        stock_quantity = int(request.form.get('stock_quantity', 0) or 0)
        reorder_level = int(request.form.get('reorder_level', 0) or 0)
    except ValueError:
        flash('Stock and Reorder quantities must be numbers.', 'error')
        return redirect(url_for('admin_bp.admin'))

    notes = request.form.get('notes', '')

    db = get_db()
    try:
        cur = db.execute('''
            INSERT INTO parts (barcode, description, part_number, uom, supplier_name, category, location, stock_quantity, reorder_level, part_type, customer_id, notes)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', [barcode, description, part_number, uom, supplier_name, category, location, stock_quantity, reorder_level, part_type, customer_id, notes])

        part_id = cur.lastrowid

        # Log creation
        db.execute('INSERT INTO audit_log (part_id, action, details) VALUES (?, ?, ?)',
                   (part_id, 'Created', f"Part created with barcode: {barcode}"))

        # Handle file uploads (supports both 'attachments' and 'files' field names)
        _save_part_attachments(db, part_id, _get_uploaded_files())

        db.commit()
        flash('New part was successfully added', 'success')
    except sqlite3.IntegrityError:
        flash('Error: Barcode already exists', 'error')

    return redirect(url_for('admin_bp.admin'))

@admin_bp.route('/edit_part/<int:part_id>', methods=['GET', 'POST'])
def edit_part(part_id):
    if not session.get('logged_in'):
        return redirect(url_for('admin_bp.login'))

    db = get_db()

    if request.method == 'POST':
        barcode = request.form['barcode']
        description = request.form['description']
        part_number = request.form.get('part_number', '')
        uom = request.form.get('uom', '')
        supplier_name = request.form.get('supplier_name', '')
        category = request.form.get('category', '')
        location = request.form.get('location', '')
        part_type = request.form.get('part_type', 'Purchased')
        notes = request.form.get('notes', '')
        customer_id = request.form.get('customer_id')
        if not customer_id:
            customer_id = None

        try:
            stock_quantity = int(request.form.get('stock_quantity', 0) or 0)
            reorder_level = int(request.form.get('reorder_level', 0) or 0)
        except ValueError:
            flash('Stock and Reorder quantities must be numbers.', 'error')
            return redirect(url_for('admin_bp.edit_part', part_id=part_id))

        try:
            # Get old values for logging
            cur = db.execute('SELECT * FROM parts WHERE id = ?', (part_id,))
            old_part = cur.fetchone()
            if old_part is None:
                flash('Part not found', 'error')
                return redirect(url_for('admin_bp.admin'))

            changes = []
            if old_part['stock_quantity'] != stock_quantity:
                changes.append(f"Stock changed from {old_part['stock_quantity']} to {stock_quantity}")
            if old_part['part_type'] != part_type:
                changes.append(f"Part type changed from '{old_part['part_type']}' to '{part_type}'")
            if old_part['location'] != location:
                changes.append(f"Location changed from '{old_part['location']}' to '{location}'")

            db.execute('''
                UPDATE parts
                SET barcode=?, description=?, part_number=?, uom=?, supplier_name=?, category=?, location=?, stock_quantity=?, reorder_level=?, part_type=?, customer_id=?, notes=?
                WHERE id=?
            ''', [barcode, description, part_number, uom, supplier_name, category, location, stock_quantity, reorder_level, part_type, customer_id, notes, part_id])

            if changes:
                db.execute('INSERT INTO audit_log (part_id, action, details) VALUES (?, ?, ?)',
                          (part_id, 'Updated', "; ".join(changes)))

            # Handle new file uploads during edit
            _save_part_attachments(db, part_id, _get_uploaded_files())

            db.commit()
            flash('Part successfully updated', 'success')
            return redirect(url_for('admin_bp.admin'))
        except sqlite3.IntegrityError:
            flash('Error: Barcode already exists', 'error')

    cur = db.execute('''SELECT p.*, c.name as customer_name FROM parts p LEFT JOIN customers c ON p.customer_id = c.id WHERE p.id = ?''', [part_id])
    part = cur.fetchone()

    if part is None:
        flash('Part not found')
        return redirect(url_for('admin_bp.admin'))

    cur = db.execute('SELECT * FROM attachments WHERE part_id = ?', [part_id])
    attachments = cur.fetchall()

    cur = db.execute('''
        SELECT bc.id, bc.child_part_id, p.barcode, p.description, p.part_number, bc.quantity_required
        FROM bom_components bc
        JOIN parts p ON bc.child_part_id = p.id
        WHERE bc.parent_part_id = ?
    ''', [part_id])
    bom_components = cur.fetchall()

    cur = db.execute('SELECT barcode, description FROM parts ORDER BY description')
    all_parts = cur.fetchall()

    cur = db.execute('SELECT id, name FROM customers ORDER BY name ASC')
    customers = cur.fetchall()

    return render_template('edit_part.html', part=part, attachments=attachments, bom_components=bom_components, all_parts=all_parts, customers=customers)

@admin_bp.route('/part/<int:part_id>')
def part_view(part_id):
    db = get_db()
    cur = db.execute('''SELECT p.*, c.name as customer_name FROM parts p LEFT JOIN customers c ON p.customer_id = c.id WHERE p.id = ?''', [part_id])
    part = cur.fetchone()

    if part is None:
        flash('Part not found', 'error')
        return redirect(url_for('admin_bp.admin'))

    cur = db.execute('SELECT * FROM attachments WHERE part_id = ?', [part_id])
    attachments = cur.fetchall()

    images = []
    other_files = []
    for attachment in attachments:
        filename = attachment['filename'].lower()
        if filename.endswith(('.png', '.jpg', '.jpeg', '.gif')):
            images.append(attachment)
        else:
            other_files.append(attachment)

    cur = db.execute('SELECT * FROM audit_log WHERE part_id = ? ORDER BY timestamp DESC', (part_id,))
    audit_logs = cur.fetchall()

    cur = db.execute('''
        SELECT bc.id, bc.child_part_id, p.barcode, p.description, p.part_number, bc.quantity_required
        FROM bom_components bc
        JOIN parts p ON bc.child_part_id = p.id
        WHERE bc.parent_part_id = ?
    ''', [part_id])
    bom_components = cur.fetchall()

    origin = request.args.get('origin', 'index')

    return render_template('part_view.html', part=part, images=images, other_files=other_files, origin=origin, audit_logs=audit_logs, bom_components=bom_components)

@admin_bp.route('/set_thumbnail/<int:part_id>/<int:attachment_id>')
def set_thumbnail(part_id, attachment_id):
    if not session.get('logged_in'):
        return redirect(url_for('admin_bp.login'))

    db = get_db()
    cur = db.execute('SELECT filename FROM attachments WHERE id = ? AND part_id = ?', [attachment_id, part_id])
    attachment = cur.fetchone()

    if attachment:
        original_filename = attachment['filename']
        # Don't try to thumbnail CAD files
        if not original_filename.lower().endswith(('.png', '.jpg', '.jpeg', '.gif')):
            flash('Only image files can be set as thumbnails.')
            return redirect(url_for('admin_bp.edit_part', part_id=part_id))

        _delete_part_thumbnail_file(part_id)

        thumb_filename = f"thumb_{part_id}_{original_filename}"
        original_path = os.path.join(app.config['UPLOAD_FOLDER'], original_filename)
        thumb_path = os.path.join(app.config['THUMBNAIL_FOLDER'], thumb_filename)

        from part_lister.app import create_thumbnail
        if create_thumbnail(original_path, thumb_path):
            db.execute('UPDATE parts SET thumbnail = ? WHERE id = ?', [thumb_filename, part_id])
            db.commit()
            flash('Thumbnail set successfully.')
        else:
            flash('Failed to create thumbnail. Ensure the file is a valid image.')
    else:
        flash('Attachment not found.')

    return redirect(url_for('admin_bp.edit_part', part_id=part_id))

@admin_bp.route('/clear_thumbnail/<int:part_id>')
def clear_thumbnail(part_id):
    if not session.get('logged_in'):
        return redirect(url_for('admin_bp.login'))

    _delete_part_thumbnail_file(part_id)

    db = get_db()
    db.execute('UPDATE parts SET thumbnail = NULL WHERE id = ?', [part_id])
    db.commit()
    flash('Thumbnail cleared.')
    return redirect(url_for('admin_bp.edit_part', part_id=part_id))

@admin_bp.route('/delete_attachment/<int:attachment_id>')
def delete_attachment(attachment_id):
    if not session.get('logged_in'):
        return redirect(url_for('admin_bp.login'))

    db = get_db()
    cur = db.execute('SELECT part_id, filename FROM attachments WHERE id = ?', [attachment_id])
    attachment = cur.fetchone()

    if attachment:
        part_id = attachment['part_id']
        filename = attachment['filename']

        # Check if this file is the thumbnail.
        cur = db.execute('SELECT thumbnail FROM parts WHERE id = ?', [part_id])
        part = cur.fetchone()

        if part and part['thumbnail'] and filename in part['thumbnail']:
             flash('Cannot delete this attachment because it is currently used as the thumbnail. Please clear the thumbnail first.')
             return redirect(url_for('admin_bp.edit_part', part_id=part_id))

        try:
            os.remove(os.path.join(app.config['UPLOAD_FOLDER'], filename))
        except OSError as e:
             # File might already be gone, or we might not have permission. Log it but continue.
             print(f"Error removing file {filename}: {e}")

        db.execute('DELETE FROM attachments WHERE id = ?', [attachment_id])
        db.execute('INSERT INTO audit_log (part_id, action, details) VALUES (?, ?, ?)',
                   (part_id, 'Attachment Removed', f"Removed file: {filename}"))
        db.commit()
        flash('Attachment deleted.')
        return redirect(url_for('admin_bp.edit_part', part_id=part_id))
    else:
        flash('Attachment not found.')
        return redirect(url_for('admin_bp.admin'))

@admin_bp.route('/apply_thumbnail/<filename>')
def apply_thumbnail(filename):
    if not session.get('logged_in'):
        return redirect(url_for('admin_bp.login'))

    part_ids_str = request.args.get('part_ids', '')
    if not part_ids_str:
        flash("No parts selected.")
        return redirect(url_for('admin_bp.admin'))

    part_ids = [int(pid) for pid in part_ids_str.split(',') if pid]

    db = get_db()
    success_count = 0
    from part_lister.app import create_thumbnail
    for part_id in part_ids:
        # 1. Delete existing thumbnail file if it exists
        _delete_part_thumbnail_file(part_id)

        # 2. Create new thumbnail
        thumb_filename = f"thumb_{part_id}_{filename}"
        original_path = os.path.join(app.config['UPLOAD_FOLDER'], filename)
        thumb_path = os.path.join(app.config['THUMBNAIL_FOLDER'], thumb_filename)

        if create_thumbnail(original_path, thumb_path):
             # 3. Update database
             db.execute('UPDATE parts SET thumbnail = ? WHERE id = ?', [thumb_filename, part_id])

             # 4. Check if the image is already an attachment for this part
             cur = db.execute('SELECT id FROM attachments WHERE part_id = ? AND filename = ?', [part_id, filename])
             if not cur.fetchone():
                 # 5. Add as attachment
                 db.execute('INSERT INTO attachments (part_id, filename, filepath) VALUES (?, ?, ?)',
                            [part_id, filename, filename])
                 db.execute('INSERT INTO audit_log (part_id, action, details) VALUES (?, ?, ?)',
                            (part_id, 'Attachment Added', f"Added file from gallery: {filename}"))

             success_count += 1

    db.commit()

    if success_count > 0:
        flash(f'Thumbnail applied to {success_count} part(s).')
    else:
        flash('Failed to apply thumbnail.')

    if len(part_ids) == 1:
        return redirect(url_for('admin_bp.edit_part', part_id=part_ids[0]))
    return redirect(url_for('admin_bp.admin'))

@admin_bp.route('/select_thumbnail')
def select_thumbnail():
    if not session.get('logged_in'):
        return redirect(url_for('admin_bp.login'))

    part_ids = request.args.get('part_ids')
    if not part_ids:
        flash("No parts specified.")
        return redirect(url_for('admin_bp.admin'))

    db = get_db()
    cur = db.execute('''
        SELECT id, filename FROM attachments
        WHERE filename LIKE '%.jpg' OR filename LIKE '%.jpeg' OR filename LIKE '%.png' OR filename LIKE '%.gif'
        ORDER BY id DESC
    ''')
    images = cur.fetchall()
    return render_template('select_thumbnail.html', images=images, part_ids=part_ids)

def _delete_part_thumbnail_file(part_id):
    """Helper function to delete the actual thumbnail file for a given part ID."""
    db = get_db()
    cur = db.execute('SELECT thumbnail FROM parts WHERE id = ?', [part_id])
    part = cur.fetchone()
    if part and part['thumbnail']:
        thumb_path = os.path.join(app.config['THUMBNAIL_FOLDER'], part['thumbnail'])
        try:
            if os.path.exists(thumb_path):
                os.remove(thumb_path)
        except OSError as e:
            print(f"Error removing thumbnail file {part['thumbnail']}: {e}")

@admin_bp.route('/bulk_edit', methods=['POST'])
def bulk_edit():
    if not session.get('logged_in'):
        return redirect(url_for('admin_bp.login'))

    action = request.form.get('bulk_action') or request.form.get('action')
    selected_parts = request.form.getlist('part_ids') or request.form.getlist('selected_parts')

    if not selected_parts:
        flash('No parts selected.', 'error')
        return redirect(url_for('admin_bp.admin'))

    if action == 'delete':
        db = get_db()
        for part_id in selected_parts:
            _delete_part_thumbnail_file(part_id)
            db.execute('DELETE FROM parts WHERE id = ?', [part_id])
        db.commit()
        flash(f'Successfully deleted {len(selected_parts)} part(s).', 'success')

    elif action == 'set_thumbnail':
        part_ids_str = ','.join(selected_parts)
        return redirect(url_for('admin_bp.select_thumbnail', part_ids=part_ids_str))
    else:
        flash('Please select a bulk action.', 'error')

    return redirect(url_for('admin_bp.admin'))

@admin_bp.route('/delete_part/<int:part_id>')
def delete_part(part_id):
    if not session.get('logged_in'):
        return redirect(url_for('admin_bp.login'))

    _delete_part_thumbnail_file(part_id)

    db = get_db()
    db.execute('DELETE FROM parts WHERE id = ?', [part_id])
    db.commit()
    flash('Part deleted', 'success')
    return redirect(url_for('admin_bp.admin'))

@admin_bp.route('/export_parts')
def export_parts():
    if not session.get('logged_in'):
        return redirect(url_for('admin_bp.login'))

    db = get_db()
    search_query = request.args.get('search', '').strip()
    category_filter = request.args.get('category', '').strip()
    part_type_filter = request.args.get('part_type', '').strip()
    location_filter = request.args.get('location', '').strip()
    low_stock_filter = request.args.get('low_stock', '').strip()

    query = 'SELECT barcode, description, part_number, uom, supplier_name, category, location, stock_quantity, reorder_level, notes FROM parts WHERE 1=1'
    params = []

    if search_query:
        query += ' AND (barcode LIKE ? OR description LIKE ? OR part_number LIKE ? OR location LIKE ?)'
        wildcard_search = f'%{search_query}%'
        params.extend([wildcard_search, wildcard_search, wildcard_search, wildcard_search])
    if category_filter:
        query += ' AND category = ?'
        params.append(category_filter)
    if part_type_filter:
        query += ' AND part_type = ?'
        params.append(part_type_filter)
    if location_filter:
        query += ' AND location = ?'
        params.append(location_filter)
    if low_stock_filter:
        query += ' AND reorder_level > 0 AND stock_quantity <= reorder_level'

    cur = db.execute(query, params)
    parts = cur.fetchall()

    # Create a string buffer to write CSV data
    si = io.StringIO()
    cw = csv.writer(si)
    # Write headers
    cw.writerow(['Barcode', 'Description', 'Part Number', 'UOM', 'Supplier', 'Category', 'Location', 'Stock Qty', 'Reorder Level', 'Notes'])

    for p in parts:
        cw.writerow([
            p['barcode'], p['description'], p['part_number'], p['uom'],
            p['supplier_name'], p['category'], p['location'],
            p['stock_quantity'], p['reorder_level'], p['notes']
        ])

    output = si.getvalue()
    si.close()

    return Response(
        output,
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment;filename=parts_export.csv"}
    )


@admin_bp.route('/import_parts_form')
def import_parts_form():
    if not session.get('logged_in'):
        return redirect(url_for('admin_bp.login'))

    return render_template('import_parts.html')

@admin_bp.route('/import_parts', methods=['POST'])
def import_parts():
    if not session.get('logged_in'):
        return redirect(url_for('admin_bp.login'))

    if 'file' not in request.files:
        flash('No file part')
        return redirect(url_for('admin_bp.admin'))
    file = request.files['file']
    if file.filename == '':
        flash('No selected file')
        return redirect(url_for('admin_bp.admin'))

    if file and file.filename.endswith('.csv'):
        stream = io.StringIO(file.stream.read().decode("UTF8"), newline=None)
        csv_input = csv.reader(stream)

        headers = next(csv_input, None)
        header_map = {name.lower().strip(): idx for idx, name in enumerate(headers)} if headers else {}
        if 'barcode' not in header_map:
            flash('Invalid CSV format. Must include a "Barcode" column header.', 'error')
            return redirect(url_for('admin_bp.admin'))

        db = get_db()
        success_count = 0
        error_count = 0

        for row in csv_input:
            try:
                # Helper to safely get value by column name or default
                def get_val(col_name, default=''):
                    idx = header_map.get(col_name.lower())
                    return row[idx] if idx is not None and idx < len(row) else default

                barcode = get_val('barcode')
                if not barcode:
                    error_count += 1
                    continue

                description = get_val('description', 'Imported Part')
                part_number = get_val('part number', '') or get_val('part_number', '')
                uom = get_val('uom', '')
                supplier_name = get_val('supplier', '') or get_val('supplier name', '') or get_val('supplier_name', '')
                category = get_val('category', '')
                location = get_val('location', '')

                try:
                    stock_qty = int(get_val('stock qty', 0) or get_val('stock_quantity', 0) or 0)
                except ValueError:
                    stock_qty = 0

                try:
                    reorder_lvl = int(get_val('reorder level', 0) or get_val('reorder_level', 0) or 0)
                except ValueError:
                    reorder_lvl = 0

                notes = get_val('notes', '')

                db.execute('''
                    INSERT INTO parts (barcode, description, part_number, uom, supplier_name, category, location, stock_quantity, reorder_level, notes)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ''', [barcode, description, part_number, uom, supplier_name, category, location, stock_qty, reorder_lvl, notes])
                success_count += 1
            except sqlite3.IntegrityError:
                # Skip existing barcodes
                error_count += 1
            except Exception as e:
                print(f"Error importing row: {e}")
                error_count += 1

        db.commit()
        flash(f'Successfully imported {success_count} parts. Skipped {error_count} parts (duplicates or missing data).')
    else:
        flash('Invalid file type. Please upload a CSV.')

    return redirect(url_for('admin_bp.admin'))

@admin_bp.route('/gallery', methods=['GET', 'POST'])
def gallery():
    if not session.get('logged_in'):
        return redirect(url_for('admin_bp.login'))

    db = get_db()
    from part_lister.app import create_thumbnail

    if request.method == 'POST':
        if 'files' not in request.files:
            flash('No file part')
            return redirect(request.url)
        files = request.files.getlist('files')
        for file in files:
            if file.filename == '':
                continue
            if file and allowed_file(file.filename):
                filename = secure_filename(file.filename)
                filepath = os.path.join(app.config['UPLOAD_FOLDER'], filename)
                file.save(filepath)

                # Check if file is an image and generate thumbnail
                if filename.lower().endswith(('.png', '.jpg', '.jpeg', '.gif')):
                    thumb_filename = f"thumb_gallery_{filename}"
                    thumb_path = os.path.join(app.config['THUMBNAIL_FOLDER'], thumb_filename)
                    create_thumbnail(filepath, thumb_path)

                db.execute('INSERT INTO attachments (part_id, filename, filepath) VALUES (?, ?, ?)',
                           (None, filename, filename))
        db.commit()
        flash(f'Successfully uploaded {len(files)} files.')
        return redirect(url_for('admin_bp.gallery'))

    # Pagination and Search Parameters
    page = request.args.get('page', 1, type=int)
    search_query = request.args.get('search', '').strip()
    per_page = 24
    offset = (page - 1) * per_page

    # Base query
    base_query = '''
        FROM attachments a
        LEFT JOIN parts p ON a.part_id = p.id
        WHERE (a.filename LIKE '%.jpg' OR a.filename LIKE '%.jpeg' OR a.filename LIKE '%.png' OR a.filename LIKE '%.gif')
    '''
    params = []

    if search_query:
        base_query += ' AND (a.filename LIKE ? OR p.part_number LIKE ? OR p.description LIKE ?)'
        wildcard = f'%{search_query}%'
        params.extend([wildcard, wildcard, wildcard])

    # Count total for pagination
    cur = db.execute('SELECT COUNT(*) as total ' + base_query, params)
    total_items = cur.fetchone()['total']
    total_pages = (total_items + per_page - 1) // per_page

    # Fetch paginated results
    fetch_query = f'''
        SELECT a.id, a.filename, a.part_id, p.part_number
        {base_query}
        ORDER BY a.id DESC
        LIMIT ? OFFSET ?
    '''
    fetch_params = params + [per_page, offset]
    cur = db.execute(fetch_query, fetch_params)
    images = cur.fetchall()

    return render_template('gallery.html', images=images, page=page, total_pages=total_pages, search_query=search_query)

@admin_bp.route('/delete_image/<int:image_id>')
def delete_image(image_id):
    if not session.get('logged_in'):
        return redirect(url_for('admin_bp.login'))
    db = get_db()
    cur = db.execute('SELECT filename FROM attachments WHERE id = ?', [image_id])
    image = cur.fetchone()
    if not image:
        flash('Image not found.')
        return redirect(url_for('admin_bp.gallery'))

    # Check if this image is used as a thumbnail
    thumb_filename_pattern = f"%thumb_%_{image['filename']}"
    cur = db.execute('SELECT COUNT(*) as count FROM parts WHERE thumbnail LIKE ?', [thumb_filename_pattern])
    usage = cur.fetchone()
    if usage['count'] > 0:
        flash(f"Cannot delete image. It is currently used as a thumbnail for {usage['count']} part(s). Please assign a different thumbnail to those parts first.")
        return redirect(url_for('admin_bp.gallery'))

    # Delete file from uploads folder
    try:
        os.remove(os.path.join(app.config['UPLOAD_FOLDER'], image['filename']))
    except OSError as e:
        flash(f"Error deleting file from filesystem: {e}")

    # Delete record from database
    db.execute('DELETE FROM attachments WHERE id = ?', [image_id])
    db.commit()
    flash(f"Image '{image['filename']}' deleted successfully.")
    return redirect(url_for('admin_bp.gallery'))


@admin_bp.route('/add_bom_component/<int:part_id>', methods=['POST'])
def add_bom_component(part_id):
    if not session.get('logged_in'):
        return redirect(url_for('admin_bp.login'))

    child_barcode = request.form.get('child_barcode')
    quantity_required = request.form.get('quantity_required')

    if not child_barcode or not quantity_required:
        flash('Barcode and quantity are required.', 'error')
        return redirect(url_for('admin_bp.edit_part', part_id=part_id))

    try:
        quantity_required = float(quantity_required)
    except ValueError:
        flash('Quantity must be a valid number.', 'error')
        return redirect(url_for('admin_bp.edit_part', part_id=part_id))

    db = get_db()

    cur = db.execute('SELECT id FROM parts WHERE barcode = ?', [child_barcode])
    child_part = cur.fetchone()

    if not child_part:
        flash(f'Child part with barcode {child_barcode} not found.', 'error')
        return redirect(url_for('admin_bp.edit_part', part_id=part_id))

    child_part_id = child_part['id']

    if child_part_id == part_id:
        flash('A part cannot be a component of itself.', 'error')
        return redirect(url_for('admin_bp.edit_part', part_id=part_id))

    db.execute('INSERT INTO bom_components (parent_part_id, child_part_id, quantity_required) VALUES (?, ?, ?)',
               [part_id, child_part_id, quantity_required])
    db.commit()
    flash('Component added successfully.')

    return redirect(url_for('admin_bp.edit_part', part_id=part_id))

@admin_bp.route('/remove_bom_component/<int:bom_id>', methods=['POST'])
def remove_bom_component(bom_id):
    if not session.get('logged_in'):
        return redirect(url_for('admin_bp.login'))

    parent_part_id = request.form.get('parent_part_id')

    db = get_db()
    db.execute('DELETE FROM bom_components WHERE id = ?', [bom_id])
    db.commit()
    flash('Component removed.')

    return redirect(url_for('admin_bp.edit_part', part_id=parent_part_id))

@admin_bp.route('/build_part/<int:part_id>', methods=['POST'])
def build_part(part_id):
    if not session.get('logged_in'):
         return redirect(url_for('admin_bp.login'))

    try:
        build_quantity = int(request.form.get('build_quantity', 1))
        if build_quantity <= 0:
            raise ValueError
    except ValueError:
        flash('Build quantity must be a positive integer.', 'error')
        return redirect(url_for('admin_bp.part_view', part_id=part_id))

    db = get_db()

    # Verify part exists
    cur = db.execute('SELECT part_number, description FROM parts WHERE id = ?', [part_id])
    parent_part = cur.fetchone()
    if not parent_part:
        flash('Part not found.', 'error')
        return redirect(url_for('admin_bp.admin'))

    # Get BOM
    cur = db.execute('''
        SELECT bc.child_part_id, bc.quantity_required, p.stock_quantity, p.barcode, p.description
        FROM bom_components bc
        JOIN parts p ON bc.child_part_id = p.id
        WHERE bc.parent_part_id = ?
    ''', [part_id])
    bom_components = cur.fetchall()

    if not bom_components:
        flash('This part has no BOM components. Cannot build.', 'error')
        return redirect(url_for('admin_bp.part_view', part_id=part_id))

    # Check stock
    insufficient_stock = []
    for comp in bom_components:
        total_required = comp['quantity_required'] * build_quantity
        if comp['stock_quantity'] < total_required:
            insufficient_stock.append(f"{comp['barcode']} ({comp['description']}) requires {total_required} but only has {comp['stock_quantity']}")

    if insufficient_stock:
        flash(f"Insufficient stock to build {build_quantity} unit(s): " + "; ".join(insufficient_stock), 'error')
        return redirect(url_for('admin_bp.part_view', part_id=part_id))

    try:
        # Deduct components
        for comp in bom_components:
            total_required = comp['quantity_required'] * build_quantity
            new_stock = comp['stock_quantity'] - total_required
            db.execute('UPDATE parts SET stock_quantity = ? WHERE id = ?', [new_stock, comp['child_part_id']])
            db.execute('INSERT INTO audit_log (part_id, action, details) VALUES (?, ?, ?)',
                       (comp['child_part_id'], 'Consumed', f"Consumed {total_required} units for assembly of Part {parent_part['part_number'] or parent_part['description']} (Built {build_quantity})"))

        # Increment parent
        db.execute('UPDATE parts SET stock_quantity = stock_quantity + ? WHERE id = ?', [build_quantity, part_id])
        db.execute('INSERT INTO audit_log (part_id, action, details) VALUES (?, ?, ?)',
                   (part_id, 'Built', f"Built {build_quantity} unit(s) from stock"))

        db.commit()
        flash(f'Successfully built {build_quantity} unit(s).', 'success')
    except Exception as e:
        db.rollback()
        flash(f'An error occurred during build: {e}', 'error')

    return redirect(url_for('admin_bp.part_view', part_id=part_id))

@admin_bp.route('/update_stock/<int:part_id>', methods=['POST'])
def update_stock(part_id):
    if not session.get('logged_in'):
        return jsonify({'error': 'Not authorized'}), 403

    data = request.get_json()
    try:
        new_stock = int(data.get('stock_quantity'))
    except (TypeError, ValueError):
        return jsonify({'error': 'Invalid quantity'}), 400

    db = get_db()
    db.execute('UPDATE parts SET stock_quantity = ? WHERE id = ?', [new_stock, part_id])
    db.execute('INSERT INTO audit_log (part_id, action, details) VALUES (?, ?, ?)',
               (part_id, 'Stock Updated', f"Stock updated to {new_stock} via quick edit"))
    db.commit()
    return jsonify({'success': True, 'stock_quantity': new_stock})


@admin_bp.route('/gallery_bulk_edit', methods=['POST'])
def gallery_bulk_edit():
    if not session.get('logged_in'):
        return redirect(url_for('admin_bp.login'))

    action = request.form.get('action')
    selected_images = request.form.getlist('selected_images')

    if not selected_images:
        flash('No images selected.', 'error')
        return redirect(url_for('admin_bp.gallery'))

    db = get_db()
    success_count = 0

    if action == 'delete':
        for image_id in selected_images:
            cur = db.execute('SELECT filename FROM attachments WHERE id = ?', [image_id])
            image = cur.fetchone()
            if image:
                filename = image['filename']

                # Check if this image is used as a thumbnail
                # Escape special characters _ and % for the LIKE statement
                escaped_filename = filename.replace("!", "!!").replace("%", "!%").replace("_", "!_")
                thumb_filename_pattern = f"thumb!_%!_{escaped_filename}"
                cur = db.execute("SELECT COUNT(*) as count FROM parts WHERE thumbnail LIKE ? ESCAPE '!'", [thumb_filename_pattern])
                usage = cur.fetchone()
                if usage['count'] > 0:
                    flash(f"Cannot delete image '{filename}'. It is used as a thumbnail.", 'error')
                    continue

                # Delete original file
                try:
                    os.remove(os.path.join(app.config['UPLOAD_FOLDER'], filename))
                except OSError as e:
                    print(f"Error deleting file {filename}: {e}")

                # Delete gallery thumbnail
                try:
                    thumb_filename = f"thumb_gallery_{filename}"
                    os.remove(os.path.join(app.config['THUMBNAIL_FOLDER'], thumb_filename))
                except OSError as e:
                    print(f"Error deleting thumbnail {thumb_filename}: {e}")

                db.execute('DELETE FROM attachments WHERE id = ?', [image_id])
                success_count += 1

        db.commit()
        if success_count > 0:
            flash(f'Successfully deleted {success_count} image(s).')

    elif action == 'unlink':
        for image_id in selected_images:
            db.execute('UPDATE attachments SET part_id = NULL WHERE id = ?', [image_id])
            success_count += 1
        db.commit()
        if success_count > 0:
            flash(f'Successfully unlinked {success_count} image(s).')

    return redirect(url_for('admin_bp.gallery'))
