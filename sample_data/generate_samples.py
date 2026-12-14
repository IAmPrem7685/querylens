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


if __name__ == "__main__":
    SAMPLE_DIR.mkdir(parents=True, exist_ok=True)
    generate_messy_sales_xlsx(SAMPLE_DIR / "messy_sales.xlsx")
    generate_ecommerce_sqlite(SAMPLE_DIR / "ecommerce.sqlite")
    print(f"Generated sample datasets in {SAMPLE_DIR}")
