import json
from pathlib import Path

DATA_DIR = Path("data")
DATA_DIR.mkdir(exist_ok=True)

GOLDEN_QUESTIONS = [
    # --- returns.md (10 questions) ---
    {
        "id": "Q01",
        "question": "What is the standard return window for unopened stock items?",
        "expected_source": "returns.md",
        "expected_section": "1. Standard Return Eligibility Window",
        "expected_answer_key": "30 calendar days from original delivery date",
    },
    {
        "id": "Q02",
        "question": "Are custom-cut hoses or opened chemical drums eligible for return?",
        "expected_source": "returns.md",
        "expected_section": "1. Standard Return Eligibility Window",
        "expected_answer_key": "Final sale and ineligible unless delivered defective",
    },
    {
        "id": "Q03",
        "question": "How long does a Return Merchandise Authorization (RMA) number stay valid after issuance?",
        "expected_source": "returns.md",
        "expected_section": "2. Return Merchandise Authorization (RMA) Procedure",
        "expected_answer_key": "15 calendar days from issuance",
    },
    {
        "id": "Q04",
        "question": "What happens if a return package arrives at Meridian's dock without an active RMA number?",
        "expected_source": "returns.md",
        "expected_section": "2. Return Merchandise Authorization (RMA) Procedure",
        "expected_answer_key": "Refused at the carrier's expense",
    },
    {
        "id": "Q05",
        "question": "What is the restocking fee for standard fasteners returned 20 days after delivery?",
        "expected_source": "returns.md",
        "expected_section": "3. Restocking Fees by Product Category",
        "expected_answer_key": "15% restocking fee (between days 16 and 30)",
    },
    {
        "id": "Q06",
        "question": "What fees apply when returning hydraulic equipment or material handling units?",
        "expected_source": "returns.md",
        "expected_section": "3. Restocking Fees by Product Category",
        "expected_answer_key": "20% restocking fee plus $45.00 hydraulic pressure check",
    },
    {
        "id": "Q07",
        "question": "What is the restocking and testing fee for opened-box electronics and welding helmets?",
        "expected_source": "returns.md",
        "expected_section": "3. Restocking Fees by Product Category",
        "expected_answer_key": "25% restocking fee plus $15.00 sanitization and sensor test",
    },
    {
        "id": "Q08",
        "question": "What restocking fee applies to returned valves, fittings, and pneumatic components?",
        "expected_source": "returns.md",
        "expected_section": "3. Restocking Fees by Product Category",
        "expected_answer_key": "15% restocking fee",
    },
    {
        "id": "Q09",
        "question": "How long does warehouse quality inspection take before a return refund or credit memo is issued?",
        "expected_source": "returns.md",
        "expected_section": "5. Refund Processing & Credit Memos",
        "expected_answer_key": "3 to 5 business days after dock receipt",
    },
    {
        "id": "Q10",
        "question": "Who pays for return shipping if the customer simply over-ordered non-defective goods?",
        "expected_source": "returns.md",
        "expected_section": "5. Refund Processing & Credit Memos",
        "expected_answer_key": "Customer pays return shipping costs",
    },

    # --- shipping.md (10 questions) ---
    {
        "id": "Q11",
        "question": "What is the daily order cutoff time for same-day warehouse dispatch?",
        "expected_source": "shipping.md",
        "expected_section": "1. Order Cutoff Times & Same-Day Dispatch",
        "expected_answer_key": "2:00 PM local warehouse time Monday through Friday",
    },
    {
        "id": "Q12",
        "question": "By what time must rush overnight air orders be confirmed?",
        "expected_source": "shipping.md",
        "expected_section": "1. Order Cutoff Times & Same-Day Dispatch",
        "expected_answer_key": "Prior to 12:30 PM local hub time",
    },
    {
        "id": "Q13",
        "question": "What is the Express 2-Day shipping fee and transit time for a $1,500 order?",
        "expected_source": "shipping.md",
        "expected_section": "2. Freight Rate & Transit Time Schedule",
        "expected_answer_key": "$145.00 flat rate, 1-3 business days (Tier 3)",
    },
    {
        "id": "Q14",
        "question": "What order subtotal qualifies for FREE Liftgate LTL or FTL shipping?",
        "expected_source": "shipping.md",
        "expected_section": "2. Freight Rate & Transit Time Schedule",
        "expected_answer_key": "$5,000.00 and above (Tier 4)",
    },
    {
        "id": "Q15",
        "question": "How much is the residential or no-dock liftgate surcharge on LTL orders under $5,000?",
        "expected_source": "shipping.md",
        "expected_section": "3. LTL Pallet Delivery & Liftgate Rules",
        "expected_answer_key": "$65.00 surcharge",
    },
    {
        "id": "Q16",
        "question": "What is the fee for inside delivery beyond the threshold?",
        "expected_source": "shipping.md",
        "expected_section": "3. LTL Pallet Delivery & Liftgate Rules",
        "expected_answer_key": "$95.00 white-glove handling fee",
    },
    {
        "id": "Q17",
        "question": "How much is the cold-chain freeze-protection fee for epoxies and lithium-ion batteries in winter?",
        "expected_source": "shipping.md",
        "expected_section": "4. Cold-Weather & Hazardous Material Surcharges",
        "expected_answer_key": "$22.00 flat cold-chain handling fee (Nov 1 to Mar 31)",
    },
    {
        "id": "Q18",
        "question": "Can ORM-D limited quantity aerosols ship via Express 2-Day air?",
        "expected_source": "shipping.md",
        "expected_section": "4. Cold-Weather & Hazardous Material Surcharges",
        "expected_answer_key": "No, ground-only and ineligible for Express 2-Day or overnight air",
    },
    {
        "id": "Q19",
        "question": "Within how many days must carrier freight damage claims be reported under Meridian's current policy?",
        "expected_source": "shipping.md",
        "expected_section": "5. Updated Carrier Freight Damage Reporting Window (Supersedes 2024 Returns SLA)",
        "expected_answer_key": "7 calendar days of delivery per Nov 1, 2025 Shipping Policy superseding March 2024 Returns Policy",
    },
    {
        "id": "Q20",
        "question": "What customs documentation fee applies to Canadian cross-border orders under $2,500?",
        "expected_source": "shipping.md",
        "expected_section": "6. International & Cross-Border Shipments",
        "expected_answer_key": "$40.00 customs documentation fee",
    },

    # --- pricing_and_catalog.md (10 questions — heavy on exact SKUs & tables) ---
    {
        "id": "Q21",
        "question": "What monthly late finance charge applies to unpaid Net-30 invoices?",
        "expected_source": "pricing_and_catalog.md",
        "expected_section": "1. Trade Credit & Net-30 Account Terms",
        "expected_answer_key": "1.5% monthly late finance charge",
    },
    {
        "id": "Q22",
        "question": "After how many days overdue is a Net-30 account placed on automatic credit hold?",
        "expected_source": "pricing_and_catalog.md",
        "expected_section": "1. Trade Credit & Net-30 Account Terms",
        "expected_answer_key": "More than 45 days overdue",
    },
    {
        "id": "Q23",
        "question": "What bulk discount percentage applies when ordering 50 to 199 units of a single SKU?",
        "expected_source": "pricing_and_catalog.md",
        "expected_section": "2. Bulk & Volume Tier Discounts",
        "expected_answer_key": "12% off list unit price plus priority warehouse allocation",
    },
    {
        "id": "Q24",
        "question": "What are the specs, unit, pressure rating, and list price for SKU MS-VLV-0200?",
        "expected_source": "pricing_and_catalog.md",
        "expected_section": "3. Master Industrial Valve & Fittings SKU Reference",
        "expected_answer_key": "2-inch Lead-Free Brass Ball Valve, Full Port NPT, each, $42.75, 600 WOG",
    },
    {
        "id": "Q25",
        "question": "What is the list price and pressure rating of SKU MS-VLV-0310?",
        "expected_source": "pricing_and_catalog.md",
        "expected_section": "3. Master Industrial Valve & Fittings SKU Reference",
        "expected_answer_key": "$164.00 each, 200 PSI (3-inch Stainless Steel 316 Butterfly Valve)",
    },
    {
        "id": "Q26",
        "question": "What is the list price for legacy code FIT-404 (SKU MS-FIT-0404)?",
        "expected_source": "pricing_and_catalog.md",
        "expected_section": "3. Master Industrial Valve & Fittings SKU Reference",
        "expected_answer_key": "$11.40 each (1/2-inch Brass Quick-Disconnect Pneumatic Coupler, 300 PSI)",
    },
    {
        "id": "Q27",
        "question": "How much does a box of SKU MS-FST-0512 stainless hex nuts cost and how many are in a box?",
        "expected_source": "pricing_and_catalog.md",
        "expected_section": "4. Master Fasteners, PPE & Material Handling SKU Reference",
        "expected_answer_key": "$38.90 per box of 250",
    },
    {
        "id": "Q28",
        "question": "What is the list price and safety standard for welding helmet SKU MS-SAF-0505?",
        "expected_source": "pricing_and_catalog.md",
        "expected_section": "4. Master Fasteners, PPE & Material Handling SKU Reference",
        "expected_answer_key": "$129.00 each, ANSI Z87.1+",
    },
    {
        "id": "Q29",
        "question": "What is the list price and shipping weight of pallet jack SKU MS-MHE-0900?",
        "expected_source": "pricing_and_catalog.md",
        "expected_section": "4. Master Fasteners, PPE & Material Handling SKU Reference",
        "expected_answer_key": "$385.00 each, 165 lbs LTL",
    },
    {
        "id": "Q30",
        "question": "How many calendar days do formal written price quotes remain locked?",
        "expected_source": "pricing_and_catalog.md",
        "expected_section": "5. Price Quotes & Quote Validity Period",
        "expected_answer_key": "30 calendar days from quote issue date",
    },

    # --- warranty_and_equipment.md (10 questions) ---
    {
        "id": "Q31",
        "question": "What is the maximum return window for hydraulic pallet jack MS-MHE-0900?",
        "expected_source": "warranty_and_equipment.md",
        "expected_section": "1. Hydraulic & Material Handling Return Window Exception",
        "expected_answer_key": "14 calendar days of delivery",
    },
    {
        "id": "Q32",
        "question": "What conditions make a hydraulic pallet jack completely non-returnable?",
        "expected_source": "warranty_and_equipment.md",
        "expected_section": "1. Hydraulic & Material Handling Return Window Exception",
        "expected_answer_key": "Filled with third-party hydraulic fluid, operated outdoors on unpaved surfaces, or fork frame bending",
    },
    {
        "id": "Q33",
        "question": "How long is the manufacturer defect warranty on Meridian valves and welding helmets?",
        "expected_source": "warranty_and_equipment.md",
        "expected_section": "2. Manufacturer Defect Warranty (12-Month Coverage)",
        "expected_answer_key": "12-month limited warranty from date of invoice",
    },
    {
        "id": "Q34",
        "question": "Is a restocking fee charged when a covered valve fails under the 12-month defect warranty?",
        "expected_source": "warranty_and_equipment.md",
        "expected_section": "2. Manufacturer Defect Warranty (12-Month Coverage)",
        "expected_answer_key": "No, zero restocking fee plus free replacement and prepaid return label",
    },
    {
        "id": "Q35",
        "question": "What grade of hydraulic oil is required to keep the MS-MHE-0900 pallet jack warranty valid?",
        "expected_source": "warranty_and_equipment.md",
        "expected_section": "3. Hydraulic Pallet Jack Maintenance & Load Compliance",
        "expected_answer_key": "ISO VG 32 hydraulic oil",
    },
    {
        "id": "Q36",
        "question": "How often must steer-wheel grease fittings be lubricated on MS-MHE-0900 in high-cycle warehouses?",
        "expected_source": "warranty_and_equipment.md",
        "expected_section": "3. Hydraulic Pallet Jack Maintenance & Load Compliance",
        "expected_answer_key": "Every 90 days",
    },
    {
        "id": "Q37",
        "question": "Are grinding discs and rubber air hoses covered under Meridian's 12-month warranty?",
        "expected_source": "warranty_and_equipment.md",
        "expected_section": "4. Exclusions from Warranty Coverage",
        "expected_answer_key": "No, excluded as normal wear consumables",
    },
    {
        "id": "Q38",
        "question": "How long are polyurethane load wheels covered against wear before exclusion?",
        "expected_source": "warranty_and_equipment.md",
        "expected_section": "4. Exclusions from Warranty Coverage",
        "expected_answer_key": "Excluded after 6 months",
    },
    {
        "id": "Q39",
        "question": "How quickly do approved warranty replacement units ship?",
        "expected_source": "warranty_and_equipment.md",
        "expected_section": "5. Warranty Claim Inspection & Replacement SLA",
        "expected_answer_key": "Within 1 business day via priority dispatch",
    },
    {
        "id": "Q40",
        "question": "Above what dollar value does Meridian issue a prepaid return call tag for defective warranty items?",
        "expected_source": "warranty_and_equipment.md",
        "expected_section": "5. Warranty Claim Inspection & Replacement SLA",
        "expected_answer_key": "Defective items valued over $100.00",
    },
]

out_path = DATA_DIR / "golden_rag.jsonl"
out_path.write_text(
    "\n".join(json.dumps(item) for item in GOLDEN_QUESTIONS) + "\n",
    encoding="utf-8",
)
print(f"Wrote {len(GOLDEN_QUESTIONS)} golden RAG evaluation questions to {out_path}")
