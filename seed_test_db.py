#!/usr/bin/env python3
"""
Initialize and populate a realistic test SQLite database for Part Lister.

Creates 100 parts (configurable via --count) complete with:
- Unique scannable barcodes (PL-10001 .. PL-10100), part numbers, and realistic descriptions
- Generated full-size part images (384x384 PNG) with category graphics & barcode bars
- Matching 128x128 part thumbnails (thumb_<id>_seed_part_XXX.png) and gallery thumbnails
- Sample customers, pick lists, BOM relationships, work orders, tasks, and labor logs

Usage:
    PYTHONPATH=. python seed_test_db.py
    PYTHONPATH=. python seed_test_db.py --count 100 --db parts.db --seed 42
"""

import argparse
import glob
import math
import os
import random
import sqlite3
import sys

from PIL import Image, ImageDraw, ImageFont

# Ensure project root is on sys.path even when run without PYTHONPATH=.
_BASEDIR = os.path.abspath(os.path.dirname(__file__))
if _BASEDIR not in sys.path:
    sys.path.insert(0, _BASEDIR)

import part_lister.database as db_mod

DEFAULT_DB_PATH = os.path.join(_BASEDIR, 'parts.db')
DEFAULT_UPLOAD_DIR = os.path.join(_BASEDIR, 'part_lister', 'static', 'uploads')
DEFAULT_THUMB_DIR = os.path.join(_BASEDIR, 'part_lister', 'static', 'thumbnails')

