from pathlib import Path
import sqlite3

DB_PATH = Path("data/meridian.db")


def seed_database(db_path: Path = DB_PATH) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        db_path.unlink()

    conn = sqlite3.connect(db_path)
    cur = conn.cursor()

    # 1. Live Product Catalog & Inventory
    cur.execute(
        """
        CREATE TABLE catalog_inventory (
            sku TEXT PRIMARY KEY,
            legacy_sku TEXT,
            name TEXT NOT NULL,
            category TEXT NOT NULL,
            unit TEXT NOT NULL,
            pressure_rating TEXT,
            unit_price_usd REAL NOT NULL,
            stock_qty INTEGER NOT NULL,
            warehouse TEXT NOT NULL,
            restock_eta TEXT
        )
        """
    )

    products = [
        ("MS-VLV-0200", "VLV-200", "2-inch Lead-Free Brass Ball Valve, Full Port NPT", "valves", "each", "600 WOG", 42.75, 185, "Columbus-OH", None),
        ("MS-VLV-0310", "VLV-310", "3-inch Stainless Steel 316 Gate Valve, Flanged", "valves", "each", "300 PSI", 189.00, 0, "Columbus-OH", "2026-12-08"),
        ("MS-FIT-0404", "FIT-404", "4-inch Schedule 80 PVC 90-Degree Elbow", "fittings", "box_of_10", "280 PSI", 34.50, 420, "Dallas-TX", None),
        ("MS-PMP-0105", "PMP-105", "1.5 HP Cast Iron Centrifugal Booster Pump", "pumps", "each", "150 PSI", 640.00, 0, "Columbus-OH", "2026-12-05"),
        ("MS-GSK-0050", "GSK-050", "2-inch Spiral Wound 316SS/Graphite Flange Gasket", "gaskets", "pack_of_25", "900 Class", 58.00, 95, "Dallas-TX", None),
        ("MS-LUB-0032", "LUB-032", "Synthetic Hydraulic Compressor Oil ISO VG 32 (5-Gal Pail)", "lubricants", "pail", "N/A", 112.00, 64, "Chicago-IL", None),
    ]
    cur.executemany(
        """
        INSERT INTO catalog_inventory
        (sku, legacy_sku, name, category, unit, pressure_rating, unit_price_usd, stock_qty, warehouse, restock_eta)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        products,
    )

    # 2. Live Customer Orders
    cur.execute(
        """
        CREATE TABLE orders (
            order_id TEXT PRIMARY KEY,
            customer_name TEXT NOT NULL,
            status TEXT NOT NULL,
            carrier TEXT,
            tracking_number TEXT,
            order_date TEXT NOT NULL,
            promised_delivery_date TEXT NOT NULL,
            days_delayed INTEGER NOT NULL,
            notes TEXT
        )
        """
    )

    cur.execute(
        """
        CREATE TABLE order_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            order_id TEXT NOT NULL,
            sku TEXT NOT NULL,
            qty INTEGER NOT NULL,
            unit_price_usd REAL NOT NULL,
            FOREIGN KEY (order_id) REFERENCES orders(order_id)
        )
        """
    )

    orders = [
        (
            "MS-10422",
            "Northstar Mechanical LLC",
            "in_transit",
            "Old Dominion Freight Line",
            "ODFL-88492011",
            "2026-11-24",
            "2026-12-01",
            0,
            "Departed Columbus hub; on schedule for tomorrow afternoon delivery.",
        ),
        (
            "MS-10388",
            "Apex Industries",
            "delayed_backorder",
            "FedEx Freight",
            "FXF-55019283",
            "2026-11-16",
            "2026-11-22",
            8,
            "Delayed 8 days waiting on backordered 3-inch 316SS Gate Valves.",
        ),
        (
            "MS-10395",
            "Apex Industries",
            "delayed_backorder",
            "XPO Logistics",
            "XPO-77120499",
            "2026-11-18",
            "2026-11-24",
            6,
            "Delayed 6 days due to pump inventory shortage at Columbus warehouse.",
        ),
        (
            "MS-10410",
            "Apex Industries",
            "delivered",
            "UPS Ground",
            "1Z999AA10123456784",
            "2026-11-20",
            "2026-11-25",
            0,
            "Delivered on time; signed at receiving dock.",
        ),
    ]
    cur.executemany(
        """
        INSERT INTO orders
        (order_id, customer_name, status, carrier, tracking_number, order_date, promised_delivery_date, days_delayed, notes)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        orders,
    )

    items = [
        ("MS-10422", "MS-VLV-0200", 60, 42.75),
        ("MS-10422", "MS-GSK-0050", 10, 58.00),
        ("MS-10388", "MS-VLV-0310", 12, 189.00),
        ("MS-10395", "MS-PMP-0105", 4, 640.00),
        ("MS-10410", "MS-FIT-0404", 25, 34.50),
    ]
    cur.executemany(
        "INSERT INTO order_items (order_id, sku, qty, unit_price_usd) VALUES (?, ?, ?, ?)",
        items,
    )

    conn.commit()
    conn.close()
    print(f"Seeded {db_path} with {len(products)} SKUs and {len(orders)} orders.")


if __name__ == "__main__":
    seed_database()
