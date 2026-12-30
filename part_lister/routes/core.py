# Mile Marker: 2025-09-16 - Extracted core routes to core_bp blueprint.

from flask import Blueprint, render_template, request, session, g, flash, redirect, url_for, jsonify, send_from_directory, Response
from flask import current_app as app
import sqlite3
import os
import csv
import io

# Note: We need get_db function from current application
def get_db():
    if not hasattr(g, 'sqlite_db'):
        db_path = app.config['DATABASE']
        g.sqlite_db = sqlite3.connect(db_path)
        g.sqlite_db.row_factory = sqlite3.Row
    return g.sqlite_db

core_bp = Blueprint('core_bp', __name__)


def _get_active_list(db):
    """Resolve the active list from session, falling back to the first available list."""
    active_list_id = session.get('active_list_id')
    active_list = None
    if active_list_id:
        cur = db.execute('SELECT id, name FROM lists WHERE id = ?', [active_list_id])
        active_list = cur.fetchone()
    if not active_list:
        cur = db.execute('SELECT id, name FROM lists ORDER BY id ASC LIMIT 1')
        active_list = cur.fetchone()
        if active_list:
            session['active_list_id'] = active_list['id']
        else:
            session.pop('active_list_id', None)
    return active_list


LIST_ITEMS_QUERY = '''
    SELECT li.id, p.id as part_id, p.barcode, p.description, p.part_number,
           li.quantity, p.uom, p.supplier_name, p.thumbnail,
           p.location, p.stock_quantity, p.reorder_level
    FROM list_items li
    JOIN parts p ON li.part_id = p.id
    WHERE li.list_id = ?
    ORDER BY li.id
'''


@core_bp.route('/')
def index():
    db = get_db()

    # Get all lists with item counts
    cur = db.execute('''
        SELECT l.id, l.name, COUNT(li.id) as item_count
        FROM lists l
        LEFT JOIN list_items li ON li.list_id = l.id
        GROUP BY l.id, l.name
        ORDER BY l.name
    ''')
    all_lists = cur.fetchall()

    active_list = _get_active_list(db)
    active_list_id = active_list['id'] if active_list else None

    if active_list_id is not None:
        cur = db.execute(LIST_ITEMS_QUERY, [active_list_id])
        list_items = cur.fetchall()
    else:
        list_items = []

    error = session.pop('error', None)
    return render_template('index.html', list_items=list_items, all_lists=all_lists, active_list=active_list, error=error)


@core_bp.route('/api/parts/search')
def api_search_parts():
    q = request.args.get('q', '').strip()
    if not q:
        return jsonify([])

    db = get_db()
    wildcard = f'%{q}%'
    prefix = f'{q}%'
    cur = db.execute('''
        SELECT id, barcode, part_number, description, location, uom,
               supplier_name, stock_quantity, reorder_level, thumbnail
        FROM parts
        WHERE barcode LIKE ? OR part_number LIKE ? OR description LIKE ?
        ORDER BY
            CASE
                WHEN barcode = ? THEN 0
                WHEN part_number = ? THEN 1
                WHEN barcode LIKE ? OR part_number LIKE ? THEN 2
                ELSE 3
            END,
            description ASC
        LIMIT 12
    ''', [wildcard, wildcard, wildcard, q, q, prefix, prefix])
    return jsonify([dict(row) for row in cur.fetchall()])


