from pathlib import Path

POLICIES_DIR = Path("policies")
POLICIES_DIR.mkdir(exist_ok=True)

DOCS = {
    "returns.md": """# Meridian Supply Co. — General Return & Restocking Policy

## 1. Standard Return Eligibility Window
Meridian Supply Co. accepts returns on unopened, unused, non-custom stock items within **30 calendar days** of the original delivery date. All returned items must remain in original manufacturer packaging with intact barcode labels and lot tags. Custom-cut hoses, opened chemical drums, and special-order electrical assemblies are final sale and ineligible for return unless delivered defective.

To initiate a return, customers must request a Return Merchandise Authorization (RMA) number from Customer Operations prior to shipping goods back to our regional distribution center. Packages arriving at our receiving dock without an active RMA number clearly marked on the outer carton will be refused at the carrier's expense.

## 2. Restocking Fees by Product Category
Returned stock items that are not the result of a Meridian shipping error or manufacturing defect are subject to inspection and restocking deductions based on product class:
- **Standard Fasteners, PPE & Hand Tools:** 10% restocking fee if returned within 15 days; 15% restocking fee between days 16 and 30.
- **Valves, Fittings & Pneumatic Components:** 15% restocking fee across the entire 30-day window.
- **Hydraulic Equipment & Material Handling Units (Pallet Jacks, Lift Tables):** 20% restocking fee plus mandatory hydraulic pressure inspection fee of $45.00 per unit.
- **Opened-Box Electronics & Auto-Darkening Welding Helmets:** 25% restocking and sanitization fee.

## 3. Damaged Freight & Short-Shipment Claims
Customers must inspect all palletized and parcel deliveries upon arrival before signing the carrier Proof of Delivery (POD). Visible carton crushing, leaking fluid, or broken tamper seals must be noted explicitly on the driver's bill of lading at delivery.

Under Meridian's general return and freight policy, **all damaged freight and short-shipment claims must be submitted within 5 business days of delivery**, accompanied by timestamped photographs of the outer packaging, pallet wrap, and damaged merchandise. Claims filed after 5 business days cannot be recovered from LTL freight carriers and will be denied.

## 4. Refund Processing & Credit Memos
Once returned merchandise passes warehouse quality inspection (typically 3 to 5 business days after dock receipt), Meridian issues a credit memo to the customer's Net-30 trade account or refunds the original payment method minus applicable restocking fees and original outbound freight charges. Return shipping costs are paid by the customer unless Meridian shipped the wrong SKU or defective goods.
""",

    "shipping.md": """# Meridian Supply Co. — Shipping, Freight & Delivery Policy

## 1. Order Cutoff Times & Same-Day Dispatch
Orders for in-stock items received before **2:00 PM local warehouse time (Monday through Friday)** ship the same business day from our nearest fulfillment hub. Orders placed after 2:00 PM, on weekends, or on observed holidays ship the next business day. Rush overnight air requests must be confirmed by phone or marked URGENT prior to 12:30 PM.

## 2. Freight Rate & Transit Time Schedule
Shipping charges and estimated transit times depend on order subtotal and shipment weight:

| Order Tier | Subtotal Range | Standard Ground / LTL Fee | Express 2-Day Fee | Estimated Transit |
| :--- | :--- | :--- | :--- | :--- |
| Tier 1 (Small Parcel) | Under $250.00 | $18.50 flat rate | $49.00 flat rate | 2–4 business days |
| Tier 2 (Standard Commercial) | $250.00 – $999.99 | $35.00 flat rate | $85.00 flat rate | 2–3 business days |
| Tier 3 (Prepaid Freight) | $1,000.00 – $4,999.99 | FREE Standard LTL | $145.00 flat rate | 1–3 business days |
| Tier 4 (Contract / Bulk Truckload) | $5,000.00 and above | FREE Liftgate LTL / FTL | Custom quote | 1–2 business days |

## 3. LTL Pallet Delivery & Liftgate Rules
Shipments exceeding 150 lbs or containing hydraulic pallet jacks (`MHE-900`) ship via Less-Than-Truckload (LTL) common carrier. Commercial addresses without a raised loading dock must request liftgate service at checkout; an automatic $65.00 residential/no-dock liftgate surcharge applies on orders under $5,000.00.

## 4. Carrier Freight Damage Reporting Window
For LTL common-carrier shipments governed by Meridian's Logistics & Carrier SLA, **concealed freight damage must be reported within 7 calendar days of delivery**, and visible carrier damage must be noted on the delivery receipt at drop-off. Meridian's logistics desk files carrier subrogation claims directly with the freight line once photos and the signed BOL are uploaded to the portal.
""",

    "pricing_and_catalog.md": """# Meridian Supply Co. — Pricing, Bulk Discounts & Master SKU Reference

## 1. Trade Credit & Net-30 Account Terms
Approved business customers qualify for Net-30 open account terms after submitting a completed Meridian Credit Application, a current W-9 (or regional tax registration certificate), and three trade references. Invoices unpaid past 30 days accrue a 1.5% monthly late finance charge, and accounts overdue by more than 45 days are placed on automatic credit hold.

## 2. Bulk & Volume Tier Discounts
Meridian offers automatic volume discounts on single-SKU line items when ordered in bulk quantities on a single Purchase Order:
- **10 to 49 units/boxes:** 5% off list unit price.
- **50 to 199 units/boxes:** 12% off list unit price, plus priority warehouse allocation.
- **200+ units/boxes:** 18% off list unit price, free custom pallet labeling, and dedicated account rep scheduling.
Bulk discounts apply per individual SKU line item and cannot be combined with seasonal clearance markdowns or negotiated contract rebate schedules.

## 3. Master Industrial Valve & Safety SKU Reference
The following core catalog items carry full manufacturer certification and stock guarantees across all Meridian distribution hubs:

| Master SKU | Legacy Code | Product Description | Standard Unit | List Price | Min Bulk Qty |
| :--- | :--- | :--- | :--- | :--- | :--- |
| MS-VLV-0200 | VLV-200 | 2-inch Lead-Free Brass Ball Valve, Full Port NPT (600 WOG) | each | $42.75 | 25 |
| MS-VLV-0150 | VLV-150 | 1.5-inch Schedule 80 PVC Gate Valve, EPDM Seals | each | $19.25 | 25 |
| MS-FST-0308 | FST-308 | 3/8-inch Grade 5 Zinc-Plated Hex Bolts (100/box) | box | $24.50 | 50 |
| MS-SAF-0112 | SAF-112 | ANSI A4 Cut-Resistant Kevlar Work Gloves | pair | $14.00 | 50 |
| MS-SAF-0119 | SAF-119 | 8-mil Heavy-Duty Powder-Free Nitrile Gloves (100/case) | case | $32.00 | 40 |
| MS-MHE-0900 | MHE-900 | 5,500-lb Capacity Standard Hydraulic Pallet Jack | each | $385.00 | 5 |
""",

    "warranty_and_equipment.md": """# Meridian Supply Co. — Heavy Equipment Warranty & Return Exceptions

## 1. Hydraulic & Material Handling Return Window Exception
Unlike standard consumable supplies, **all hydraulic equipment and powered material-handling units (including SKU MS-MHE-0900 / MHE-900) must be returned within 14 calendar days of delivery**, not 30 days. Units that have been filled with third-party hydraulic fluid, operated outdoors on unpaved surfaces, or show fork frame bending are non-returnable under any circumstances.

## 2. Manufacturer Defect Warranty (12-Month Coverage)
All Meridian-branded valves (`MS-VLV-0200`, `MS-VLV-0150`), auto-darkening welding helmets (`SAF-505`), and hydraulic pallet jacks (`MS-MHE-0900`) carry a **12-month limited warranty** against defects in materials and workmanship from the date of invoice. If a covered valve leaks under rated working pressure (600 WOG for brass ball valves) or a hydraulic pump fails under normal indoor warehouse use within 12 months, Meridian provides a free replacement unit and prepaid return shipping label with zero restocking fee.

## 3. Exclusions from Warranty
Warranty coverage does not apply to normal wear items (grinding discs, rubber air hoses, floor squeegee blades), chemical corrosion from incompatible fluids, or failure to follow maximum pressure/load ratings stamped on the equipment nameplate.
""",
}

for filename, content in DOCS.items():
    (POLICIES_DIR / filename).write_text(content.strip() + "\n", encoding="utf-8")

print(f"Created {len(DOCS)} policy documents in policies/: {', '.join(DOCS.keys())}")