# Category definitions: (prefix, color_hex, icon_kind, uom_choices, supplier_choices, templates)
CATEGORIES = {
    'Fasteners': (
        'FST', '#2563eb', 'bolt', ['EA', 'BOX', 'PACK'],
        ['McMaster-Carr', 'Fastenal', 'Grainger'],
        [
            'Hex Head Cap Screw M{s} x {l}mm Zinc',
            'Socket Head Cap Screw M{s} x {l}mm Black Oxide',
            'Nylon-Insert Lock Nut M{s} Stainless 304',
            'Flat Fender Washer M{s} OD {od}mm',
            'Flange Serrated Bolt M{s} x {l}mm Grade 8.8',
            'External Retaining Ring {od}mm Spring Steel',
            'Button Head Machine Screw M{s} x {l}mm',
            'Blind Pop Rivet {s}mm x {l}mm Aluminum',
        ],
    ),
    'Bearings & Bushings': (
        'BRG', '#0d9488', 'bearing', ['EA', 'SET'],
        ['SKF Direct', 'Motion Industries', 'Misumi'],
        [
            'Deep Groove Ball Bearing 60{d} 2RS Sealed',
            'Flanged Bronze Sleeve Bushing {od}mm ID',
            'Pillow Block Mounted Bearing UCP20{d}',
            'Linear Ball Bearing LM{od}UU Metric',
            'Thrust Needle Roller Bearing {od}mm Bore',
            'Self-Lubricating Graphite Bushing {od}x{l}mm',
        ],
    ),
    'Belts & Pulleys': (
        'BLT', '#d97706', 'pulley', ['EA', 'FT'],
        ['Gates Industrial', 'Motion Industries', 'B&B Manufacturing'],
        [
            'GT2 Timing Belt {w}mm Width {l}0mm Pitch',
            'V-Belt A-{l} Classical Rubber Drive',
            'HTD 5M Timing Pulley {t} Tooth Aluminum',
            'Flanged Idler Pulley {od}mm Bore {s}mm',
            'ANSI #{c} Roller Chain Sprocket {t} Tooth',
            'Poly-V Ribbed Drive Belt {l}0mm {s}-Rib',
        ],
    ),
    'Electrical': (
        'ELC', '#7c3aed', 'electric', ['EA', 'PACK', 'FT'],
        ['DigiKey', 'AutomationDirect', 'Mouser'],
        [
            'Inductive Proximity Sensor M{s} NPN 24VDC',
            'SPDT Snap-Action Limit Switch Roller Lever',
            'DIN Rail Terminal Block {s}A Gray Feed-Through',
            '24VDC Ice Cube Control Relay {s}A 8-Pin',
            'IP68 Nylon Cable Gland PG{s} Strain Relief',
            'Fast-Acting Glass Cartridge Fuse {s}A 250V',
            '22mm Illuminated Pushbutton Switch Green 24V',
            'Shielded 4-Conductor Control Cable {s} AWG',
        ],
    ),
    'Pneumatics': (
        'PNM', '#0284c7', 'pneumatic', ['EA', 'FT'],
        ['SMC Pneumatics', 'Festo', 'AutomationDirect'],
        [
            'Push-to-Connect Elbow Fitting {s}mm x 1/4 NPT',
            '5/2-Way Pneumatic Solenoid Valve 24VDC',
            'Double-Acting Air Cylinder {od}mm Bore x {l}mm Stroke',
            'Inline Air Pressure Regulator w/ Gauge 0-150 PSI',
            'Polyurethane Air Tubing {s}mm OD Blue',
            'Quick-Exhaust Muffler Silencer 1/4 NPT Brass',
        ],
    ),
    'Seals & Gaskets': (
        'SEL', '#059669', 'seal', ['EA', 'PACK'],
        ['Parker Hannifin', 'McMaster-Carr', 'Grainger'],
        [
            'Viton Fluoroelastomer O-Ring {od}mm ID x {s}mm CS',
            'Buna-N Nitrile Oil Shaft Seal {od}x{l}x{s}mm',
            'EPDM Rubber Flange Gasket {od}mm Bolt Circle',
            'PTFE Rod Wiper Seal {od}mm Hydraulic',
            'Silicone High-Temp Enclosure Gasket Strip {w}mm',
        ],
    ),
    'Raw Material': (
        'RAW', '#475569', 'bar', ['FT', 'IN', 'EA'],
        ['OnlineMetals', 'Ryerson', 'McMaster-Carr'],
        [
            '6061-T6 Aluminum Flat Bar {w}mm x {l}0mm',
            '304 Stainless Steel Sheet {s}mm Thick x {l}0mm',
            'Black Delrin Acetal Round Rod {od}mm Dia',
            '4140 Alloy Steel Precision Shafting {od}mm Dia',
            'UHMW-PE Wear Strip {w}mm x {s}mm Natural',
            '1018 Cold-Rolled Steel Square Tubing {od}mm',
        ],
    ),
    'Assemblies': (
        'ASM', '#dc2626', 'assembly', ['EA', 'SET'],
        ['In-House Fab', 'Precision CNC Co.'],
        [
            'Belt Tensioner Sub-Assembly Rev {rev}',
            'Conveyor Drive Roller Module {l}0mm',
            'Optical Sensor Mounting Bracket Kit Rev {rev}',
            'Pneumatic Actuator Manifold Assembly Type {rev}',
            'Gearbox Output Shaft Sub-Assembly Series {d}',
            'Guard Door Interlock Latch Assembly Rev {rev}',
        ],
    ),
}

SAMPLE_CUSTOMERS = [
    ('Apex Automation Inc.', 'purchasing@apexautomation.example', '555-0101', '410 Industrial Pkwy, Detroit, MI', 'Key OEM partner — priority lead times.'),
    ('Northstar Packaging LLC', 'ops@northstarpack.example', '555-0102', '880 Commerce Blvd, Columbus, OH', 'Supplies custom conveyor rollers and brackets.'),
    ('Summit Robotics Group', 'parts@summitrobotics.example', '555-0103', '225 Tech Park Dr, Austin, TX', 'Frequent rush work orders for prototype assemblies.'),
    ('Midwest Food Systems', 'maintenance@midwestfood.example', '555-0104', '1400 Mill Rd, Milwaukee, WI', 'Requires stainless 304/316 washdown components.'),
    ('Redline Manufacturing', 'supply@redlinemfg.example', '555-0105', '72 Foundry Way, Pittsburgh, PA', 'Customer-supplied weldments and specialty gears.'),
]


def _load_font(size):
    """Try common system sans/mono fonts and fall back to Pillow's default."""
    candidates = [
        '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf',
        '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf',
        '/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf',
    ]
    for path in candidates:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
    return ImageFont.load_default()


