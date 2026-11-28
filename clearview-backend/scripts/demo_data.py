"""Generate a synthetic polymer-packaging dataset (CSV) with dates relative to today.

Usage: python scripts/demo_data.py [output_dir]
"""
import csv
import sys
from datetime import date, timedelta
from pathlib import Path


def generate(today: date | None = None) -> dict[str, tuple[list[str], list[list]]]:
    t = today or date.today()
    d = lambda n: (t + timedelta(days=n)).strftime("%d/%m/%Y")  # Indian dd/mm/yyyy
    return {
        "suppliers": (["Supplier Code", "Supplier Name", "City", "State", "Country", "Lead Time (days)", "Payment Terms", "OTD %"], [
            ["S1", "Gujarat Polymers Ltd", "Vadodara", "Gujarat", "India", 7, 30, 94],
            ["S2", "Haldia Petrochem Traders", "Haldia", "West Bengal", "India", 10, 45, 88],
            ["S3", "Vizag Resins Pvt Ltd", "Visakhapatnam", "Andhra Pradesh", "India", 12, 30, 91]]),
        "materials": (["Material Code", "Material", "Polymer Type", "UoM", "Current Stock", "Reorder Point", "Rate", "Primary Supplier", "Warehouse"], [
            ["HDPE-01", "HDPE Granules", "HDPE", "kg", 18000, 5000, 105, "S1", "Godown A"],
            ["PP-01", "PP Homopolymer", "Polypropylene", "kg", 40000, 8000, 98, "S2", "Godown A"],
            ["MB-01", "White Masterbatch", "Masterbatch", "kg", 2500, 500, 220, "S3", "Godown B"]]),
        "supplier_materials": (["Supplier", "Material", "Price", "MOQ", "Lead Time"], [
            ["S1", "HDPE-01", 105, 5000, 7], ["S2", "HDPE-01", 108, 2000, 10], ["S3", "HDPE-01", 111, 1000, 12],
            ["S2", "PP-01", 98, 5000, 10], ["S3", "PP-01", 101, 1000, 12], ["S3", "MB-01", 220, 200, 12]]),
        "products": (["SKU", "Product Name", "Type", "Selling Price"], [
            ["P-JAR", "Food Jar 500ml", "Food packaging", 14], ["P-BTL", "Pharma Bottle 100ml", "Pharma packaging", 9],
            ["P-FILM", "FMCG Wrapper Film", "FMCG packaging", 3.5]]),
        "bom": (["Product", "Material", "Qty per Unit", "Wastage %"], [
            ["P-JAR", "HDPE-01", 0.045, 2], ["P-BTL", "HDPE-01", 0.03, 2], ["P-JAR", "MB-01", 0.002, 0], ["P-FILM", "PP-01", 0.02, 3]]),
        "production": (["Batch", "Product", "Qty", "Start", "End", "Machine", "Status"], [
            ["B-101", "P-JAR", 500000, d(1), d(25), "Line 1", "Planned"],
            ["B-102", "P-BTL", 300000, d(2), d(28), "Line 2", "Planned"],
            ["B-103", "P-FILM", 900000, d(1), d(30), "Line 3", "In progress"]]),
        "orders": (["Order No", "Customer", "Product", "Qty", "Rate", "Order Date", "Delivery Date", "Status"], [
            ["SO-1", "Tasty Foods Ltd", "P-JAR", 200000, 14, d(-5), d(15), "Confirmed"],
            ["SO-2", "Tasty Foods Ltd", "P-JAR", 250000, 14, d(-2), d(32), "Confirmed"],
            ["SO-3", "MediPharma Distributors", "P-BTL", 200000, 9, d(-3), d(35), "Confirmed"],
            ["SO-4", "QuickMart FMCG", "P-FILM", 600000, 3.5, d(-1), d(40), "Pending"]]),
        "purchase_orders": (["PO", "Vendor", "Item", "Qty", "ETA", "Status"], [["PO-77", "S2", "PP-01", 10000, d(12), "Placed"]]),
    }


def write(out: Path, today: date | None = None) -> None:
    out.mkdir(parents=True, exist_ok=True)
    for name, (head, rows) in generate(today).items():
        with open(out / f"{name}.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(head)
            w.writerows(rows)


if __name__ == "__main__":
    dest = Path(sys.argv[1] if len(sys.argv) > 1 else "demo_data")
    write(dest)
    print(f"Wrote {len(generate())} CSV files to {dest}/")
