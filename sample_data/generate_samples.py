"""Generate synthetic sample datasets for QueryLens:
1. sample_data/messy_sales.xlsx (multi-sheet messy workbook with title banners & currency strings)
2. sample_data/ecommerce.sqlite (3-table relational database: customers, products, orders)
"""

from __future__ import annotations

import random
import sqlite3
from datetime import date, timedelta
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

SAMPLE_DIR = Path(__file__).resolve().parent


def format_inr(amount: float) -> str:
    """Format a number in Indian rupee string notation (e.g. ₹1,25,000 or ₹1,25,000.50)."""
    neg = amount < 0
    amount = abs(amount)
    whole = int(amount)
    frac = round(amount - whole, 2)
    s = str(whole)
    if len(s) > 3:
        last3 = s[-3:]
        rest = s[:-3]
        groups = []
        while len(rest) > 2:
            groups.insert(0, rest[-2:])
            rest = rest[:-2]
        if rest:
            groups.insert(0, rest)
        formatted = ",".join(groups) + "," + last3
    else:
        formatted = s
    if frac > 0:
        formatted += f"{frac:.2f}"[1:]
    return f"{'-' if neg else ''}₹{formatted}"


def generate_messy_sales_xlsx(output_path: Path) -> None:
    """Create a realistic messy multi-sheet Excel workbook."""
    rng = random.Random(42)
    wb = Workbook()

    # Sheet 1: Sales Transactions (with merged banner, subtitle, blank row, currency & % strings)
    ws1 = wb.active
    ws1.title = "Sales Transactions"

    ws1.merge_cells("A1:I1")
    ws1["A1"] = "ACME INDIA RETAIL — FY 2025 QUARTERLY SALES REPORT"
    ws1["A1"].font = Font(size=14, bold=True, color="FFFFFF")
    ws1["A1"].fill = PatternFill("solid", fgColor="1E3A8A")
    ws1["A1"].alignment = Alignment(horizontal="center")

    ws1["A2"] = "Prepared by Finance Ops | All monetary values in INR"
    ws1["A2"].font = Font(italic=True, color="475569")

    # Row 3 intentionally left blank

    headers1 = [
        "Order ID",
        "Order Date",
        "Region",
        "Category",
        "Product Name",
        "Units Sold",
        "Gross Revenue (₹)",
        "Discount %",
        "Net Revenue (₹)",
    ]
    ws1.append([])  # Row 3 blank
    ws1.append(headers1)  # Row 4 headers

    regions = ["North", "South", "East", "West"]
    catalog = [
        ("Electronics", "ProBook Laptop 15", 62500),
        ("Electronics", "NoiseCancel Headphones", 8500),
        ("Electronics", "4K Ultra Monitor", 28000),
        ("Furniture", "ErgoMesh Office Chair", 14500),
        ("Furniture", "Standing Desk Pro", 32000),
        ("Office Supplies", "Laser Toner Pack", 4200),
        ("Office Supplies", "Smart Whiteboard", 19500),
    ]

    start_date = date(2025, 1, 5)
    for idx in range(1, 49):
        order_dt = start_date + timedelta(days=(idx - 1) * 7 + rng.randint(0, 4))
        region = regions[(idx - 1) % len(regions)]
        category, product, unit_price = rng.choice(catalog)
        units = rng.randint(1, 12)
        gross = float(unit_price * units)
        discount = rng.choice([0.0, 5.0, 10.0, 12.5, 15.0])
        net = round(gross * (1 - discount / 100.0), 2)

        # Mix ISO date strings and DD-MMM-YYYY strings across rows for realistic messiness
        date_str = (
            order_dt.strftime("%Y-%m-%d")
            if idx % 3 != 0
            else order_dt.strftime("%d-%b-%Y")
        )

        ws1.append(
            [
                f"ORD-{1000 + idx}",
                date_str,
                region,
                category,
                product,
                units,
                format_inr(gross),
                f"{discount:.1f}%" if discount % 1 else f"{int(discount)}%",
                format_inr(net),
            ]
        )

    # Sheet 2: Regional Targets
    ws2 = wb.create_sheet(title="Regional Targets")
    ws2.merge_cells("A1:E1")
    ws2["A1"] = "FY 2025 REGIONAL REVENUE TARGETS"
    ws2["A1"].font = Font(size=13, bold=True)
    # Row 2 blank
    ws2.append([])
    ws2.append(["Region", "Quarter", "Target Revenue (₹)", "Sales Lead", "Target Attainment %"])

    leads = {
        "North": "Aarav Sharma",
        "South": "Priya Nair",
        "East": "Rohan Das",
        "West": "Meera Kulkarni",
    }
    base_targets = {"North": 1200000, "South": 1350000, "East": 900000, "West": 1500000}

    for q_idx, quarter in enumerate(["Q1", "Q2", "Q3", "Q4"], start=1):
        for region in regions:
            target = base_targets[region] + q_idx * 75000
            attainment = round(rng.uniform(82.0, 114.5), 1)
            ws2.append(
                [
                    region,
                    quarter,
                    format_inr(target),
                    leads[region],
                    f"{attainment}%",
                ]
            )

    wb.save(output_path)