@core_bp.route('/add_to_list', methods=['POST'])
def add_to_list():
    if request.is_json:
        data = request.get_json() or {}
        barcode = (data.get('barcode') or '').strip()
        quantity = data.get('quantity', 1)
        add_as_separate = data.get('add_as_separate', False)
    else:
        barcode = (request.form.get('barcode') or '').strip()
        quantity = request.form.get('quantity', 1)
        add_as_separate = request.form.get('add_as_separate') == 'on'

    db = get_db()
    active_list = _get_active_list(db)
    active_list_id = active_list['id'] if active_list else None

    if not active_list_id:
        if request.is_json:
            return jsonify({'error': 'No active list selected.'}), 400
        flash('No active list selected.', 'error')
        return redirect(request.referrer or url_for('core_bp.index'))

    if not barcode:
        if request.is_json:
            return jsonify({'error': 'Barcode cannot be empty.'}), 400
        else:
            flash('Barcode cannot be empty.')
            return redirect(request.referrer or url_for('core_bp.index'))

    try:
        quantity = int(quantity)
        if quantity <= 0:
            quantity = 1
    except (ValueError, TypeError):
        quantity = 1

    cur = db.execute('SELECT * FROM parts WHERE barcode = ?', [barcode])
    part = cur.fetchone()
    # Allow fallback match by exact part_number if barcode didn't match
    if not part:
        cur = db.execute('SELECT * FROM parts WHERE part_number = ? LIMIT 1', [barcode])
        part = cur.fetchone()

    if part:
        try:
            if not add_as_separate:
                # Check if the part already exists in the list
                cur = db.execute('SELECT id, quantity FROM list_items WHERE list_id = ? AND part_id = ?', [active_list_id, part['id']])
                existing_item = cur.fetchone()
                if existing_item:
                    new_quantity = existing_item['quantity'] + quantity
                    db.execute('UPDATE list_items SET quantity = ? WHERE id = ?', [new_quantity, existing_item['id']])
                    db.commit()
                    if request.is_json:
                        return jsonify({'success': True, 'message': 'Quantity updated.', 'description': part['description'], 'quantity': new_quantity})
                    else:
                        return redirect(request.referrer or url_for('core_bp.index'))

            # If we are adding as a separate line, or if it's a new item
            cur = db.execute('INSERT INTO list_items (list_id, part_id, quantity) VALUES (?, ?, ?)', [active_list_id, part['id'], quantity])
            db.commit()
            if request.is_json:
                new_item_id = cur.lastrowid
                cur = db.execute('''
                    SELECT li.id, p.id as part_id, p.barcode, p.description, p.part_number,
                           li.quantity, p.uom, p.supplier_name, p.thumbnail,
                           p.location, p.stock_quantity, p.reorder_level
                    FROM list_items li
                    JOIN parts p ON li.part_id = p.id
                    WHERE li.id = ?
                ''', [new_item_id])
                new_item = cur.fetchone()
                return jsonify(dict(new_item))
            else:
                return redirect(request.referrer or url_for('core_bp.index'))
        except sqlite3.Error as e:
            if request.is_json:
                return jsonify({'error': f'Database error: {e}'}), 500
            else:
                flash(f'Database error: {e}')
                return redirect(request.referrer or url_for('core_bp.index'))
    else:
        if request.is_json:
            return jsonify({'error': 'Barcode not found.'}), 404
        else:
            session['error'] = 'Barcode not found.'
            return redirect(request.referrer or url_for('core_bp.index'))


@core_bp.route('/create_list', methods=['POST'])
def create_list():
    list_name = (request.form.get('list_name') or '').strip()
    if not list_name:
        flash('List name cannot be empty.', 'error')
        return redirect(url_for('core_bp.index'))

    db = get_db()
    try:
        cur = db.execute('INSERT INTO lists (name) VALUES (?)', [list_name])
        db.commit()
        new_list_id = cur.lastrowid
        session['active_list_id'] = new_list_id
        flash(f"List '{list_name}' created successfully.", 'success')
    except sqlite3.IntegrityError:
        flash(f"A list with the name '{list_name}' already exists.", 'error')

    referrer = request.referrer
    if referrer and 'scanner' in referrer:
        return redirect(url_for('scanner_bp.scanner'))
    return redirect(url_for('core_bp.index'))


@core_bp.route('/rename_list/<int:list_id>', methods=['POST'])
def rename_list(list_id):
    new_name = (request.form.get('list_name') or '').strip()
    if not new_name:
        flash('List name cannot be empty.', 'error')
        return redirect(url_for('core_bp.index'))

    db = get_db()
    try:
        db.execute('UPDATE lists SET name = ? WHERE id = ?', [new_name, list_id])
        db.commit()
        flash(f"List renamed to '{new_name}'.", 'success')
    except sqlite3.IntegrityError:
        flash(f"A list with the name '{new_name}' already exists.", 'error')

    return redirect(url_for('core_bp.index'))


@core_bp.route('/clear_list/<int:list_id>', methods=['POST'])
def clear_list(list_id):
    db = get_db()
    db.execute('DELETE FROM list_items WHERE list_id = ?', [list_id])
    db.commit()
    flash('List cleared.', 'success')
    return redirect(url_for('core_bp.index'))


@core_bp.route('/delete_list/<int:list_id>', methods=['POST'])
def delete_list(list_id):
    db = get_db()
    cur = db.execute('SELECT COUNT(*) as cnt FROM lists')
    if cur.fetchone()['cnt'] <= 1:
        flash('Cannot delete the last remaining list.', 'error')
        return redirect(url_for('core_bp.index'))

    cur = db.execute('SELECT name FROM lists WHERE id = ?', [list_id])
    row = cur.fetchone()
    if not row:
        flash('List not found.', 'error')
        return redirect(url_for('core_bp.index'))

    db.execute('DELETE FROM list_items WHERE list_id = ?', [list_id])
    db.execute('DELETE FROM lists WHERE id = ?', [list_id])
    db.commit()

    if session.get('active_list_id') == list_id:
        cur = db.execute('SELECT id FROM lists ORDER BY id ASC LIMIT 1')
        next_list = cur.fetchone()
        if next_list:
            session['active_list_id'] = next_list['id']
        else:
            session.pop('active_list_id', None)

    flash(f"List '{row['name']}' deleted.", 'success')
    return redirect(url_for('core_bp.index'))


