from pathlib import Path

POLICIES_DIR = Path("policies")
POLICIES_DIR.mkdir(exist_ok=True)

DOCS = {
    "returns.md": """# Meridian Supply Co. — General Return & Restocking Policy
Effective Date: 2024-03-15

## 1. Standard Return Eligibility Window
Meridian Supply Co. accepts returns on unopened, unused, non-custom stock items within **30 calendar days** of the original delivery date. All returned items must remain in original manufacturer packaging with intact barcode labels and lot tags. Custom-cut hoses, opened chemical drums, and special-order electrical assemblies are final sale and ineligible for return unless delivered defective.

## 2. Return Merchandise Authorization (RMA) Procedure
To initiate a return, customers must request a Return Merchandise Authorization (RMA) number from Customer Operations prior to shipping goods back to our regional distribution center. RMA numbers remain valid for **15 calendar days** from issuance. Packages arriving at our receiving dock without an active RMA number clearly marked on the outer carton will be refused at the carrier's expense.

## 3. Restocking Fees by Product Category
Returned stock items that are not the result of a Meridian shipping error or manufacturing defect are subject to inspection and restocking deductions based on product class:

| Product Category | Return Window | Restocking Fee | Additional Inspection Fee |
| :--- | :--- | :--- | :--- |
| Standard Fasteners, PPE & Hand Tools | 1–15 days / 16–30 days | 10% / 15% | None |
| Valves, Fittings & Pneumatic Components | 1–30 days | 15% | None |
| Hydraulic Equipment & Material Handling Units | 1–14 days | 20% | $45.00 hydraulic pressure check |
| Opened-Box Electronics & Welding Helmets | 1–30 days | 25% | $15.00 sanitization & sensor test |

## 4. Damaged Freight & Short-Shipment Claims (Legacy Rule)
Customers must inspect all palletized and parcel deliveries upon arrival before signing the carrier Proof of Delivery (POD). Visible carton crushing, leaking fluid, or broken tamper seals must be noted explicitly on the driver's bill of lading at delivery. Under this March 2024 return policy, **all damaged freight and short-shipment claims must be submitted within 5 business days of delivery**, accompanied by timestamped photographs of the outer packaging, pallet wrap, and damaged merchandise. Claims filed after 5 business days will be denied.

## 5. Refund Processing & Credit Memos
Once returned merchandise passes warehouse quality inspection (typically 3 to 5 business days after dock receipt), Meridian issues a credit memo to the customer's Net-30 trade account or refunds the original payment method minus applicable restocking fees and original outbound freight charges. Return shipping costs are paid by the customer unless Meridian shipped the wrong SKU or defective goods.
""",

    "shipping.md": """# Meridian Supply Co. — Shipping, Freight & Delivery Policy
Effective Date: 2025-11-01

## 1. Order Cutoff Times & Same-Day Dispatch
Orders for in-stock items received before **2:00 PM local warehouse time (Monday through Friday)** ship the same business day from our nearest fulfillment hub in Columbus, Reno, or Atlanta. Orders placed after 2:00 PM, on weekends, or on observed holidays ship the next business day. Rush overnight air requests must be confirmed by phone or marked URGENT prior to 12:30 PM local hub time.

## 2. Freight Rate & Transit Time Schedule
Shipping charges and estimated transit times depend on order subtotal and shipment weight:

| Order Tier | Subtotal Range | Standard Ground / LTL Fee | Express 2-Day Fee | Estimated Transit |
| :--- | :--- | :--- | :--- | :--- |
| Tier 1 (Small Parcel) | Under $250.00 | $18.50 flat rate | $49.00 flat rate | 2–4 business days |
| Tier 2 (Standard Commercial) | $250.00 – $999.99 | $35.00 flat rate | $85.00 flat rate | 2–3 business days |
| Tier 3 (Prepaid Freight) | $1,000.00 – $4,999.99 | FREE Standard LTL | $145.00 flat rate | 1–3 business days |
| Tier 4 (Contract / Bulk Truckload) | $5,000.00 and above | FREE Liftgate LTL / FTL | Custom quote | 1–2 business days |

## 3. LTL Pallet Delivery & Liftgate Rules
Shipments exceeding 150 lbs or containing hydraulic pallet jacks (`MS-MHE-0900`) ship via Less-Than-Truckload (LTL) common carrier. Commercial addresses without a raised loading dock must request liftgate service at checkout; an automatic **$65.00 residential or no-dock liftgate surcharge** applies on orders under $5,000.00. Inside delivery beyond the threshold incurs an additional $95.00 white-glove handling fee.

## 4. Cold-Weather & Hazardous Material Surcharges
Temperature-sensitive sealants, epoxies, and lithium-ion tool battery packs require insulated freeze-protection packaging between November 1 and March 31, carrying a flat **$22.00 cold-chain handling fee**. ORM-D / Limited Quantity aerosols and industrial lubricants ship ground-only and are ineligible for Express 2-Day or overnight air service.

## 5. Updated Carrier Freight Damage Reporting Window (Supersedes 2024 Returns SLA)
Effective November 1, 2025, this Logistics & Carrier SLA supersedes Section 4 of the March 2024 Returns Policy regarding freight damage deadlines. **All concealed and visible carrier freight damage claims must be reported within 7 calendar days of delivery**, and visible carton damage must be noted on the delivery receipt at drop-off. Meridian's logistics desk files carrier subrogation claims directly once photos and the signed BOL are uploaded to the portal.

## 6. International & Cross-Border Shipments
Meridian ships to commercial addresses in the United States and Canada. Canadian cross-border orders require a valid Business Number (BN) and customs broker designation on file; standard brokerage clearance adds 1 to 2 business days and a $40.00 customs documentation fee on orders under $2,500.00.
""",

    "pricing_and_catalog.md": """# Meridian Supply Co. — Pricing, Bulk Discounts & Master SKU Reference
Effective Date: 2025-08-01

## 1. Trade Credit & Net-30 Account Terms
Approved business customers qualify for **Net-30 open account terms** after submitting a completed Meridian Credit Application, a current W-9 (or Canadian BN certificate), and three trade references. Invoices unpaid past 30 days accrue a **1.5% monthly late finance charge**, and accounts overdue by more than 45 days are placed on automatic credit hold until the past-due balance is cleared.

## 2. Bulk & Volume Tier Discounts
Meridian offers automatic volume discounts on single-SKU line items when ordered in bulk quantities on a single Purchase Order:
- **10 to 49 units/boxes:** 5% off list unit price.
- **50 to 199 units/boxes:** 12% off list unit price, plus priority warehouse allocation.
- **200+ units/boxes:** 18% off list unit price, free custom pallet labeling, and dedicated account rep scheduling.
Bulk discounts apply per individual SKU line item and cannot be combined with seasonal clearance markdowns or negotiated contract rebate schedules.

## 3. Master Industrial Valve & Fittings SKU Reference
The following industrial valves and piping components carry full manufacturer certification across all Meridian hubs:

| Master SKU | Legacy Code | Product Description | Standard Unit | List Price | Pressure Rating |
| :--- | :--- | :--- | :--- | :--- | :--- |
| MS-VLV-0200 | VLV-200 | 2-inch Lead-Free Brass Ball Valve, Full Port NPT | each | $42.75 | 600 WOG |
| MS-VLV-0150 | VLV-150 | 1.5-inch Schedule 80 PVC Gate Valve, EPDM Seals | each | $19.25 | 150 PSI |
| MS-VLV-0310 | VLV-310 | 3-inch Stainless Steel 316 Butterfly Valve, Lug Style | each | $164.00 | 200 PSI |
| MS-FIT-0404 | FIT-404 | 1/2-inch Brass Quick-Disconnect Pneumatic Coupler | each | $11.40 | 300 PSI |

## 4. Master Fasteners, PPE & Material Handling SKU Reference
Core MRO fasteners, safety equipment, and warehouse handling units stocked for same-day dispatch:

| Master SKU | Legacy Code | Product Description | Standard Unit | List Price | Weight / Spec |
| :--- | :--- | :--- | :--- | :--- | :--- |
| MS-FST-0308 | FST-308 | 3/8-inch Grade 5 Zinc-Plated Hex Bolts (100/box) | box | $24.50 | 8.2 lbs/box |
| MS-FST-0512 | FST-512 | 1/2-inch 304 Stainless Hex Nuts (250/box) | box | $38.90 | 11.4 lbs/box |
| MS-SAF-0112 | SAF-112 | ANSI A4 Cut-Resistant Kevlar Work Gloves | pair | $14.00 | EN388 4X43D |
| MS-SAF-0119 | SAF-119 | 8-mil Heavy-Duty Powder-Free Nitrile Gloves (100/case) | case | $32.00 | Medical/Chem Grade |
| MS-SAF-0505 | SAF-505 | True-Color Auto-Darkening Welding Helmet (Shade 9–13) | each | $129.00 | ANSI Z87.1+ |
| MS-MHE-0900 | MHE-900 | 5,500-lb Capacity Standard Hydraulic Pallet Jack | each | $385.00 | 165 lbs LTL |

## 5. Price Quotes & Quote Validity Period
Formal written price quotes generated by Meridian Account Operations remain locked for **30 calendar days** from the quote issue date, except for copper-indexed electrical wire and stainless steel bar stock, which are subject to weekly commodity surcharge adjustments.
""",

    "warranty_and_equipment.md": """# Meridian Supply Co. — Heavy Equipment Warranty & Return Exceptions
Effective Date: 2025-06-15

## 1. Hydraulic & Material Handling Return Window Exception
Unlike standard consumable supplies, **all hydraulic equipment and powered material-handling units (including SKU MS-MHE-0900 / MHE-900) must be returned within 14 calendar days of delivery**, not 30 days. Units that have been filled with third-party hydraulic fluid, operated outdoors on unpaved surfaces, or show fork frame bending are non-returnable under any circumstances.

## 2. Manufacturer Defect Warranty (12-Month Coverage)
All Meridian-branded valves (`MS-VLV-0200`, `MS-VLV-0150`, `MS-VLV-0310`), auto-darkening welding helmets (`MS-SAF-0505`), and hydraulic pallet jacks (`MS-MHE-0900`) carry a **12-month limited warranty** against defects in materials and workmanship from the date of invoice. If a covered item fails under normal rated service within 12 months, Meridian provides a free replacement unit and prepaid return shipping label with zero restocking fee.

## 3. Hydraulic Pallet Jack Maintenance & Load Compliance
To keep warranty coverage valid on `MS-MHE-0900` pallet jacks, operators must use ISO VG 32 hydraulic oil, avoid exceeding the **5,500-lb maximum rated capacity**, and lubricate steer-wheel grease fittings every 90 days in high-cycle warehouse environments.

## 4. Exclusions from Warranty Coverage
Warranty coverage does not apply to normal wear consumables (grinding discs, rubber air hoses, floor squeegee blades, polyurethane load wheels after 6 months), chemical corrosion from incompatible media, or damage caused by exceeding stamped pressure (WOG/PSI) or load ratings.

## 5. Warranty Claim Inspection & Replacement SLA
Defective warranty claims require the original Meridian invoice number, serial/lot stamp photo, and a brief fault description. Approved warranty replacements ship within **1 business day** via priority dispatch, and Meridian issues a prepaid return call tag for defective items valued over **$100.00**.
""",
}

for filename, content in DOCS.items():
    (POLICIES_DIR / filename).write_text(content.strip() + "\n", encoding="utf-8")

print(f"Updated {len(DOCS)} policy documents in policies/.")