def generate_ecommerce_sqlite(output_path: Path) -> None:
    """Create a 3-table ecommerce SQLite database: customers, products, orders."""
    if output_path.exists():
        output_path.unlink()

    rng = random.Random(42)
    conn = sqlite3.connect(output_path)
    cur = conn.cursor()

    cur.executescript(
        """
        CREATE TABLE customers (
            customer_id INTEGER PRIMARY KEY,
            full_name TEXT NOT NULL,
            email TEXT NOT NULL UNIQUE,
            city TEXT NOT NULL,
            country TEXT NOT NULL,
            segment TEXT NOT NULL,
            signup_date TEXT NOT NULL
        );

        CREATE TABLE products (
            product_id INTEGER PRIMARY KEY,
            product_name TEXT NOT NULL,
            category TEXT NOT NULL,
            sub_category TEXT NOT NULL,
            unit_price REAL NOT NULL,
            cost_price REAL NOT NULL
        );

        CREATE TABLE orders (
            order_id INTEGER PRIMARY KEY,
            customer_id INTEGER NOT NULL,
            product_id INTEGER NOT NULL,
            order_date TEXT NOT NULL,
            quantity INTEGER NOT NULL,
            discount_pct REAL NOT NULL,
            total_amount REAL NOT NULL,
            order_status TEXT NOT NULL,
            payment_method TEXT NOT NULL,
            FOREIGN KEY (customer_id) REFERENCES customers(customer_id),
            FOREIGN KEY (product_id) REFERENCES products(product_id)
        );
        """
    )

    first_names = [
        "Aarav", "Ananya", "Vikram", "Sneha", "Kabir", "Ishita", "Rohan", "Neha",
        "Siddharth", "Pooja", "Arjun", "Kavya", "Dev", "Riya", "Aditya", "Tara",
    ]
    last_names = [
        "Mehta", "Patel", "Verma", "Nair", "Iyer", "Kapoor", "Joshi", "Rao",
        "Singh", "Desai", "Kulkarni", "Bhat",
    ]
    locations = [
        ("Bengaluru", "India"),
        ("Mumbai", "India"),
        ("Delhi", "India"),
        ("Hyderabad", "India"),
        ("Pune", "India"),
        ("Singapore", "Singapore"),
        ("London", "UK"),
    ]
    segments = ["Consumer", "Corporate", "Home Office"]

    customers = []
    for cid in range(1, 51):
        fn = rng.choice(first_names)
        ln = rng.choice(last_names)
        city, country = rng.choice(locations)
        segment = rng.choice(segments)
        signup = date(2023, 1, 1) + timedelta(days=rng.randint(0, 500))
        customers.append(
            (
                cid,
                f"{fn} {ln}",
                f"{fn.lower()}.{ln.lower()}{cid}@example.com",
                city,
                country,
                segment,
                signup.isoformat(),
            )
        )
    cur.executemany("INSERT INTO customers VALUES (?, ?, ?, ?, ?, ?, ?)", customers)

    products = [
        (1, "Quantum Laptop 14", "Electronics", "Computers", 1150.0, 820.0),
        (2, "Aero Wireless Mouse", "Electronics", "Accessories", 45.0, 18.0),
        (3, "Mechanical Keyboard Pro", "Electronics", "Accessories", 130.0, 62.0),
        (4, "UltraWide 34 Monitor", "Electronics", "Displays", 540.0, 360.0),
        (5, "Studio ANC Earbuds", "Electronics", "Audio", 180.0, 85.0),
        (6, "USB-C Docking Hub", "Electronics", "Accessories", 95.0, 40.0),
        (7, "ErgoMesh Task Chair", "Furniture", "Seating", 320.0, 185.0),
        (8, "Dual-Motor Standing Desk", "Furniture", "Desks", 590.0, 350.0),
        (9, "Modular Bookshelf", "Furniture", "Storage", 210.0, 120.0),
        (10, "LED Architect Lamp", "Furniture", "Lighting", 75.0, 32.0),
        (11, "Premium Fountain Pen", "Office Supplies", "Writing", 35.0, 12.0),
        (12, "Hardcover Dot Journal", "Office Supplies", "Paper", 22.0, 7.0),
        (13, "Smart Reusable Notebook", "Office Supplies", "Paper", 42.0, 18.0),
        (14, "Ergonomic Footrest", "Furniture", "Accessories", 55.0, 24.0),
        (15, "4K Webcam Studio", "Electronics", "Video", 160.0, 78.0),
    ]
    cur.executemany("INSERT INTO products VALUES (?, ?, ?, ?, ?, ?)", products)

    statuses = ["Delivered", "Delivered", "Delivered", "Shipped", "Processing", "Returned"]
    payments = ["Card", "UPI", "NetBanking", "Wallet"]
    price_map = {p[0]: p[4] for p in products}

    orders = []
    for oid in range(1, 201):
        cid = rng.randint(1, 50)
        pid = rng.randint(1, 15)
        order_dt = date(2024, 1, 1) + timedelta(days=rng.randint(0, 600))
        qty = rng.randint(1, 6)
        disc = rng.choice([0.0, 5.0, 10.0, 15.0, 20.0])
        total = round(price_map[pid] * qty * (1 - disc / 100.0), 2)
        orders.append(
            (
                oid,
                cid,
                pid,
                order_dt.isoformat(),
                qty,
                disc,
                total,
                rng.choice(statuses),
                rng.choice(payments),
            )
        )
    cur.executemany("INSERT INTO orders VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", orders)

    conn.commit()
    conn.close()


