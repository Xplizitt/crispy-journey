import io
import sqlite3
import pytest
from PIL import Image

import part_lister.database as db_mod
from part_lister.app import app as flask_app


@pytest.fixture
def env(tmp_path):
    db_path = tmp_path / "test.db"
    upload_dir = tmp_path / "uploads"
    thumb_dir = tmp_path / "thumbnails"
    upload_dir.mkdir()
    thumb_dir.mkdir()

    flask_app.config['DATABASE'] = str(db_path)
    flask_app.config['UPLOAD_FOLDER'] = str(upload_dir)
    flask_app.config['THUMBNAIL_FOLDER'] = str(thumb_dir)
    flask_app.config['TESTING'] = True

    db_mod.DATABASE_PATH = str(db_path)
    db_mod.init_db()

    with flask_app.test_client() as client:
        yield client, str(db_path), upload_dir, thumb_dir


def _login(client):
    with client.session_transaction() as sess:
        sess['logged_in'] = True


def _seed_part(db_path, barcode='BC-100', description='Hex Bolt M8', part_number='HB-M8',
               location='A-12', stock=10, reorder=3, category='Fasteners', part_type='Purchased',
               customer_id=None):
    conn = sqlite3.connect(db_path)
    cur = conn.execute(
        '''INSERT INTO parts (barcode, description, part_number, uom, supplier_name, category, location,
                              stock_quantity, reorder_level, part_type, customer_id, notes)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
        [barcode, description, part_number, 'EA', 'Acme', category, location, stock, reorder, part_type, customer_id, '']
    )
    part_id = cur.lastrowid
    conn.commit()
    conn.close()
    return part_id


def _make_png_bytes():
    buf = io.BytesIO()
    img = Image.new('RGB', (32, 32), color=(255, 69, 0))
    img.save(buf, format='PNG')
    buf.seek(0)
    return buf


# --- Improvement 1: Pick List Workspace & Print Sheet ---

def test_part_search_autocomplete_and_inline_quantity(env):
    client, db_path, _, _ = env
    _seed_part(db_path, barcode='BC-100', description='Hex Bolt M8', part_number='HB-M8', location='A-12', stock=15)
    _seed_part(db_path, barcode='BC-200', description='Washer M8', part_number='WA-M8', location='B-03', stock=2)

    # Search by description substring
    res = client.get('/api/parts/search?q=Bolt')
    assert res.status_code == 200
    data = res.get_json()
    assert len(data) == 1
    assert data[0]['barcode'] == 'BC-100'
    assert data[0]['location'] == 'A-12'

    # Load index to initialize default active list, then add item via JSON
    assert client.get('/').status_code == 200
    add_res = client.post('/add_to_list', json={'barcode': 'BC-100', 'quantity': 2})
    assert add_res.status_code == 200
    item = add_res.get_json()
    assert item['location'] == 'A-12'
    assert item['stock_quantity'] == 15
    item_id = item['id']

    # Increment quantity inline
    inc_res = client.post(f'/api/list_items/{item_id}/quantity', json={'delta': 3})
    assert inc_res.status_code == 200
    assert inc_res.get_json()['quantity'] == 5

    # Set exact quantity inline
    set_res = client.post(f'/api/list_items/{item_id}/quantity', json={'quantity': 1})
    assert set_res.status_code == 200
    assert set_res.get_json()['quantity'] == 1

    # Decrementing to 0 removes the item
    dec_res = client.post(f'/api/list_items/{item_id}/quantity', json={'delta': -1})
    assert dec_res.status_code == 200
    assert dec_res.get_json()['deleted'] is True


def test_list_lifecycle_export_fulfill_and_print(env):
    client, db_path, _, _ = env
    part_id = _seed_part(db_path, barcode='BC-300', description='Bearing 608', part_number='BRG-608', location='C-01', stock=10)

    client.get('/')
    # Create a second list
    res = client.post('/create_list', data={'list_name': 'Job Alpha'}, follow_redirects=True)
    assert b"List &#39;Job Alpha&#39; created successfully." in res.data

    with client.session_transaction() as sess:
        list_id = sess['active_list_id']

    # Rename list
    res = client.post(f'/rename_list/{list_id}', data={'list_name': 'Job Alpha Renamed'}, follow_redirects=True)
    assert b'Job Alpha Renamed' in res.data

    # Add item and export CSV
    client.post('/add_to_list', json={'barcode': 'BC-300', 'quantity': 4})
    csv_res = client.get(f'/export_list/{list_id}')
    assert csv_res.status_code == 200
    assert b'Location' in csv_res.data
    assert b'C-01' in csv_res.data
    assert b'BRG-608' in csv_res.data

    # Print sheet includes location, part number, and Pick checkbox column
    print_res = client.get('/print')
    assert print_res.status_code == 200
    assert b'C-01' in print_res.data
    assert b'BRG-608' in print_res.data
    assert b'toggle-thumbnails-btn-print' in print_res.data

    # Fulfill pick list and clear
    fulfill_res = client.post(f'/fulfill_list/{list_id}', data={'clear_after': 'on'}, follow_redirects=True)
    assert b'Deducted 4 unit(s)' in fulfill_res.data

    conn = sqlite3.connect(db_path)
    stock = conn.execute('SELECT stock_quantity FROM parts WHERE id = ?', [part_id]).fetchone()[0]
    audit = conn.execute('SELECT action FROM audit_log WHERE part_id = ?', [part_id]).fetchone()[0]
    remaining_items = conn.execute('SELECT COUNT(*) FROM list_items WHERE list_id = ?', [list_id]).fetchone()[0]
    conn.close()
    assert stock == 6
    assert audit == 'Picked'
    assert remaining_items == 0

    # Delete list switches cleanly back to remaining list
    del_res = client.post(f'/delete_list/{list_id}', follow_redirects=True)
    assert del_res.status_code == 200
    assert b'Default List' in del_res.data


# --- Improvement 2: Work Orders <-> Inventory & Pick Lists ---

def test_work_order_inventory_integration_and_management(env):
    client, db_path, _, _ = env
    _login(client)
    part_id = _seed_part(db_path, barcode='BC-500', description='Drive Belt', part_number='DB-500', location='D-05', stock=12)

    # Create customer and work order
    client.post('/customers/create', data={'name': 'Apex Motors'})
    conn = sqlite3.connect(db_path)
    cust_id = conn.execute('SELECT id FROM customers WHERE name = ?', ['Apex Motors']).fetchone()[0]
    conn.close()

    client.post('/work_orders/create', data={
        'title': 'Conveyor Overhaul',
        'description': 'Replace drive belts and inspect rollers.',
        'customer_id': str(cust_id),
    })

    conn = sqlite3.connect(db_path)
    wo_id = conn.execute('SELECT id FROM work_orders WHERE title = ?', ['Conveyor Overhaul']).fetchone()[0]
    conn.close()

    # Add task, part, and labor log
    client.post(f'/work_orders/{wo_id}/add_task', data={'description': 'Swap belt'})
    conn = sqlite3.connect(db_path)
    task_id = conn.execute('SELECT id FROM work_order_tasks WHERE work_order_id = ?', [wo_id]).fetchone()[0]
    conn.close()

    client.post(f'/work_orders/{wo_id}/task/{task_id}/add_part', data={'barcode': 'BC-500', 'quantity': 3})
    client.post(f'/work_orders/{wo_id}/add_log', data={'labor_time': '2.5', 'description': 'Initial teardown'})

    # View WO shows description, customer, stock badge, location, and Generate Pick List
    view_res = client.get(f'/work_orders/{wo_id}')
    assert view_res.status_code == 200
    assert b'Replace drive belts and inspect rollers.' in view_res.data
    assert b'Apex Motors' in view_res.data
    assert b'D-05' in view_res.data
    assert b'Generate Pick List' in view_res.data

    # Status filter on WO index works and shows labor/parts totals
    idx_res = client.get('/work_orders/?status=Open')
    assert idx_res.status_code == 200
    assert b'Conveyor Overhaul' in idx_res.data
    assert b'2.5 hrs' in idx_res.data

    closed_res = client.get('/work_orders/?status=Closed')
    assert b'Conveyor Overhaul' not in closed_res.data

    # Edit WO
    edit_res = client.post(f'/work_orders/{wo_id}/edit', data={
        'title': 'Conveyor Overhaul v2',
        'description': 'Updated description',
        'customer_id': str(cust_id),
        'status': 'In Progress',
    }, follow_redirects=True)
    assert b'Conveyor Overhaul v2' in edit_res.data
    assert b'Updated description' in edit_res.data

    # Generate Pick List from WO
    pl_res = client.post(f'/work_orders/{wo_id}/generate_pick_list', follow_redirects=True)
    assert pl_res.status_code == 200
    assert f'WO #{wo_id} - Conveyor Overhaul v2'.encode() in pl_res.data
    assert b'BC-500' in pl_res.data

    # Consume parts from stock
    consume_res = client.post(f'/work_orders/{wo_id}/consume_parts', follow_redirects=True)
    assert b'Deducted 3 unit(s)' in consume_res.data

    conn = sqlite3.connect(db_path)
    new_stock = conn.execute('SELECT stock_quantity FROM parts WHERE id = ?', [part_id]).fetchone()[0]
    audit_row = conn.execute("SELECT action FROM audit_log WHERE part_id = ? AND action = 'Work Order Consumed'", [part_id]).fetchone()
    conn.close()
    assert new_stock == 9
    assert audit_row is not None

    # Delete WO cleans up cleanly
    del_res = client.post(f'/work_orders/{wo_id}/delete', follow_redirects=True)
    assert del_res.status_code == 200
    assert b'Conveyor Overhaul v2' not in del_res.data or b'deleted' in del_res.data


# --- Improvement 3: Dark Mode, Navigation & Admin UX Fixes ---

def test_admin_ux_fixes_uploads_inline_stock_bulk_edit_and_csv(env):
    client, db_path, upload_dir, thumb_dir = env
    _login(client)

    # Create a customer for customer-supplied part testing
    client.post('/customers/create', data={'name': 'Beta Corp'})
    conn = sqlite3.connect(db_path)
    cust_id = conn.execute('SELECT id FROM customers WHERE name = ?', ['Beta Corp']).fetchone()[0]
    conn.close()

    # Add part with image uploaded under 'attachments' field (matching add_part.html)
    res = client.post('/add_part', data={
        'barcode': 'AD-001',
        'description': 'Custom Bracket',
        'part_number': 'CB-01',
        'uom': 'EA',
        'supplier_name': '',
        'category': 'Brackets',
        'location': 'Z-99',
        'part_type': 'Customer Supplied',
        'customer_id': str(cust_id),
        'stock_quantity': '5',
        'reorder_level': '10',
        'notes': 'Customer supplied bracket',
        'attachments': (_make_png_bytes(), 'bracket.png'),
    }, content_type='multipart/form-data', follow_redirects=True)
    assert res.status_code == 200
    assert b'New part was successfully added' in res.data

    conn = sqlite3.connect(db_path)
    part_id = conn.execute('SELECT id FROM parts WHERE barcode = ?', ['AD-001']).fetchone()[0]
    att_cnt = conn.execute('SELECT COUNT(*) FROM attachments WHERE part_id = ?', [part_id]).fetchone()[0]
    conn.close()
    assert att_cnt == 1
    assert (upload_dir / 'bracket.png').exists()
    assert (thumb_dir / 'thumb_gallery_bracket.png').exists()

    # Admin page renders KPIs, attachment count badge, dark-mode attr, and filters/sorting
    admin_res = client.get('/admin?part_type=Customer+Supplied&location=Z-99&sort=stock_asc')
    assert admin_res.status_code == 200
    assert b'data-bs-theme="light"' in admin_res.data
    assert b'Active Work Orders' in admin_res.data
    assert b'Beta Corp' in admin_res.data
    assert b'bi-paperclip' in admin_res.data

    # Inline stock edit (previously crashed with NameError on jsonify)
    stock_res = client.post(f'/update_stock/{part_id}', json={'stock_quantity': 42})
    assert stock_res.status_code == 200
    assert stock_res.get_json() == {'success': True, 'stock_quantity': 42}

    # Edit part with another image upload & customer preservation (previously crashed on create_thumbnail & wiped customer_id)
    edit_res = client.post(f'/edit_part/{part_id}', data={
        'barcode': 'AD-001',
        'description': 'Custom Bracket Rev B',
        'part_number': 'CB-01B',
        'uom': 'EA',
        'supplier_name': '',
        'category': 'Brackets',
        'location': 'Z-99',
        'part_type': 'Customer Supplied',
        'customer_id': str(cust_id),
        'stock_quantity': '42',
        'reorder_level': '10',
        'notes': 'Updated',
        'attachments': (_make_png_bytes(), 'bracket_revb.png'),
    }, content_type='multipart/form-data', follow_redirects=True)
    assert edit_res.status_code == 200
    assert b'Part successfully updated' in edit_res.data

    conn = sqlite3.connect(db_path)
    row = conn.execute('SELECT customer_id, description FROM parts WHERE id = ?', [part_id]).fetchone()
    att_cnt2 = conn.execute('SELECT COUNT(*) FROM attachments WHERE part_id = ?', [part_id]).fetchone()[0]
    conn.close()
    assert row[0] == cust_id
    assert row[1] == 'Custom Bracket Rev B'
    assert att_cnt2 == 2

    # CSV export -> import round-trip preserves Part Number
    export_res = client.get('/export_parts')
    assert export_res.status_code == 200
    csv_bytes = export_res.data.replace(b'AD-001', b'AD-001-COPY')
    imp_res = client.post('/import_parts', data={
        'file': (io.BytesIO(csv_bytes), 'roundtrip.csv'),
    }, content_type='multipart/form-data', follow_redirects=True)
    assert imp_res.status_code == 200

    conn = sqlite3.connect(db_path)
    copied = conn.execute('SELECT part_number, location FROM parts WHERE barcode = ?', ['AD-001-COPY']).fetchone()
    copy_id = conn.execute('SELECT id FROM parts WHERE barcode = ?', ['AD-001-COPY']).fetchone()[0]
    conn.close()
    assert copied[0] == 'CB-01B'
    assert copied[1] == 'Z-99'

    # Bulk delete using admin.html's actual field names (bulk_action + part_ids)
    bulk_res = client.post('/bulk_edit', data={
        'bulk_action': 'delete',
        'part_ids': [str(copy_id)],
    }, follow_redirects=True)
    assert bulk_res.status_code == 200
    assert b'Successfully deleted 1 part(s).' in bulk_res.data

    conn = sqlite3.connect(db_path)
    exists = conn.execute('SELECT 1 FROM parts WHERE id = ?', [copy_id]).fetchone()
    conn.close()
    assert exists is None
