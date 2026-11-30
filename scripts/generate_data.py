import csv
import json
from pathlib import Path

DATA_DIR = Path("data")
DATA_DIR.mkdir(exist_ok=True)

CATALOG = [
    {"sku": "FST-308", "description": "3/8-inch zinc hex bolts (100/box)", "unit": "box", "unit_price": 24.50},
    {"sku": "FST-412", "description": "1/2-inch stainless steel washers (250/box)", "unit": "box", "unit_price": 18.00},
    {"sku": "VLV-200", "description": "2-inch brass ball valve NPT", "unit": "each", "unit_price": 42.75},
    {"sku": "VLV-150", "description": "1.5-inch PVC gate valve", "unit": "each", "unit_price": 19.25},
    {"sku": "SAF-112", "description": "Cut-resistant Kevlar work gloves (pair)", "unit": "pair", "unit_price": 14.00},
    {"sku": "SAF-119", "description": "Heavy-duty powder-free nitrile gloves (100/case)", "unit": "case", "unit_price": 32.00},
    {"sku": "SAF-202", "description": "ANSI Class 2 high-visibility safety vest", "unit": "each", "unit_price": 11.50},
    {"sku": "SAF-209", "description": "Type I Class E white hard hat", "unit": "each", "unit_price": 16.80},
    {"sku": "SAF-505", "description": "Auto-darkening welding helmet", "unit": "each", "unit_price": 89.00},
    {"sku": "PKG-401", "description": "Heavy-duty 2-inch clear packing tape (6/pack)", "unit": "roll", "unit_price": 3.20},
    {"sku": "MHE-900", "description": "Standard 5500-lb hydraulic pallet jack", "unit": "each", "unit_price": 385.00},
    {"sku": "ABR-210", "description": "4.5-inch zirconia flap grinding disc", "unit": "each", "unit_price": 4.10},
    {"sku": "CHM-118", "description": "Synthetic water-soluble cutting fluid (1 gal)", "unit": "gallon", "unit_price": 28.50},
    {"sku": "JAN-304", "description": "24-inch heavy-duty neoprene floor squeegee", "unit": "each", "unit_price": 21.00},
    {"sku": "HSE-610", "description": "50-ft 3/4-inch rubber air compressor hose", "unit": "each", "unit_price": 54.00},
]