def generate_enterprise_saas_sqlite(output_path: Path) -> None:
    """Create a complex 6-table B2B SaaS database with nullable dates, self-joins, and multi-hop FKs."""
    if output_path.exists():
        output_path.unlink()

    rng = random.Random(2026)
    conn = sqlite3.connect(output_path)
    cur = conn.cursor()

    cur.executescript(
        """
        CREATE TABLE sales_reps (
            rep_id INTEGER PRIMARY KEY,
            rep_name TEXT NOT NULL,
            manager_id INTEGER,
            region TEXT NOT NULL,
            quota_usd REAL NOT NULL,
            FOREIGN KEY (manager_id) REFERENCES sales_reps(rep_id)
        );

        CREATE TABLE accounts (
            account_id INTEGER PRIMARY KEY,
            company_name TEXT NOT NULL,
            industry TEXT NOT NULL,
            region TEXT NOT NULL,
            tier TEXT NOT NULL,
            owner_rep_id INTEGER NOT NULL,
            created_at DATE NOT NULL,
            FOREIGN KEY (owner_rep_id) REFERENCES sales_reps(rep_id)
        );

        CREATE TABLE subscriptions (
            subscription_id INTEGER PRIMARY KEY,
            account_id INTEGER NOT NULL,
            plan_name TEXT NOT NULL,
            mrr_usd REAL NOT NULL,
            billing_cycle TEXT NOT NULL,
            status TEXT NOT NULL,
            start_date DATE NOT NULL,
            churn_date DATE,
            FOREIGN KEY (account_id) REFERENCES accounts(account_id)
        );

        CREATE TABLE invoices (
            invoice_id INTEGER PRIMARY KEY,
            subscription_id INTEGER NOT NULL,
            account_id INTEGER NOT NULL,
            issued_date DATE NOT NULL,
            due_date DATE NOT NULL,
            paid_date DATE,
            subtotal_usd REAL NOT NULL,
            tax_usd REAL NOT NULL,
            discount_usd REAL NOT NULL,
            total_usd REAL NOT NULL,
            payment_status TEXT NOT NULL,
            FOREIGN KEY (subscription_id) REFERENCES subscriptions(subscription_id),
            FOREIGN KEY (account_id) REFERENCES accounts(account_id)
        );

        CREATE TABLE support_tickets (
            ticket_id INTEGER PRIMARY KEY,
            account_id INTEGER NOT NULL,
            created_date DATE NOT NULL,
            resolved_date DATE,
            priority TEXT NOT NULL,
            category TEXT NOT NULL,
            csat_score INTEGER,
            FOREIGN KEY (account_id) REFERENCES accounts(account_id)
        );

        CREATE TABLE product_usage_monthly (
            usage_id INTEGER PRIMARY KEY,
            account_id INTEGER NOT NULL,
            usage_month DATE NOT NULL,
            active_users INTEGER NOT NULL,
            api_calls INTEGER NOT NULL,
            storage_gb REAL NOT NULL,
            FOREIGN KEY (account_id) REFERENCES accounts(account_id)
        );
        """
    )

    regions = ["AMER", "EMEA", "APAC", "LATAM"]
    # 4 regional managers + 12 AEs
    reps = [
        (1, "Maya Lin", None, "AMER", 450000.0),
        (2, "Liam O'Connor", None, "EMEA", 400000.0),
        (3, "Kenji Sato", None, "APAC", 350000.0),
        (4, "Sofia Alvarez", None, "LATAM", 250000.0),
    ]
    rep_names = [
        "Ethan Brooks", "Priya Sharma", "Noah Kim", "Chloe Martin",
        "Lucas Silva", "Hannah Weber", "Arjun Rao", "Zoe Clark",
        "Mateo Cruz", "Nadia Ali", "Owen Reid", "Mei Chen",
    ]
    for idx, name in enumerate(rep_names, start=5):
        mgr_id = ((idx - 5) % 4) + 1
        reg = regions[(idx - 5) % 4]
        quota = rng.choice([180000.0, 220000.0, 260000.0, 300000.0])
        reps.append((idx, name, mgr_id, reg, quota))
    cur.executemany("INSERT INTO sales_reps VALUES (?, ?, ?, ?, ?)", reps)

    industries = ["FinTech", "HealthTech", "E-Commerce", "Logistics", "SaaS", "Media"]
    tiers = ["Enterprise", "Mid-Market", "SMB"]
    prefixes = ["Apex", "Nova", "Vertex", "Pulse", "Stratos", "Cobalt", "Helix", "Orbit", "Lumen", "Kinetix"]
    suffixes = ["Labs", "Systems", "Corp", "Cloud", "Dynamics", "Works", "Group", "AI", "Data", "Global"]

    accounts = []
    for aid in range(1, 101):
        reg = rng.choice(regions)
        region_reps = [r[0] for r in reps if r[3] == reg and r[2] is not None]
        owner_id = rng.choice(region_reps)
        tier = rng.choices(tiers, weights=[0.25, 0.40, 0.35])[0]
        created = date(2023, 1, 1) + timedelta(days=rng.randint(0, 650))
        cname = f"{rng.choice(prefixes)} {rng.choice(suffixes)} {aid}"
        accounts.append((aid, cname, rng.choice(industries), reg, tier, owner_id, created.isoformat()))
    cur.executemany("INSERT INTO accounts VALUES (?, ?, ?, ?, ?, ?, ?)", accounts)

    plan_mrr = {"Starter": 299.0, "Growth": 899.0, "Scale": 2400.0, "Enterprise": 6500.0}
    subscriptions = []
    sub_id = 1
    for aid in range(1, 101):
        num_subs = 2 if aid % 5 == 0 else 1
        tier = accounts[aid - 1][4]
        for _ in range(num_subs):
            if tier == "Enterprise":
                plan = rng.choices(["Scale", "Enterprise"], weights=[0.3, 0.7])[0]
            elif tier == "Mid-Market":
                plan = rng.choices(["Growth", "Scale"], weights=[0.55, 0.45])[0]
            else:
                plan = rng.choices(["Starter", "Growth"], weights=[0.7, 0.3])[0]
            mrr = plan_mrr[plan] * rng.choice([0.9, 1.0, 1.15])
            cycle = rng.choice(["Monthly", "Monthly", "Annual"])
            status = rng.choices(["Active", "Churned", "Paused", "Trial"], weights=[0.66, 0.20, 0.08, 0.06])[0]
            start = date(2024, 1, 1) + timedelta(days=rng.randint(0, 480))
            churn_dt = (start + timedelta(days=rng.randint(45, 240))).isoformat() if status == "Churned" else None
            subscriptions.append((sub_id, aid, plan, round(mrr, 2), cycle, status, start.isoformat(), churn_dt))
            sub_id += 1
    cur.executemany("INSERT INTO subscriptions VALUES (?, ?, ?, ?, ?, ?, ?, ?)", subscriptions)

    invoices = []
    inv_id = 1
    for sid, aid, plan, mrr, cycle, status, start_s, _ in subscriptions:
        # Leave some Trial subscriptions with 0 invoices for anti-join testing
        if status == "Trial" and aid % 2 == 0:
            continue
        start_d = date.fromisoformat(start_s)
        n_inv = 2 if cycle == "Annual" else rng.randint(4, 9)
        for m_off in range(n_inv):
            issued = start_d + timedelta(days=30 * m_off)
            if issued > date(2025, 11, 30):
                break
            due = issued + timedelta(days=30)
            subtotal = round(mrr * (12 if cycle == "Annual" else 1), 2)
            discount = round(subtotal * rng.choice([0.0, 0.0, 0.05, 0.10]), 2)
            tax = round((subtotal - discount) * 0.08, 2)
            total = round(subtotal - discount + tax, 2)
            p_status = rng.choices(["Paid", "Overdue", "Pending", "Void"], weights=[0.74, 0.12, 0.09, 0.05])[0]
            paid = (issued + timedelta(days=rng.randint(2, 28))).isoformat() if p_status == "Paid" else None
            invoices.append((
                inv_id, sid, aid, issued.isoformat(), due.isoformat(), paid,
                subtotal, tax, discount, total, p_status
            ))
            inv_id += 1
    cur.executemany("INSERT INTO invoices VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", invoices)

    tickets = []
    t_cats = ["Billing", "API", "Onboarding", "Performance", "Security"]
    t_pris = ["P1-Critical", "P2-High", "P3-Medium", "P4-Low"]
    for tid in range(1, 421):
        aid = rng.randint(1, 100)
        # Leave accounts 95..100 without tickets for anti-join queries
        if aid >= 95:
            aid -= 10
        created = date(2024, 6, 1) + timedelta(days=rng.randint(0, 520))
        is_resolved = rng.random() < 0.82
        resolved = (created + timedelta(days=rng.randint(1, 18))).isoformat() if is_resolved else None
        csat = rng.choices([1, 2, 3, 4, 5], weights=[0.05, 0.10, 0.18, 0.35, 0.32])[0] if is_resolved and rng.random() < 0.78 else None
        tickets.append((
            tid, aid, created.isoformat(), resolved,
            rng.choices(t_pris, weights=[0.12, 0.25, 0.40, 0.23])[0],
            rng.choice(t_cats),
            csat,
        ))
    cur.executemany("INSERT INTO support_tickets VALUES (?, ?, ?, ?, ?, ?, ?)", tickets)

    usage_rows = []
    uid = 1
    months = [date(2025, m, 1).isoformat() for m in range(1, 7)]
    for aid in range(1, 101):
        tier = accounts[aid - 1][4]
        base_users = 120 if tier == "Enterprise" else (40 if tier == "Mid-Market" else 10)
        for m_str in months:
            users = max(1, int(base_users * rng.uniform(0.7, 1.4)))
            calls = users * rng.randint(450, 2200)
            storage = round(users * rng.uniform(1.2, 5.5), 2)
            usage_rows.append((uid, aid, m_str, users, calls, storage))
            uid += 1
    cur.executemany("INSERT INTO product_usage_monthly VALUES (?, ?, ?, ?, ?, ?)", usage_rows)

    conn.commit()
    conn.close()


if __name__ == "__main__":
    SAMPLE_DIR.mkdir(parents=True, exist_ok=True)
    generate_messy_sales_xlsx(SAMPLE_DIR / "messy_sales.xlsx")
    generate_ecommerce_sqlite(SAMPLE_DIR / "ecommerce.sqlite")
    generate_enterprise_saas_sqlite(SAMPLE_DIR / "enterprise_saas.sqlite")
    print(f"Generated sample datasets in {SAMPLE_DIR}")