def _hex_to_rgb(hex_color):
    hex_color = hex_color.lstrip('#')
    return tuple(int(hex_color[i:i + 2], 16) for i in (0, 2, 4))


def _tint(rgb, factor=0.85):
    return tuple(int(c + (255 - c) * factor) for c in rgb)


def _draw_category_icon(draw, kind, accent_rgb, cx, cy, r=58):
    """Draw a clean geometric vector-style illustration representing the part category."""
    light_rgb = _tint(accent_rgb, 0.78)
    dark_rgb = tuple(max(0, int(c * 0.65)) for c in accent_rgb)

    if kind == 'bolt':
        pts = [
            (cx + r * math.cos(math.radians(60 * k - 30)), cy + r * math.sin(math.radians(60 * k - 30)))
            for k in range(6)
        ]
        draw.polygon(pts, fill=light_rgb, outline=accent_rgb, width=4)
        draw.ellipse((cx - 22, cy - 22, cx + 22, cy + 22), fill=(255, 255, 255), outline=dark_rgb, width=3)
    elif kind == 'bearing':
        draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=light_rgb, outline=accent_rgb, width=5)
        draw.ellipse((cx - 24, cy - 24, cx + 24, cy + 24), fill=(255, 255, 255), outline=accent_rgb, width=4)
        for k in range(8):
            angle = math.radians(k * 45)
            bx = cx + 41 * math.cos(angle)
            by = cy + 41 * math.sin(angle)
            draw.ellipse((bx - 8, by - 8, bx + 8, by + 8), fill=accent_rgb, outline=dark_rgb, width=2)
    elif kind == 'pulley':
        for k in range(12):
            angle = math.radians(k * 30)
            x1 = cx + (r + 6) * math.cos(angle)
            y1 = cy + (r + 6) * math.sin(angle)
            draw.ellipse((x1 - 7, y1 - 7, x1 + 7, y1 + 7), fill=accent_rgb)
        draw.ellipse((cx - r + 4, cy - r + 4, cx + r - 4, cy + r - 4), fill=light_rgb, outline=accent_rgb, width=4)
        draw.ellipse((cx - 18, cy - 18, cx + 18, cy + 18), fill=(255, 255, 255), outline=dark_rgb, width=3)
    elif kind == 'electric':
        draw.rounded_rectangle((cx - r, cy - 42, cx + r, cy + 42), radius=12, fill=light_rgb, outline=accent_rgb, width=4)
        bolt_pts = [(cx + 8, cy - 30), (cx - 16, cy + 4), (cx - 2, cy + 4), (cx - 10, cy + 30), (cx + 18, cy - 4), (cx + 2, cy - 4)]
        draw.polygon(bolt_pts, fill=accent_rgb)
    elif kind == 'pneumatic':
        draw.rounded_rectangle((cx - r, cy - 28, cx + 26, cy + 28), radius=8, fill=light_rgb, outline=accent_rgb, width=4)
        draw.rectangle((cx + 26, cy - 10, cx + r + 8, cy + 10), fill=accent_rgb)
        draw.rectangle((cx - 34, cy - 38, cx - 18, cy - 28), fill=dark_rgb)
        draw.rectangle((cx + 2, cy - 38, cx + 18, cy - 28), fill=dark_rgb)
    elif kind == 'seal':
        draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=accent_rgb)
        draw.ellipse((cx - 34, cy - 34, cx + 34, cy + 34), fill=(255, 255, 255))
        draw.arc((cx - r + 8, cy - r + 8, cx + r - 8, cy + r - 8), start=200, end=320, fill=light_rgb, width=4)
    elif kind == 'bar':
        draw.polygon([(cx - 56, cy + 16), (cx + 28, cy - 34), (cx + 58, cy - 14), (cx - 26, cy + 36)], fill=light_rgb, outline=accent_rgb, width=4)
        draw.polygon([(cx - 56, cy + 16), (cx - 26, cy + 36), (cx - 26, cy + 48), (cx - 56, cy + 28)], fill=accent_rgb)
        draw.polygon([(cx - 26, cy + 36), (cx + 58, cy - 14), (cx + 58, cy - 2), (cx - 26, cy + 48)], fill=dark_rgb)
    else:  # assembly
        draw.rounded_rectangle((cx - 56, cy - 42, cx - 4, cy + 10), radius=8, fill=light_rgb, outline=accent_rgb, width=4)
        draw.rounded_rectangle((cx + 4, cy - 10, cx + 56, cy + 42), radius=8, fill=light_rgb, outline=accent_rgb, width=4)
        draw.line((cx - 4, cy - 16, cx + 30, cy - 16, cx + 30, cy - 10), fill=dark_rgb, width=4)
        draw.ellipse((cx - 36, cy - 22, cx - 24, cy - 10), fill=accent_rgb)
        draw.ellipse((cx + 24, cy + 10, cx + 36, cy + 22), fill=accent_rgb)