EMAILS = [
    {"id": "email_01", "sender": "ravi@apexmfg.com", "subject": "PO #4401 Bolt & Glove Restock", "body": "Hi Meridian, please send 50 boxes of 3/8-inch hex bolts (SKU: FST-308) and 12 pairs of cut-resistant gloves (SKU: SAF-112) by Friday, Dec 4. Standard shipping."},
    {"id": "email_02", "sender": "dispatch@northstarlog.com", "subject": "URGENT: Tape & Pallet Jacks", "body": "Need urgent restock today if possible: 200 rolls of heavy-duty packing tape (PKG-401) and 5 pallet jacks (MHE-900). Dock closes at 4 PM."},
    {"id": "email_03", "sender": "purchasing@harborsteel.com", "subject": "Order PO #8841", "body": "Please process order for 30 auto-darkening welding helmets (SAF-505), 100 grinding discs (ABR-210), and 15 gallons of cutting fluid (CHM-118). Needed by Dec 10."},
    {"id": "email_04", "sender": "maya@crestlinebuild.com", "subject": "Safety gear for Site B", "body": "Can we get 80 high-vis safety vests and 40 white hard hats shipped to Site B by next Monday?"},
    {"id": "email_05", "sender": "ops@valleyfoods.org", "subject": "Weekly sanitation reorder", "body": "Reordering 60 cases of nitrile gloves (SAF-119) and 25 industrial floor squeegees (JAN-304) for delivery Dec 7."},
    {"id": "email_06", "sender": "kyle@ironworks.io", "subject": "Valve replacement needed ASAP", "body": "Urgent: one of our main lines blew out. Send 6 of the 2-inch brass ball valves and 4 of the 1.5-inch PVC gate valves overnight."},
    {"id": "email_07", "sender": "sara@metroplumbing.com", "subject": "Where is PO #3319?", "body": "Hi team, we placed PO #3319 last Tuesday for 20 brass valves and haven't received tracking yet. Can you check the status?"},
    {"id": "email_08", "sender": "billing@deltafab.com", "subject": "Status on order 7720 + new order", "body": "First, can you confirm if order #7720 shipped yesterday? Also, please add a new order for 15 boxes of 1/2-inch stainless washers (FST-412) needed by Dec 12."},
    {"id": "email_09", "sender": "tom@redwoodfreight.com", "subject": "Damaged pallet jack on delivery", "body": "The hydraulic pallet jack (MHE-900) delivered this morning has a leaking cylinder and won't lift. We need a replacement sent urgently and want to return the broken unit."},
    {"id": "email_10", "sender": "ana@sunbeltpack.com", "subject": "Return request - wrong tape ordered", "body": "We accidentally ordered 40 rolls of PKG-401 packing tape instead of strapping tape. How do we start a return for unopened boxes?"},
    {"id": "email_11", "sender": "lee@pacificmachine.com", "subject": "Compressor hoses and cutting fluid", "body": "Please ship 10 of those 50-ft rubber air compressor hoses and 8 gallons of synthetic cutting fluid by Dec 9."},
    {"id": "email_12", "sender": "nina@baysideconst.com", "subject": "URGENT safety restock", "body": "OSHA inspection tomorrow morning! Need 25 hard hats (SAF-209) and 30 pairs of cut-resistant Kevlar gloves delivered ASAP."},
    {"id": "email_13", "sender": "greg@midwestauto.com", "subject": "Invoice discrepancy on #5502", "body": "We were billed for 20 cases of nitrile gloves on invoice #5502 but only 16 cases arrived on the pallet. Please fix our bill."},
    {"id": "email_14", "sender": "claire@summitmetal.com", "subject": "Grinding discs & welding helmets", "body": "Order 250 grinding discs and 10 auto-darkening welding helmets for our fabrication shop. No rush, anytime next week works."},
    {"id": "email_15", "sender": "dev@beaconwarehousing.com", "subject": "Net-30 account setup question", "body": "Hi, we are opening a second warehouse in Pune and want to know what documents are needed to apply for Net-30 credit terms."},
    {"id": "email_16", "sender": "hannah@coastalship.com", "subject": "Brass valves and hex bolts", "body": "Please send 18 units of the 2-inch brass valve and 30 boxes of 3/8-inch hex bolts by Dec 15."},
    {"id": "email_17", "sender": "omar@rapidfix.co", "subject": "Return + Status check on #9012", "body": "We are returning 5 unused safety vests (SAF-202) from last month. Also, what is the ETA on our open order #9012?"},
    {"id": "email_18", "sender": "jen@vanguardmfg.com", "subject": "Washers and squeegees", "body": "Need 40 boxes of 1/2-inch stainless steel washers and 12 neoprene floor squeegees delivered to Receiving Bay 3 on Dec 11."},
    {"id": "email_19", "sender": "carl@precisiontool.com", "subject": "Late shipment complaint", "body": "Our order #6104 was guaranteed for Monday and still hasn't arrived. Our line is stalled—please escalate this immediately."},
    {"id": "email_20", "sender": "priya@kinetixrobotics.com", "subject": "Nitrile gloves & air hoses", "body": "Order 35 cases of heavy-duty nitrile gloves and 6 rubber air hoses (50-ft) for our assembly floor. Needed by Dec 14."},
    {"id": "email_21", "sender": "ben@granitequarry.com", "subject": "URGENT: Pallet jacks & safety vests", "body": "Need 3 hydraulic pallet jacks and 50 high-visibility safety vests shipped rush freight today."},
    {"id": "email_22", "sender": "lisa@harborfoods.com", "subject": "Tracking number for PO #2290?", "body": "Could you send over the carrier and tracking link for PO #2290 placed on Nov 26?"},
    {"id": "email_23", "sender": "sam@titanweld.com", "subject": "Welding gear + return defective helmet", "body": "One welding helmet (SAF-505) from PO #4100 has a cracked lens—we want to return it. Also please ship 5 new auto-darkening welding helmets and 50 grinding discs."},
    {"id": "email_24", "sender": "kate@greenlinepkg.com", "subject": "Packing tape restock", "body": "Send 120 rolls of 2-inch clear packing tape (SKU: PKG-401). Standard delivery."},
    {"id": "email_25", "sender": "raj@indusvalves.in", "subject": "Bulk valve inquiry and order", "body": "Please place an order for 24 of the 2-inch brass ball valves and 30 of the 1.5-inch PVC gate valves for delivery on Dec 18."},
    {"id": "email_26", "sender": "owen@northridge.com", "subject": "Wrong items delivered", "body": "We ordered 10 boxes of hex bolts (FST-308) but received PVC valves instead. Very frustrated—please arrange pickup and send the right bolts."},
    {"id": "email_27", "sender": "mia@sterlinglabs.com", "subject": "Gloves and floor squeegees", "body": "Please order 15 cases of powder-free nitrile gloves and 8 of the 24-inch floor squeegees by Dec 8."},
    {"id": "email_28", "sender": "dan@bridgeportconst.com", "subject": "Hard hats + order #8110 ETA", "body": "Can you check when order #8110 will arrive? Also add a new order for 60 white hard hats (Type I Class E) needed ASAP."},
    {"id": "email_29", "sender": "zoe@clearwaterops.com", "subject": "Catalog PDF request", "body": "Hi, do you have a downloadable 2026 product catalog PDF we can share with our engineering team?"},
    {"id": "email_30", "sender": "alex@forgeworks.com", "subject": "Cutting fluid and air hoses", "body": "Need 20 gallons of synthetic water-soluble cutting fluid (CHM-118) and 4 compressor hoses (HSE-610) delivered by Dec 16."},
]

with (DATA_DIR / "catalog.csv").open("w", newline="", encoding="utf-8") as f:
    writer = csv.DictWriter(f, fieldnames=["sku", "description", "unit", "unit_price"])
    writer.writeheader()
    writer.writerows(CATALOG)

with (DATA_DIR / "emails.jsonl").open("w", encoding="utf-8") as f:
    for email in EMAILS:
        f.write(json.dumps(email) + "\n")

print(f"Created {len(CATALOG)} catalog items in data/catalog.csv")
print(f"Created {len(EMAILS)} emails in data/emails.jsonl")