@core_bp.route('/export_list/<int:list_id>')
def export_list(list_id):
    db = get_db()
    cur = db.execute('SELECT name FROM lists WHERE id = ?', [list_id])
    list_row = cur.fetchone()
    if not list_row:
        flash('List not found.', 'error')
        return redirect(url_for('core_bp.index'))

    cur = db.execute(LIST_ITEMS_QUERY, [list_id])
    items = cur.fetchall()

    si = io.StringIO()
    cw = csv.writer(si)
    cw.writerow(['Barcode', 'Part Number', 'Description', 'Location', 'UOM', 'Supplier', 'Quantity', 'Stock Qty'])
    for item in items:
        cw.writerow([
            item['barcode'],
            item['part_number'] or '',
            item['description'],
            item['location'] or '',
            item['uom'] or '',
            item['supplier_name'] or '',
            item['quantity'],
            item['stock_quantity'] if item['stock_quantity'] is not None else 0,
        ])
    output = si.getvalue()
    si.close()

    safe_name = ''.join(c if c.isalnum() or c in ('-', '_') else '_' for c in list_row['name']).strip('_') or 'pick_list'
    return Response(
        output,
        mimetype='text/csv',
        headers={'Content-Disposition': f'attachment;filename={safe_name}.csv'}
    )


@core_bp.route('/fulfill_list/<int:list_id>', methods=['POST'])
def fulfill_list(list_id):
    clear_after = request.form.get('clear_after') == 'on'
    allow_short = request.form.get('allow_short') == 'on'

    db = get_db()
    cur = db.execute('SELECT name FROM lists WHERE id = ?', [list_id])
    list_row = cur.fetchone()
    if not list_row:
        flash('List not found.', 'error')
        return redirect(url_for('core_bp.index'))

    cur = db.execute('''
        SELECT p.id as part_id, p.barcode, p.description, p.stock_quantity, SUM(li.quantity) as total_qty
        FROM list_items li
        JOIN parts p ON li.part_id = p.id
        WHERE li.list_id = ?
        GROUP BY p.id, p.barcode, p.description, p.stock_quantity
    ''', [list_id])
    grouped_items = cur.fetchall()

    if not grouped_items:
        flash('This list has no items to deduct.', 'error')
        return redirect(url_for('core_bp.index'))

    shortages = []
    for item in grouped_items:
        current_stock = item['stock_quantity'] or 0
        if current_stock < item['total_qty']:
            shortages.append(f"{item['barcode']} ({item['description']}: need {item['total_qty']}, have {current_stock})")

    if shortages and not allow_short:
        flash('Insufficient stock for: ' + '; '.join(shortages) + '. Check "Allow deducting below zero / clamping at 0" to proceed anyway.', 'error')
        return redirect(url_for('core_bp.index'))

    total_units = 0
    for item in grouped_items:
        current_stock = item['stock_quantity'] or 0
        deduct = item['total_qty']
        new_stock = max(0, current_stock - deduct)
        db.execute('UPDATE parts SET stock_quantity = ? WHERE id = ?', [new_stock, item['part_id']])
        db.execute(
            'INSERT INTO audit_log (part_id, action, details) VALUES (?, ?, ?)',
            (item['part_id'], 'Picked', f"Deducted {deduct} via pick list '{list_row['name']}' (stock {current_stock} -> {new_stock})")
        )
        total_units += deduct

    if clear_after:
        db.execute('DELETE FROM list_items WHERE list_id = ?', [list_id])

    db.commit()
    msg = f"Deducted {total_units} unit(s) across {len(grouped_items)} part(s) from stock."
    if clear_after:
        msg += ' List cleared.'
    flash(msg, 'success')
    return redirect(url_for('core_bp.index'))


@core_bp.route('/switch_list/<int:list_id>')
def switch_list(list_id):
    db = get_db()
    cur = db.execute('SELECT id FROM lists WHERE id = ?', [list_id])
    if cur.fetchone():
        session['active_list_id'] = list_id
    else:
        flash('List not found.', 'error')

    # Redirect back to the referrer, defaulting to index
    referrer = request.referrer
    if referrer and 'scanner' in referrer:
        return redirect(url_for('scanner_bp.scanner'))
    return redirect(url_for('core_bp.index'))