def _draw_barcode_bars(draw, barcode_text, x0, y0, width, height):
    """Draw a deterministic, crisp barcode stripe pattern derived from barcode_text."""
    # Start/stop guard + per-character pattern
    bits = '101'
    for ch in barcode_text:
        val = ord(ch)
        pattern = format((val * 37 + 19) % 256, '08b')
        bits += '0' + pattern
    bits += '0101'

    bar_w = max(1, width // len(bits))
    total_w = bar_w * len(bits)
    start_x = x0 + (width - total_w) // 2
    for idx, bit in enumerate(bits):
        if bit == '1':
            bx = start_x + idx * bar_w
            draw.rectangle((bx, y0, bx + bar_w - 1, y0 + height), fill=(24, 24, 27))


def generate_part_image(filepath, thumb_path, gallery_thumb_path, part_number, barcode, category, description, color_hex, icon_kind):
    """Generate a 384x384 part card PNG plus 128x128 part and gallery thumbnails."""
    img = Image.new('RGB', (384, 384), color=(248, 250, 252))
    draw = ImageDraw.Draw(img)
    accent = _hex_to_rgb(color_hex)

    # Top header banner
    draw.rectangle((0, 0, 384, 62), fill=accent)
    font_header = _load_font(22)
    font_sub = _load_font(16)
    font_small = _load_font(14)

    draw.text((16, 12), part_number, fill=(255, 255, 255), font=font_header)
    draw.text((16, 38), category.upper(), fill=_tint(accent, 0.72), font=font_small)

    # Center illustration area
    draw.rounded_rectangle((24, 78, 360, 240), radius=14, fill=(255, 255, 255), outline=(226, 232, 240), width=2)
    _draw_category_icon(draw, icon_kind, accent, 192, 159, r=54)

    # Truncated description line
    short_desc = description if len(description) <= 38 else description[:35] + '...'
    draw.text((24, 252), short_desc, fill=(30, 41, 59), font=font_sub)

    # Visual barcode strip + barcode label
    draw.rounded_rectangle((24, 282, 360, 368), radius=10, fill=(255, 255, 255), outline=(203, 213, 225), width=2)
    _draw_barcode_bars(draw, barcode, 40, 294, 304, 42)
    draw.text((140, 342), barcode, fill=(15, 23, 42), font=font_small)

    img.save(filepath, 'PNG')

    # Save 128x128 thumbnails for both part thumbnail and gallery view
    thumb = img.copy()
    thumb.thumbnail((128, 128))
    thumb.save(thumb_path, 'PNG')
    thumb.save(gallery_thumb_path, 'PNG')


def _cleanup_old_seed_images(upload_dir, thumb_dir):
    for pattern in (
        os.path.join(upload_dir, 'seed_part_*.png'),
        os.path.join(thumb_dir, 'thumb_*_seed_part_*.png'),
    ):
        for path in glob.glob(pattern):
            try:
                os.remove(path)
            except OSError:
                pass


def seed_database(db_path=DEFAULT_DB_PATH, upload_dir=DEFAULT_UPLOAD_DIR, thumb_dir=DEFAULT_THUMB_DIR,
                  count=100, seed=42, clean_images=True):
    rng = random.Random(seed)

    os.makedirs(upload_dir, exist_ok=True)
    os.makedirs(thumb_dir, exist_ok=True)
    if clean_images:
        _cleanup_old_seed_images(upload_dir, thumb_dir)

    # Initialize fresh schema via part_lister.database.init_db
    db_mod.DATABASE_PATH = db_path
    db_mod.init_db()

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    cur.execute('PRAGMA foreign_keys = ON')

    # 1. Seed customers
    customer_ids = []
    for cust in SAMPLE_CUSTOMERS:
        cur.execute(
            'INSERT INTO customers (name, email, phone, address, notes) VALUES (?, ?, ?, ?, ?)',
            cust,
        )
        customer_ids.append(cur.lastrowid)

    # 2. Seed `count` parts with images, thumbnails, attachments, and audit logs
    category_names = list(CATEGORIES.keys())
    part_ids_by_cat = {cat: [] for cat in category_names}
    all_part_ids = []
    low_stock_count = 0

    aisles = ['A', 'B', 'C', 'D', 'E', 'F']
    sizes = [3, 4, 5, 6, 8, 10, 12, 16, 20]
    lengths = [10, 12, 16, 20, 25, 30, 40, 50, 60, 75, 100]
    ods = [8, 10, 12, 16, 20, 25, 30, 35, 40, 50]
    widths = [6, 9, 10, 12, 15, 20, 25]
    teeth = [16, 20, 24, 30, 36, 40, 48, 60]
    chains = [25, 35, 40, 50, 60]
    revs = ['A', 'B', 'C', 'D']

    for i in range(1, count + 1):
        category = category_names[(i - 1) % len(category_names)]
        prefix, color_hex, icon_kind, uoms, suppliers, templates = CATEGORIES[category]

        barcode = f'PL-{10000 + i}'
        part_number = f'{prefix}-{i:04d}'
        template = templates[(i - 1) // len(category_names) % len(templates)]
        description = template.format(
            s=rng.choice(sizes),
            l=rng.choice(lengths),
            od=rng.choice(ods),
            w=rng.choice(widths),
            t=rng.choice(teeth),
            c=rng.choice(chains),
            d=rng.randint(1, 9),
            rev=rng.choice(revs),
        )

        uom = rng.choice(uoms)
        location = f'{rng.choice(aisles)}-{rng.randint(1, 18):02d}'

        # Determine part type & supplier/customer
        customer_id = None
        if category == 'Raw Material':
            part_type = 'Raw Material'
            supplier_name = rng.choice(suppliers)
        elif category == 'Assemblies':
            part_type = 'Assembly' if i % 2 == 0 else 'Manufactured'
            supplier_name = rng.choice(suppliers)
        elif i % 10 == 0:
            part_type = 'Customer Supplied'
            customer_id = rng.choice(customer_ids)
            supplier_name = ''
        else:
            part_type = 'Purchased'
            supplier_name = rng.choice(suppliers)

        # Realistic stock & reorder levels (~18% low stock or out of stock)
        reorder_level = rng.choice([0, 5, 10, 15, 20, 25])
        if i % 6 == 0 and reorder_level > 0:
            stock_quantity = rng.randint(0, reorder_level)
            low_stock_count += 1
        elif i % 17 == 0:
            reorder_level = 10
            stock_quantity = 0
            low_stock_count += 1
        else:
            stock_quantity = rng.randint(max(reorder_level + 5, 8), 150)

        notes = rng.choice([
            '',
            'Standard stocked item.',
            'Verify tolerance on incoming inspection.',
            'Store in dry bin.',
            'Preferred vendor part — 3-day lead time.',
            'RoHS compliant.',
        ])

        cur.execute(
            '''
            INSERT INTO parts (
                barcode, description, part_number, uom, supplier_name,
                category, location, stock_quantity, reorder_level,
                part_type, customer_id, thumbnail, notes
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''',
            [
                barcode, description, part_number, uom, supplier_name,
                category, location, stock_quantity, reorder_level,
                part_type, customer_id, None, notes,
            ],
        )
        part_id = cur.lastrowid
        all_part_ids.append(part_id)
        part_ids_by_cat[category].append(part_id)

        # Generate upload image + part thumbnail + gallery thumbnail
        image_filename = f'seed_part_{i:03d}.png'
        thumb_filename = f'thumb_{part_id}_{image_filename}'
        gallery_thumb_filename = f'thumb_gallery_{image_filename}'

        generate_part_image(
            filepath=os.path.join(upload_dir, image_filename),
            thumb_path=os.path.join(thumb_dir, thumb_filename),
            gallery_thumb_path=os.path.join(thumb_dir, gallery_thumb_filename),
            part_number=part_number,
            barcode=barcode,
            category=category,
            description=description,
            color_hex=color_hex,
            icon_kind=icon_kind,
        )

        cur.execute('UPDATE parts SET thumbnail = ? WHERE id = ?', [thumb_filename, part_id])
        cur.execute(
            'INSERT INTO attachments (part_id, filename, filepath) VALUES (?, ?, ?)',
            [part_id, image_filename, image_filename],
        )
        cur.execute(
            'INSERT INTO audit_log (part_id, action, details) VALUES (?, ?, ?)',
            [part_id, 'Created', f'Seeded test part {part_number} ({barcode})'],
        )

    # 3. Wire up BOM components for Assembly/Manufactured parts
    component_pool = (
        part_ids_by_cat['Fasteners']
        + part_ids_by_cat['Bearings & Bushings']
        + part_ids_by_cat['Belts & Pulleys']
        + part_ids_by_cat['Seals & Gaskets']
    )
    for asm_id in part_ids_by_cat['Assemblies']:
        if len(component_pool) >= 3:
            chosen = rng.sample(component_pool, k=rng.randint(2, 4))
            for child_id in chosen:
                cur.execute(
                    'INSERT INTO bom_components (parent_part_id, child_part_id, quantity_required) VALUES (?, ?, ?)',
                    [asm_id, child_id, rng.choice([1, 2, 4])],
                )

    # 4. Populate Default List + 2 sample pick lists
    default_list_id = cur.execute("SELECT id FROM lists WHERE name = 'Default List'").fetchone()['id']
    if len(all_part_ids) >= 5:
        for pid in all_part_ids[:5]:
            cur.execute(
                'INSERT INTO list_items (list_id, part_id, quantity) VALUES (?, ?, ?)',
                [default_list_id, pid, rng.randint(1, 6)],
            )

    extra_lists = [
        ('Morning Conveyor PM', all_part_ids[5:11]),
        ('Assembly Bench Kit', all_part_ids[11:16]),
    ]
    for list_name, pids in extra_lists:
        cur.execute('INSERT INTO lists (name) VALUES (?)', [list_name])
        lid = cur.lastrowid
        for pid in pids:
            cur.execute(
                'INSERT INTO list_items (list_id, part_id, quantity) VALUES (?, ?, ?)',
                [lid, pid, rng.randint(1, 5)],
            )

    # 5. Seed sample work orders with tasks, task_parts, and labor logs
    sample_wos = [
        (
            'Line 2 Conveyor Belt & Bearing PM',
            'Replace worn drive belt, inspect pillow block bearings, and tension idler pulleys.',
            customer_ids[0],
            'In Progress',
            [
                ('Remove guards and inspect roller bearings', 'Complete'),
                ('Install replacement drive belt and tension', 'In Progress'),
                ('Test run conveyor and verify alignment', 'TBD'),
            ],
            [(1.5, 'Disassembled safety guards and inspected bearings'), (1.0, 'Pulled spare belts from warehouse')],
        ),
        (
            'Pneumatic Press Actuator Rebuild',
            'Rebuild main air cylinder with fresh seals and replace solenoid valve.',
            customer_ids[1],
            'Open',
            [
                ('Bleed air supply and remove actuator cylinder', 'TBD'),
                ('Replace O-rings, wiper seals, and solenoid valve', 'TBD'),
            ],
            [(0.5, 'Initial inspection and parts list scoping')],
        ),
        (
            'Prototype Sensor Bracket Assembly Batch',
            'Assemble 5 sensor bracket kits for customer pilot run.',
            customer_ids[2],
            'Completed',
            [
                ('Kit fasteners and proximity sensors', 'Complete'),
                ('Assemble and bench-test 5 units', 'Complete'),
            ],
            [(2.25, 'Kitted and assembled all 5 brackets'), (0.75, 'QA continuity and sensor trigger check')],
        ),
        (
            'Washdown Guard Latch Retrofit',
            'Upgrade enclosure latches and silicone gaskets on station 4.',
            customer_ids[3],
            'Closed',
            [
                ('Replace latches and perimeter gasket', 'Complete'),
            ],
            [(1.25, 'Completed retrofit and signed off with plant maintenance')],
        ),
    ]

    for idx, (title, desc, cid, status, tasks, logs) in enumerate(sample_wos):
        cur.execute(
            'INSERT INTO work_orders (title, description, customer_id, status) VALUES (?, ?, ?, ?)',
            [title, desc, cid, status],
        )
        wo_id = cur.lastrowid

        for t_idx, (t_desc, t_status) in enumerate(tasks):
            cur.execute(
                'INSERT INTO work_order_tasks (work_order_id, description, status) VALUES (?, ?, ?)',
                [wo_id, t_desc, t_status],
            )
            task_id = cur.lastrowid
            # Attach 1-2 parts per task from our seeded inventory
            if len(all_part_ids) >= 20:
                offset = (idx * 5 + t_idx * 2) % (len(all_part_ids) - 2)
                for pid in all_part_ids[offset:offset + 2]:
                    cur.execute(
                        'INSERT INTO task_parts (task_id, part_id, quantity) VALUES (?, ?, ?)',
                        [task_id, pid, rng.randint(1, 4)],
                    )

        for hours, log_desc in logs:
            cur.execute(
                'INSERT INTO work_order_logs (work_order_id, labor_time, description) VALUES (?, ?, ?)',
                [wo_id, hours, log_desc],
            )

    conn.commit()
    conn.close()

    return {
        'db_path': db_path,
        'parts': count,
        'low_stock': low_stock_count,
        'customers': len(customer_ids),
        'lists': 1 + len(extra_lists),
        'work_orders': len(sample_wos),
        'upload_dir': upload_dir,
        'thumb_dir': thumb_dir,
    }


def main():
    parser = argparse.ArgumentParser(
        description='Initialize a test Part Lister SQLite DB with generated parts, barcodes, descriptions, and thumbnails.'
    )
    parser.add_argument('--count', type=int, default=100, help='Number of parts to seed (default: 100)')
    parser.add_argument('--db', default=DEFAULT_DB_PATH, help=f'Path to SQLite DB file (default: {DEFAULT_DB_PATH})')
    parser.add_argument('--upload-dir', default=DEFAULT_UPLOAD_DIR, help='Directory for generated part images')
    parser.add_argument('--thumb-dir', default=DEFAULT_THUMB_DIR, help='Directory for generated thumbnails')
    parser.add_argument('--seed', type=int, default=42, help='Random seed for reproducible data (default: 42)')
    parser.add_argument('--keep-images', action='store_true', help='Do not remove previous seed_part_*.png files before seeding')
    args = parser.parse_args()

    stats = seed_database(
        db_path=os.path.abspath(args.db),
        upload_dir=os.path.abspath(args.upload_dir),
        thumb_dir=os.path.abspath(args.thumb_dir),
        count=args.count,
        seed=args.seed,
        clean_images=not args.keep_images,
    )
    print(
        f"Seeded {stats['parts']} parts ({stats['low_stock']} low/out-of-stock), "
        f"{stats['customers']} customers, {stats['lists']} pick lists, and "
        f"{stats['work_orders']} work orders into {stats['db_path']}."
    )
    print(f"Images written to:     {stats['upload_dir']}")
    print(f"Thumbnails written to: {stats['thumb_dir']}")


if __name__ == '__main__':
    main()