@core_bp.route('/api/lists/<int:list_id>/items')
def api_get_list_items(list_id):
    db = get_db()
    cur = db.execute(LIST_ITEMS_QUERY, [list_id])
    items = [dict(row) for row in cur.fetchall()]
    return jsonify(items)


@core_bp.route('/api/list_items/<int:item_id>/quantity', methods=['POST'])
def api_update_list_item_quantity(item_id):
    data = request.get_json() or {}
    db = get_db()
    cur = db.execute('SELECT id, quantity FROM list_items WHERE id = ?', [item_id])
    item = cur.fetchone()
    if not item:
        return jsonify({'error': 'List item not found.'}), 404

    if 'delta' in data:
        try:
            delta = int(data['delta'])
        except (TypeError, ValueError):
            return jsonify({'error': 'Invalid delta.'}), 400
        new_qty = item['quantity'] + delta
    elif 'quantity' in data:
        try:
            new_qty = int(data['quantity'])
        except (TypeError, ValueError):
            return jsonify({'error': 'Invalid quantity.'}), 400
    else:
        return jsonify({'error': 'Missing quantity or delta.'}), 400

    if new_qty <= 0:
        db.execute('DELETE FROM list_items WHERE id = ?', [item_id])
        db.commit()
        return jsonify({'success': True, 'deleted': True, 'item_id': item_id})

    db.execute('UPDATE list_items SET quantity = ? WHERE id = ?', [new_qty, item_id])
    db.commit()
    return jsonify({'success': True, 'deleted': False, 'item_id': item_id, 'quantity': new_qty})


@core_bp.route('/api/list_items/<int:item_id>/delete', methods=['POST'])
def api_delete_list_item(item_id):
    db = get_db()
    db.execute('DELETE FROM list_items WHERE id = ?', [item_id])
    db.commit()
    return jsonify({'success': True, 'item_id': item_id})


@core_bp.route('/edit_list_item/<int:item_id>', methods=['GET', 'POST'])
def edit_list_item(item_id):
    origin = request.args.get('origin', 'index')
    db = get_db()

    if request.method == 'POST':
        quantity = request.form.get('quantity', 1, type=int)
        db.execute('UPDATE list_items SET quantity = ? WHERE id = ?', [quantity, item_id])
        db.commit()
        if origin == 'scanner':
            return redirect(url_for('scanner_bp.scanner'))
        return redirect(url_for('core_bp.index'))

    cur = db.execute('''
        SELECT li.id, p.barcode, p.description, li.quantity
        FROM list_items li
        JOIN parts p ON li.part_id = p.id
        WHERE li.id = ?
    ''', [item_id])
    item = cur.fetchone()

    if item is None:
        session['error'] = 'List item not found!'
        if origin == 'scanner':
            return redirect(url_for('scanner_bp.scanner'))
        return redirect(url_for('core_bp.index'))

    if origin == 'scanner':
        return render_template('edit_list_item_scanner.html', item=item)
    return render_template('edit_list_item.html', item=item)


@core_bp.route('/delete_list_item/<int:item_id>')
def delete_list_item(item_id):
    db = get_db()
    db.execute('DELETE FROM list_items WHERE id = ?', [item_id])
    db.commit()
    referrer = request.referrer
    if referrer and 'scanner' in referrer:
        return redirect(url_for('scanner_bp.scanner'))
    return redirect(url_for('core_bp.index'))


@core_bp.route('/print')
def print_list():
    from datetime import date
    db = get_db()
    list_id_arg = request.args.get('list_id', type=int)
    active_list_id = list_id_arg or session.get('active_list_id')
    active_list = None
    if active_list_id:
        cur = db.execute('SELECT id, name FROM lists WHERE id = ?', [active_list_id])
        active_list = cur.fetchone()
    if not active_list:
        active_list = _get_active_list(db)
        active_list_id = active_list['id'] if active_list else None

    if active_list_id:
        cur = db.execute(LIST_ITEMS_QUERY, [active_list_id])
        list_items = cur.fetchall()
    else:
        list_items = []

    list_name = active_list['name'] if active_list else 'Part List'
    print_date = date.today().strftime('%B %d, %Y')
    total_units = sum(item['quantity'] for item in list_items)
    return render_template(
        'print.html',
        list_items=list_items,
        list_name=list_name,
        print_date=print_date,
        total_units=total_units,
    )


@core_bp.route('/uploads/<filename>')
def uploaded_file(filename):
    return send_from_directory(app.config['UPLOAD_FOLDER'], filename)


@core_bp.route('/thumbnails/<filename>')
def serve_thumbnail(filename):
    return send_from_directory(app.config['THUMBNAIL_FOLDER'], filename)

