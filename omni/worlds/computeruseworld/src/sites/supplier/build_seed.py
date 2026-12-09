# generates data/sites/supplier/seed.json (Tarnwick Supply: catalog, stock, Fernlow's orders, invoices, quotes)
"""Build the Tarnwick Supply seed, deterministically.

Plain words: this writes the supplier site's starting data: about 400 products in 12 departments from 16 invented
brands, with tiered prices, stock in three warehouses, and fifteen months of Fernlow's orders, shipments, invoices,
quotes, returns, saved lists and notices, all dated before the site's "today" (Mon Oct 19, 2026). Run it on the host
whenever the catalog or the history changes; the output is committed so scenario authors can read it.

 $PY src/sites/supplier/build_seed.py # writes data/sites/supplier/seed.json
 $PY src/sites/supplier/build_seed.py --check # rebuilds in memory and says whether the file is current
"""
import argparse
import datetime as dt
import json
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
from sitekit import fiction  # noqa: E402
import pricing  # noqa: E402
import reviews_text as RT  # noqa: E402

WORLD = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
OUT = os.path.join(WORLD, "data", "sites", "supplier", "seed.json")
TODAY = dt.date(2026, 10, 19)
ANCHOR = "2026-10-19T09:30:00"
SEED = 20261019

COLORS = {
    "Graphite": "#3d4148", "Slate Blue": "#4a6a8c", "Moss Green": "#5c7048", "Ash Gray": "#9aa0a6", "Black": "#24262b",
    "Black Leather": "#1f1d1c", "Cognac Leather": "#9a5b2e", "Charcoal": "#43464d", "Navy": "#26365c", "Gray": "#8a9099",
    "Natural Ash": "#d9c29a", "Black Ash": "#2e2b28", "Red": "#c0392b", "Teal": "#1f8a8a", "White": "#f2f2ef",
    "Sage": "#9fb59a", "Coral": "#e07a5f", "Walnut / Charcoal": "#6b4a32", "Oak / Gray": "#c8a676", "Beige": "#d8cdb5",
    "Fog Gray": "#b9bcc0", "Ink Blue": "#2c3e66", "Rust": "#a4502b", "Mustard": "#d4a23a", "Oak": "#c9a46c",
    "Walnut": "#6e4b33", "Gray Elm": "#8f8a80", "Putty": "#cfc6b2", "Blue": "#2f6db3", "Yellow": "#f2c230",
    "Silver": "#c4c8cc", "Space Gray": "#5c6066", "Pink": "#ef7fa8", "Green": "#4caf50", "Forest": "#2f5d3a",
    "Terracotta": "#c0643f", "Canary": "#f5dc5a", "Pastel Mix": "#a7d8de", "Clear": "#dfe9ee", "Brass": "#b8954a",
    "Stainless": "#b5b9bd", "Kraft": "#b48a5a", "Slate": "#5d6670", "Natural": "#e8dcc2", "Tan": "#c9a978",
    "Lime": "#c6e03b", "Orange": "#ee7d2b", "Silver Brushed": "#c4c8cc", "Multi": "#6a8fd0",
}

BRANDS = [
    ("tarnwick-essentials", "Tarnwick Essentials", "Tarnwick's own range: everyday workplace basics at contract-friendly prices.", "USA"),
    ("alderpoint", "Alderpoint", "Commercial desks, tables and storage, built in the Pacific Northwest.", "USA"),
    ("velmora", "Velmora Seating", "Ergonomic task, guest and lounge seating with long warranties.", "USA"),
    ("folio-finch", "Folio & Finch", "Paper, notebooks and writing goods for offices and studios.", "Canada"),
    ("deskwright", "Deskwright", "Desk tools and organizers that last.", "USA"),
    ("cobaltine", "Cobaltine", "Monitor arms, docks, cables and input devices.", "Taiwan"),
    ("lumbrel", "Lumbrel Lighting", "LED lamps, panels and task lighting for workplaces.", "USA"),
    ("wattmere", "Wattmere Electric", "Power strips, cords, batteries and backup power.", "Mexico"),
    ("sorrelstone", "Sorrelstone Provisions", "Coffee, tea, water and snacks for the breakroom.", "USA"),
    ("sudsworth", "Sudsworth", "Cleaning chemicals, paper and janitorial tools.", "USA"),
    ("cindral", "Cindral Safety", "First aid, fire safety and personal protective equipment.", "USA"),
    ("boxenford", "Boxenford Packaging", "Boxes, tape, cushioning and moving supplies.", "USA"),
    ("rackmore", "Rackmore", "Steel shelving, filing, lockers and waste receptacles.", "USA"),
    ("plaquette", "Plaquette Signs", "Safety, wayfinding and door signs.", "USA"),
    ("holtgrove", "Holtgrove Tools", "Hand tools, fasteners and installation hardware.", "Taiwan"),
    ("mugworth", "Mugworth", "Cups, mugs and dishware for shared kitchens.", "Portugal"),
]
BRAND_ID = {b[1]: i + 1 for i, b in enumerate(BRANDS)}
BRAND_SHORT = {"Tarnwick Essentials": "Tarnwick Essentials", "Velmora": "Velmora Seating", "Alderpoint": "Alderpoint",
               "Folio & Finch": "Folio & Finch", "Deskwright": "Deskwright", "Cobaltine": "Cobaltine",
               "Lumbrel": "Lumbrel Lighting", "Wattmere": "Wattmere Electric", "Sorrelstone": "Sorrelstone Provisions",
               "Sudsworth": "Sudsworth", "Cindral": "Cindral Safety", "Boxenford": "Boxenford Packaging",
               "Rackmore": "Rackmore", "Plaquette": "Plaquette Signs", "Holtgrove": "Holtgrove Tools",
               "Mugworth": "Mugworth"}
MFR_PREFIX = {"Tarnwick Essentials": "TE", "Alderpoint": "ALP", "Velmora Seating": "VLM", "Folio & Finch": "FF",
              "Deskwright": "DW", "Cobaltine": "CBT", "Lumbrel Lighting": "LUM", "Wattmere Electric": "WM",
              "Sorrelstone Provisions": "SRL", "Sudsworth": "SUD", "Cindral Safety": "CIN", "Boxenford Packaging": "BXF",
              "Rackmore": "RKM", "Plaquette Signs": "PLQ", "Holtgrove Tools": "HG", "Mugworth": "MW"}


def F(brand, name, shape, price, unit="each", pack=1, v=None, specs=None, feats=None, desc=None, lead=None,
      weight=None, dims=None, status=None, color=None):
    return dict(brand=BRAND_SHORT[brand], name=name, shape=shape, price=price, unit=unit, pack=pack, v=v or [None],
                specs=specs or {}, feats=feats or [], desc=desc, lead=lead, weight=weight, dims=dims, status=status,
                color=color)


# The catalog: department -> (name, description, [(sub slug, sub name, [families])]).
# A variant is a color name, or (label, price or None, {spec overrides}, color or None).
CATALOG = [
    ("seating", "Seating", "Task, guest, stacking and lounge seating for offices, studios and clinics.", [
        ("task-chairs", "Task chairs", [
            F("Velmora", "Arc Mesh Task Chair", "chair", 389.00, v=["Graphite", "Slate Blue", "Moss Green", "Ash Gray"],
              specs={"Back": "Breathable elastomer mesh", "Arms": "4D adjustable", "Tilt": "Synchro tilt with 4 locks",
                     "Weight capacity": "300 lb", "Warranty": "12 years"},
              feats=["Adjustable lumbar support with 3 in of travel", "Seat depth slider for shorter and taller users",
                     "Ships 90% assembled; attach base and casters in 5 minutes"]),
            F("Velmora", "Contour Executive Chair", "chair", 649.00, v=["Black Leather", "Cognac Leather"],
              specs={"Upholstery": "Top-grain leather, stitched", "Arms": "Fixed, padded", "Weight capacity": "325 lb",
                     "Warranty": "10 years"}, feats=["High back with integrated headrest", "Polished aluminium base"]),
            F("Velmora", "Pivot Ergonomic Chair", "chair", 529.00, v=["Black", "Charcoal", "Navy"],
              specs={"Back": "Upholstered, flexing shell", "Arms": "3D adjustable", "Weight capacity": "300 lb",
                     "Warranty": "12 years"}),
            F("Tarnwick Essentials", "Basic Task Chair", "chair", 129.00, v=["Black", "Gray"],
              specs={"Back": "Mesh", "Arms": "Fixed loop arms", "Tilt": "Center tilt", "Weight capacity": "250 lb",
                     "Warranty": "3 years"}),
            F("Alderpoint", "Studio Drafting Chair", "stool", 279.00, v=["Black", "Gray"],
              specs={"Seat height": "22 to 32 in", "Foot ring": "Chrome, height adjustable", "Weight capacity": "275 lb"}),
            F("Velmora", "Arc Task Chair, First Edition", "chair", 349.00, v=["Graphite"], status="Discontinued",
              specs={"Back": "Mesh", "Arms": "2D adjustable", "Weight capacity": "275 lb", "Warranty": "12 years"}),
        ]),
        ("stools", "Stools", [
            F("Alderpoint", "Counter Stool, Bent Ash", "stool", 189.00, v=["Natural Ash", "Black Ash"],
              specs={"Seat height": "26 in", "Material": "Solid ash, bent plywood seat"}),
            F("Velmora", "Perch Sit-Stand Stool", "stool", 219.00, v=["Black", "Red", "Teal"],
              specs={"Seat height": "23 to 33 in", "Base": "Weighted, rocking"}),
            F("Tarnwick Essentials", "Lab Stool with Backrest", "stool", 149.00,
              v=[("18 to 24 in", None, {"Seat height": "18 to 24 in"}, "Black"),
                 ("24 to 32 in", 159.00, {"Seat height": "24 to 32 in"}, "Black")],
              specs={"Upholstery": "Vinyl, wipe clean", "Casters": "Hard floor"}),
        ]),
        ("guest-stacking", "Guest and stacking chairs", [
            F("Velmora", "Lumen Stacking Chair, Carton of 4", "stackchair", 449.00, unit="carton", pack=4,
              v=["White", "Charcoal", "Sage", "Coral"], specs={"Stacks": "Up to 10 high", "Shell": "Recycled polypropylene"}),
            F("Alderpoint", "Guest Chair with Arms", "stackchair", 239.00, v=["Walnut / Charcoal", "Oak / Gray"],
              specs={"Frame": "Solid hardwood", "Upholstery": "Commercial grade fabric"}),
            F("Tarnwick Essentials", "Folding Chair, Steel", "stackchair", 34.00, v=["Beige", "Black"],
              specs={"Frame": "18 gauge steel", "Weight capacity": "250 lb"}),
        ]),
        ("lounge", "Lounge seating", [
            F("Alderpoint", "Harbor Lounge Chair", "sofa", 899.00, v=["Fog Gray", "Ink Blue", "Rust"], lead=21,
              specs={"Upholstery": "Woven fabric, 100,000 double rubs", "Legs": "Solid oak"}),
            F("Alderpoint", "Harbor Two-Seat Sofa", "sofa", 1690.00, v=["Fog Gray", "Ink Blue"], lead=28,
              specs={"Seats": "2", "Upholstery": "Woven fabric, 100,000 double rubs"}),
            F("Velmora", "Pod Ottoman", "ottoman", 249.00, v=["Mustard", "Teal", "Gray"],
              specs={"Diameter": "18 in", "Height": "17 in"}),
        ]),
        ("chair-accessories", "Chair mats and accessories", [
            F("Tarnwick Essentials", "Chair Mat for Carpet", "mat", 59.00,
              v=[("36 x 48 in", None, {"Size": "36 x 48 in"}, "Clear"), ("46 x 60 in", 89.00, {"Size": "46 x 60 in"}, "Clear")],
              specs={"Pile": "Low to medium pile carpet", "Material": "Polycarbonate"}),
            F("Tarnwick Essentials", "Chair Mat for Hard Floors", "mat", 69.00,
              v=[("36 x 48 in", None, {"Size": "36 x 48 in"}, "Clear"), ("46 x 60 in", 99.00, {"Size": "46 x 60 in"}, "Clear")]),
            F("Velmora", "Soft Wheel Caster Set of 5", "caster", 39.00, v=["Black"], specs={"Stem": "7/16 x 7/8 in grip ring"}),
            F("Velmora", "Lumbar Support Cushion", "cushion", 45.00, v=["Black", "Gray"]),
        ]),
    ]),
    ("desks-tables", "Desks and Tables", "Height-adjustable and fixed desks, meeting and training tables, benching.", [
        ("standing-desks", "Height-adjustable desks", [
            F("Alderpoint", "Ascend Dual-Motor Standing Desk", "standdesk", 899.00, lead=10,
              v=[("48 x 24 in, Oak", 849.00, {"Top size": "48 x 24 in"}, "Oak"), ("60 x 30 in, Oak", None, {"Top size": "60 x 30 in"}, "Oak"),
                 ("72 x 30 in, Oak", 989.00, {"Top size": "72 x 30 in"}, "Oak"), ("60 x 30 in, White", None, {"Top size": "60 x 30 in"}, "White"),
                 ("60 x 30 in, Walnut", 949.00, {"Top size": "60 x 30 in"}, "Walnut")],
              specs={"Height range": "24.5 to 50 in", "Lift capacity": "330 lb", "Motors": "2", "Memory presets": "4",
                     "Warranty": "10 years frame, 7 years motors"},
              feats=["Anti-collision sensing", "Soft start and stop", "Cable tray included"]),
            F("Tarnwick Essentials", "Single-Motor Standing Desk", "standdesk", 499.00,
              v=[("48 x 24 in", None, {"Top size": "48 x 24 in"}, "White"), ("60 x 30 in", 549.00, {"Top size": "60 x 30 in"}, "White")],
              specs={"Height range": "28 to 47 in", "Lift capacity": "175 lb", "Motors": "1", "Warranty": "5 years"}),
            F("Alderpoint", "Ascend Desk Frame Only", "deskframe", 549.00, v=["Black", "White"],
              specs={"Fits tops": "48 to 80 in wide", "Height range": "24.5 to 50 in", "Lift capacity": "330 lb"}),
        ]),
        ("fixed-desks", "Fixed desks", [
            F("Alderpoint", "Linea Writing Desk", "desk", 429.00, v=["Oak", "Walnut"], specs={"Top size": "48 x 24 in", "Height": "29.5 in"}),
            F("Alderpoint", "L-Shaped Corner Desk", "desk", 749.00, v=["Gray Elm", "White"], specs={"Top size": "66 x 66 in", "Return": "24 in deep"}),
            F("Tarnwick Essentials", "Flip-Top Training Table", "table", 319.00,
              v=[("60 x 24 in", None, {"Top size": "60 x 24 in"}, "Gray"), ("72 x 24 in", 349.00, {"Top size": "72 x 24 in"}, "Gray")],
              specs={"Casters": "Locking", "Nests": "Yes"}),
        ]),
        ("meeting-tables", "Meeting and conference tables", [
            F("Alderpoint", "Commons Round Meeting Table, 42 in", "table", 689.00, v=["Oak", "White"], specs={"Diameter": "42 in", "Seats": "4"}),
            F("Alderpoint", "Commons Conference Table", "table", 1450.00, lead=21,
              v=[("8 ft", None, {"Top size": "96 x 42 in", "Seats": "8"}, "Oak"), ("10 ft", 1790.00, {"Top size": "120 x 48 in", "Seats": "10"}, "Oak"),
                 ("12 ft", 2190.00, {"Top size": "144 x 48 in", "Seats": "12"}, "Oak")],
              specs={"Power": "Two flip-up power modules"}),
            F("Alderpoint", "Cafe Table, Bar Height", "table", 389.00, v=["Black", "White"], specs={"Top size": "30 in round", "Height": "42 in"}),
        ]),
        ("benching", "Benching and screens", [
            F("Alderpoint", "Bench Workstation", "bench", 1290.00, lead=21,
              v=[("2-Person", None, {"Seats": "2"}, "White"), ("4-Person", 2390.00, {"Seats": "4"}, "White")],
              specs={"Top size": "60 x 30 in per seat", "Cable management": "Shared spine"}),
            F("Alderpoint", "Felt Privacy Screen", "screen", 129.00,
              v=[("48 in, Gray", None, {"Width": "48 in"}, "Gray"), ("60 in, Gray", 149.00, {"Width": "60 in"}, "Gray"),
                 ("60 in, Ink Blue", 149.00, {"Width": "60 in"}, "Ink Blue")],
              specs={"Material": "Recycled PET felt, 12 mm", "Mount": "Desk clamps included"}),
        ]),
        ("desk-tops", "Desk tops", [
            F("Alderpoint", "Laminate Desk Top", "desktop", 229.00,
              v=[("48 x 24 in", 189.00, {"Size": "48 x 24 in"}, "Oak"), ("60 x 30 in", None, {"Size": "60 x 30 in"}, "Oak"),
                 ("72 x 30 in", 269.00, {"Size": "72 x 30 in"}, "Oak")],
              specs={"Thickness": "1 in", "Edge": "2 mm PVC"}),
        ]),
    ]),
    ("storage", "Storage and Filing", "Filing cabinets, pedestals, bookcases, lockers and shelving.", [
        ("filing", "Filing cabinets", [
            F("Rackmore", "Vertical File Cabinet, 4-Drawer", "cabinet", 359.00, v=["Black", "Putty"], specs={"Drawers": "4", "Lock": "Keyed, all drawers"}),
            F("Rackmore", "Lateral File Cabinet, 2-Drawer, 36 in", "lateral", 429.00, v=["Black", "White", "Putty"], specs={"Drawers": "2", "Width": "36 in"}),
            F("Rackmore", "Lateral File Cabinet, 4-Drawer, 36 in", "lateral", 799.00, v=["Black", "White"], specs={"Drawers": "4", "Width": "36 in"}, lead=14),
            F("Rackmore", "Fireproof File Cabinet, 2-Drawer", "cabinet", 1190.00, v=["Beige"], specs={"Fire rating": "1 hour at 1700 F", "Drawers": "2"}),
        ]),
        ("pedestals", "Pedestals", [
            F("Alderpoint", "Mobile Pedestal, Box/Box/File", "pedestal", 289.00, v=["White", "Black", "Oak"], specs={"Drawers": "3", "Lock": "Central lock"}),
            F("Rackmore", "Steel Pedestal, File/File", "pedestal", 249.00, v=["Gray"], specs={"Drawers": "2"}),
        ]),
        ("bookcases", "Bookcases and cabinets", [
            F("Alderpoint", "Open Bookcase, 5-Shelf", "bookcase", 269.00, v=["Oak", "White", "Walnut"], specs={"Shelves": "5 (3 adjustable)", "Height": "72 in"}),
            F("Alderpoint", "Open Bookcase, 3-Shelf", "bookcase", 189.00, v=["Oak", "White"], specs={"Shelves": "3", "Height": "42 in"}),
            F("Rackmore", "Locking Storage Cabinet, 72 in", "cabinet2", 529.00, v=["Gray", "Black"], specs={"Shelves": "4 adjustable", "Lock": "3-point locking handle"}),
        ]),
        ("lockers", "Lockers", [
            F("Rackmore", "Single-Tier Locker, 12 in Wide", "locker", 269.00, v=["Gray", "Blue"], specs={"Doors": "1", "Ventilation": "Louvered"}),
            F("Rackmore", "Six-Door Box Locker", "locker", 639.00, v=["Gray"], specs={"Doors": "6"}),
            F("Rackmore", "Phone Locker, 10 Compartments", "locker", 349.00, v=["White"], specs={"Doors": "10", "Charging": "USB-A and USB-C in each"}),
        ]),
        ("shelving", "Shelving and bins", [
            F("Rackmore", "Boltless Steel Shelving", "shelf", 189.00,
              v=[("36 x 18 x 72 in", 149.00, {"Size": "36 x 18 x 72 in"}, "Gray"), ("48 x 24 x 72 in", None, {"Size": "48 x 24 x 72 in"}, "Gray"),
                 ("72 x 24 x 72 in", 259.00, {"Size": "72 x 24 x 72 in"}, "Gray")],
              specs={"Shelves": "5", "Capacity": "800 lb per shelf"}),
            F("Rackmore", "Wire Shelving Unit, Chrome", "shelf", 159.00,
              v=[("36 x 14 x 72 in", None, {"Size": "36 x 14 x 72 in"}, "Silver"), ("48 x 18 x 72 in", 189.00, {"Size": "48 x 18 x 72 in"}, "Silver")]),
            F("Tarnwick Essentials", "Stackable Storage Bin, 15 in", "bin", 8.49, v=["Blue", "Red", "Yellow"], specs={"Size": "15 x 8 x 7 in"}),
        ]),
    ]),
    ("office-supplies", "Office Supplies", "Writing, notebooks, staplers, organizers and labels.", [
        ("writing", "Pens, pencils and markers", [
            F("Folio & Finch", "Gel Pen, 0.7 mm, Box of 12", "pen", 14.99, unit="box", pack=12, v=["Black", "Blue", "Red"]),
            F("Tarnwick Essentials", "Ballpoint Pen, Medium, Box of 60", "pen", 17.49, unit="box", pack=60, v=["Black", "Blue"]),
            F("Deskwright", "Dry-Erase Marker Set, Chisel Tip, 8 Colors", "marker", 11.99, unit="set", pack=8, v=["Multi"]),
            F("Folio & Finch", "Fineliner Set, 0.4 mm, 10 Colors", "pen", 12.49, unit="set", pack=10, v=["Multi"]),
            F("Tarnwick Essentials", "Highlighter, Box of 12", "marker", 8.99, unit="box", pack=12, v=["Yellow", "Pink", "Green"]),
            F("Deskwright", "Mechanical Pencil, 0.5 mm, 12 Pack", "pen", 10.99, unit="pack", pack=12, v=["Charcoal"]),
        ]),
        ("notebooks", "Notebooks and pads", [
            F("Folio & Finch", "Hardcover Notebook, A5, Dot Grid", "notebook", 16.00, v=["Charcoal", "Forest", "Terracotta"], specs={"Pages": "192", "Paper": "100 gsm"}),
            F("Folio & Finch", "Spiral Notebook, Letter, College Ruled, 5 Pack", "notebook", 13.99, unit="pack", pack=5, v=["Multi"]),
            F("Tarnwick Essentials", "Legal Pad, Yellow, 12 Pack", "pad", 15.49, unit="pack", pack=12, v=["Canary"]),
            F("Folio & Finch", "Sticky Notes, 3 x 3 in, 12 Pads", "notes", 9.99, unit="pack", pack=12, v=["Canary", "Pastel Mix"]),
        ]),
        ("staplers", "Staplers and punches", [
            F("Deskwright", "Desktop Stapler, 25 Sheet", "stapler", 16.99, v=["Black", "Silver"]),
            F("Deskwright", "Heavy-Duty Stapler, 160 Sheet", "stapler", 49.99, v=["Charcoal"]),
            F("Deskwright", "Two-Hole Punch, 30 Sheet", "punch", 22.99, v=["Black"]),
            F("Tarnwick Essentials", "Standard Staples, 5000 Count", "smallbox", 3.49, unit="box", pack=5000, v=["Silver"]),
        ]),
        ("organizers", "Desk organizers", [
            F("Deskwright", "Mesh Desk Organizer, 5 Compartments", "organizer", 19.99, v=["Black", "Silver"]),
            F("Deskwright", "Monitor Riser with Drawer", "riser", 44.99, v=["Black", "White"], specs={"Size": "21 x 10 x 4.5 in", "Capacity": "40 lb"}),
            F("Deskwright", "Stackable Letter Tray, 3 Pack", "tray", 24.99, unit="pack", pack=3, v=["Black", "Clear"]),
            F("Alderpoint", "Bamboo Drawer Organizer", "tray", 27.99, v=["Natural"]),
        ]),
        ("labels", "Labels and label makers", [
            F("Tarnwick Essentials", "Address Labels, 1 x 2-5/8 in, 3000 Count", "labels", 24.99, unit="box", pack=3000, v=["White"]),
            F("Deskwright", "Label Tape, 12 mm, Black on White", "labeltape", 14.99, v=["White"]),
            F("Tarnwick Essentials", "Shipping Labels, 4 x 6 in, 500 Count", "labels", 29.99, unit="box", pack=500, v=["White"]),
            F("Deskwright", "Handheld Label Maker", "device", 59.99, v=["Charcoal"], specs={"Tape widths": "6, 9 and 12 mm", "Power": "6 AA batteries or adapter"}),
        ]),
    ]),
    ("paper-printing", "Paper and Printing", "Copy paper, toner and ink, envelopes, mailers and specialty paper.", [
        ("copy-paper", "Copy paper", [
            F("Folio & Finch", "Copy Paper, Letter, 20 lb, 92 Bright, Carton of 10 Reams", "carton", 54.99, unit="carton", pack=5000, v=["White"],
              specs={"Sheet size": "8.5 x 11 in", "Weight": "20 lb bond", "Brightness": "92", "Sheets": "5,000"}),
            F("Folio & Finch", "Copy Paper, Letter, 20 lb, 92 Bright, Single Ream", "ream", 6.49, unit="ream", pack=500, v=["White"],
              specs={"Sheet size": "8.5 x 11 in", "Weight": "20 lb bond", "Sheets": "500"}),
            F("Folio & Finch", "Premium Paper, Letter, 24 lb, 97 Bright, Carton", "carton", 72.99, unit="carton", pack=5000, v=["White"],
              specs={"Sheet size": "8.5 x 11 in", "Weight": "24 lb bond", "Brightness": "97"}),
            F("Folio & Finch", "Copy Paper, Legal, 20 lb, Carton", "carton", 69.99, unit="carton", pack=5000, v=["White"], specs={"Sheet size": "8.5 x 14 in"}),
            F("Tarnwick Essentials", "Recycled Copy Paper, 30% Post-Consumer, Carton", "carton", 58.99, unit="carton", pack=5000, v=["White"],
              specs={"Recycled content": "30% post-consumer"}),
            F("Folio & Finch", "Tabloid Paper, 11 x 17 in, 5 Reams", "carton", 64.99, unit="carton", pack=2500, v=["White"], specs={"Sheet size": "11 x 17 in"}),
        ]),
        ("toner-ink", "Toner and ink", [
            F("Tarnwick Essentials", "Toner Cartridge T410, High Yield", "toner", 119.99,
              v=[("Black", None, {"Yield": "12,000 pages"}, "Black"), ("Cyan", 139.99, {"Yield": "9,000 pages"}, "Teal"),
                 ("Magenta", 139.99, {"Yield": "9,000 pages"}, "Pink"), ("Yellow", 139.99, {"Yield": "9,000 pages"}, "Yellow")],
              specs={"Fits": "Tarnwick T410 series printers and compatibles"}),
            F("Tarnwick Essentials", "Toner Cartridge T220, Black", "toner", 79.99, v=["Black"], specs={"Yield": "3,000 pages"}),
            F("Tarnwick Essentials", "Ink Cartridge Set I-88, 4 Colors", "ink", 64.99, unit="set", pack=4, v=["Multi"]),
            F("Tarnwick Essentials", "Imaging Drum Unit D410", "toner", 139.99, v=["Charcoal"], specs={"Yield": "50,000 pages"}),
        ]),
        ("envelopes", "Envelopes and mailers", [
            F("Folio & Finch", "#10 Security Envelopes, Box of 500", "envelope", 39.99, unit="box", pack=500, v=["White"]),
            F("Folio & Finch", "Catalog Envelopes, 10 x 13 in, Box of 100", "envelope", 21.99, unit="box", pack=100, v=["Kraft"]),
            F("Boxenford", "Poly Mailers, 10 x 13 in, 100 Pack", "mailer", 18.99, unit="pack", pack=100, v=["White", "Gray"]),
            F("Boxenford", "Padded Bubble Mailers, #2, 50 Pack", "mailer", 24.99, unit="pack", pack=50, v=["Kraft"]),
        ]),
        ("specialty-paper", "Specialty paper", [
            F("Folio & Finch", "Cardstock, 65 lb, Letter, 250 Sheets", "ream", 15.99, unit="pack", pack=250, v=["White", "Natural"]),
            F("Folio & Finch", "Matte Presentation Paper, 100 Sheets", "ream", 22.99, unit="pack", pack=100, v=["White"]),
            F("Folio & Finch", "Plotter Paper Roll, 36 in x 150 ft", "roll", 42.99, unit="roll", v=["White"]),
            F("Folio & Finch", "Tracing Paper Roll, 24 in x 50 yd", "roll", 29.99, unit="roll", v=["Natural"]),
        ]),
    ]),
    ("technology", "Technology and Cables", "Monitor arms, docks, cables, keyboards, mice, headsets and surge protection.", [
        ("monitor-arms", "Monitor arms and stands", [
            F("Cobaltine", "Single Monitor Arm, Gas Spring", "monitorarm", 119.00, v=["Black", "White", "Silver"],
              specs={"Screen size": "17 to 32 in", "Load": "4.4 to 19.8 lb", "Mount": "Clamp or grommet", "VESA": "75 x 75 and 100 x 100"}),
            F("Cobaltine", "Dual Monitor Arm, Gas Spring", "monitorarm2", 219.00, v=["Black", "White"],
              specs={"Screen size": "17 to 32 in each", "Load": "4.4 to 19.8 lb each", "VESA": "75 x 75 and 100 x 100"}),
            F("Cobaltine", "Aluminum Laptop Stand", "laptopstand", 49.00, v=["Silver", "Space Gray"]),
        ]),
        ("docks", "Docks and hubs", [
            F("Cobaltine", "USB-C Docking Station, Dual Display", "dock", 189.00, v=["Space Gray"], specs={"Ports": "2 HDMI, 3 USB-A, 1 USB-C, Ethernet, audio", "Charging": "96 W"}),
            F("Cobaltine", "USB-C Hub, 7-in-1", "hub", 49.00, v=["Space Gray"], specs={"Ports": "HDMI, 3 USB-A, SD, microSD, USB-C"}),
            F("Cobaltine", "Dock Pro, 12 Ports", "dock", 279.00, v=["Black"], specs={"Displays": "Up to 3", "Charging": "100 W"}),
        ]),
        ("cables", "Cables and adapters", [
            F("Cobaltine", "USB-C to USB-C Cable, 100 W", "cable", 14.00,
              v=[("3 ft", None, {"Length": "3 ft"}, "Black"), ("6 ft", 17.00, {"Length": "6 ft"}, "Black"), ("10 ft", 22.00, {"Length": "10 ft"}, "Black")]),
            F("Cobaltine", "HDMI Cable, 4K", "cable", 12.00,
              v=[("6 ft", None, {"Length": "6 ft"}, "Black"), ("10 ft", 15.00, {"Length": "10 ft"}, "Black"), ("25 ft", 29.00, {"Length": "25 ft"}, "Black")]),
            F("Cobaltine", "DisplayPort Cable, 8K, 6 ft", "cable", 19.00, v=["Black"]),
            F("Cobaltine", "Cat6 Patch Cable", "cable", 6.00,
              v=[("3 ft", None, {"Length": "3 ft"}, "Blue"), ("7 ft", 7.50, {"Length": "7 ft"}, "Blue"),
                 ("14 ft", 9.50, {"Length": "14 ft"}, "Blue"), ("25 ft", 13.00, {"Length": "25 ft"}, "Blue")]),
            F("Cobaltine", "USB-C to HDMI Adapter", "adapter", 24.00, v=["Space Gray"]),
        ]),
        ("input", "Keyboards and mice", [
            F("Cobaltine", "Wireless Keyboard, Full Size", "keyboard", 49.00, v=["Black", "White"]),
            F("Cobaltine", "Ergonomic Split Keyboard", "keyboard", 119.00, v=["Black"]),
            F("Cobaltine", "Wireless Mouse, Silent Click", "mouse", 24.00, v=["Black", "Gray"]),
            F("Cobaltine", "Vertical Ergonomic Mouse", "mouse", 39.00, v=["Black"]),
            F("Cobaltine", "Wireless Keyboard and Mouse Set", "keyboard", 69.00, unit="set", v=["Black"]),
        ]),
        ("audio", "Headsets and speakerphones", [
            F("Cobaltine", "Office Headset, USB, Dual Ear", "headset", 69.00, v=["Black"]),
            F("Cobaltine", "Wireless Headset with Charging Dock", "headset", 159.00, v=["Black"], specs={"Range": "Up to 150 ft", "Talk time": "12 hours"}),
            F("Cobaltine", "Conference Speakerphone", "speaker", 129.00, v=["Charcoal"], specs={"Pickup": "360 degrees, up to 10 ft"}),
        ]),
        ("power", "Surge protection and power", [
            F("Wattmere", "Surge Protector, 8 Outlets, 2 USB", "powerstrip", 34.00,
              v=[("6 ft cord", None, {"Cord": "6 ft"}, "White"), ("12 ft cord", 39.00, {"Cord": "12 ft"}, "White")],
              specs={"Joule rating": "2,160 J"}),
            F("Wattmere", "Desk Power Grommet, 2 AC and USB-C", "grommet", 59.00, v=["Black", "White"]),
            F("Wattmere", "Under-Desk Power Strip, 6 Outlets", "powerstrip", 39.00, v=["Black"],
              specs={"Model": "WM-P6", "Mount": "Screw or clamp"}),
            F("Wattmere", "UPS Battery Backup, 850 VA", "ups", 139.00, v=["Black"], specs={"Outlets": "6 battery, 4 surge"}),
        ]),
    ]),
    ("lighting-electrical", "Lighting and Electrical", "LED lamps and panels, task lamps, cords and batteries.", [
        ("led-bulbs", "LED bulbs and tubes", [
            F("Lumbrel", "LED A19 Bulb, 60 W Equivalent, 4 Pack", "bulb", 12.99, unit="pack", pack=4,
              v=[("2700K", None, {"Color temperature": "2700K soft white"}, "White"), ("3000K", None, {"Color temperature": "3000K warm white"}, "White"),
                 ("4000K", None, {"Color temperature": "4000K cool white"}, "White")], specs={"Lumens": "800", "Dimmable": "Yes"}),
            F("Lumbrel", "LED BR30 Flood Bulb, 65 W Equivalent, 6 Pack", "bulb", 29.99, unit="pack", pack=6,
              v=[("2700K", None, {"Color temperature": "2700K"}, "White"), ("4000K", None, {"Color temperature": "4000K"}, "White")]),
            F("Lumbrel", "LED T8 Tube, 4 ft, 12 Pack", "tube", 79.99, unit="pack", pack=12,
              v=[("4000K", None, {"Color temperature": "4000K"}, "White"), ("5000K", None, {"Color temperature": "5000K"}, "White")]),
        ]),
        ("panels", "Panels and fixtures", [
            F("Lumbrel", "LED Flat Panel, 2 x 4 ft", "panel", 119.00,
              v=[("3500K", None, {"Color temperature": "3500K"}, "White"), ("4000K", None, {"Color temperature": "4000K"}, "White")], specs={"Lumens": "5,000"}),
            F("Lumbrel", "LED Flat Panel, 2 x 2 ft", "panel", 79.00, v=["White"], specs={"Lumens": "3,300", "Color temperature": "4000K"}),
            F("Lumbrel", "Linear Pendant, 4 ft", "pendant", 249.00, v=["Black", "White"]),
            F("Lumbrel", "LED Wall Pack, 40 W", "wallpack", 89.00, v=["Charcoal"]),
        ]),
        ("lamps", "Desk and floor lamps", [
            F("Lumbrel", "Dimmable LED Task Lamp", "lamp", 79.00, v=["Black", "White", "Brass"], specs={"Arm reach": "18 in", "Port": "USB-A charging"}),
            F("Lumbrel", "Arc Floor Lamp", "floorlamp", 189.00, v=["Black"]),
            F("Lumbrel", "Architect Clamp Lamp, LED", "lamp", 59.00, v=["Black", "White"]),
        ]),
        ("cords", "Extension cords and reels", [
            F("Wattmere", "Indoor Extension Cord, 16/3", "cord", 12.99,
              v=[("10 ft", None, {"Length": "10 ft"}, "White"), ("25 ft", 18.99, {"Length": "25 ft"}, "White")]),
            F("Wattmere", "Outdoor Extension Cord, 12/3", "cord", 39.99,
              v=[("25 ft", None, {"Length": "25 ft"}, "Orange"), ("50 ft", 59.99, {"Length": "50 ft"}, "Orange"), ("100 ft", 99.99, {"Length": "100 ft"}, "Orange")]),
            F("Wattmere", "Retractable Cord Reel, 40 ft", "reel", 89.00, v=["Yellow"]),
        ]),
        ("batteries", "Batteries", [
            F("Wattmere", "AA Alkaline Batteries, 24 Pack", "battery", 15.99, unit="pack", pack=24, v=["Charcoal"]),
            F("Wattmere", "AAA Alkaline Batteries, 24 Pack", "battery", 15.99, unit="pack", pack=24, v=["Charcoal"]),
            F("Wattmere", "9 V Alkaline Batteries, 8 Pack", "battery", 19.99, unit="pack", pack=8, v=["Charcoal"]),
            F("Wattmere", "CR2032 Coin Cells, 10 Pack", "coincell", 9.99, unit="pack", pack=10, v=["Silver"]),
        ]),
    ]),
    ("breakroom", "Breakroom", "Coffee, tea, cups, water, snacks, appliances and dishware.", [
        ("coffee-tea", "Coffee and tea", [
            F("Sorrelstone", "Whole Bean Coffee, House Blend, 2 lb", "coffee", 24.99, unit="bag", v=[("Medium Roast", None, {}, "Kraft"), ("Dark Roast", None, {}, "Charcoal")]),
            F("Sorrelstone", "Ground Coffee, Breakfast Blend, 2.5 lb", "coffee", 27.99, unit="bag", v=["Kraft"]),
            F("Sorrelstone", "Single-Serve Coffee Pods, 96 Count", "podbox", 49.99, unit="box", pack=96, v=[("Medium Roast", None, {}, "Rust"), ("Decaf", None, {}, "Forest")]),
            F("Sorrelstone", "Assorted Tea, 6 Flavors, 120 Bags", "teabox", 19.99, unit="box", pack=120, v=["Sage"]),
            F("Sorrelstone", "Hot Cocoa Packets, 50 Count", "teabox", 14.99, unit="box", pack=50, v=["Walnut"]),
        ]),
        ("cups", "Cups, lids and stirrers", [
            F("Mugworth", "Paper Hot Cups, 12 oz, 1000 Count", "cup", 69.99, unit="case", pack=1000, v=["White", "Kraft"]),
            F("Mugworth", "Hot Cup Lids, 12 to 20 oz, 1000 Count", "lid", 39.99, unit="case", pack=1000, v=["Black"]),
            F("Mugworth", "Compostable Cold Cups, 16 oz, 1000 Count", "cup", 89.99, unit="case", pack=1000, v=["Clear"]),
            F("Mugworth", "Wooden Stir Sticks, 7 in, 1000 Count", "sticks", 7.99, unit="box", pack=1000, v=["Natural"]),
        ]),
        ("water-snacks", "Water and snacks", [
            F("Sorrelstone", "Sparkling Water, Lime, 12 oz, 24 Cans", "can", 13.99, unit="case", pack=24, v=["Lime"]),
            F("Sorrelstone", "Spring Water, 16.9 oz, 24 Bottles", "bottle", 8.99, unit="case", pack=24, v=["Blue"]),
            F("Sorrelstone", "Trail Mix Packs, 1.5 oz, 48 Count", "snackbox", 39.99, unit="box", pack=48, v=["Orange"]),
            F("Sorrelstone", "Granola Bars, Variety, 48 Count", "snackbox", 32.99, unit="box", pack=48, v=["Mustard"]),
            F("Sorrelstone", "Sugar Packets, 2000 Count", "snackbox", 18.99, unit="box", pack=2000, v=["White"]),
        ]),
        ("appliances", "Breakroom appliances", [
            F("Tarnwick Essentials", "Electric Kettle, 1.7 L", "kettle", 39.99, v=["Stainless"]),
            F("Tarnwick Essentials", "Commercial Coffee Brewer, 12 Cup", "brewer", 189.00, v=["Black"]),
            F("Tarnwick Essentials", "Countertop Microwave, 1.1 cu ft", "microwave", 149.00, v=["Stainless"]),
            F("Tarnwick Essentials", "Compact Refrigerator, 3.2 cu ft", "fridge", 249.00, v=["Black", "Stainless"]),
            F("Tarnwick Essentials", "Hot and Cold Water Dispenser", "dispenser", 219.00, v=["White"]),
        ]),
        ("dishware", "Mugs and dishware", [
            F("Mugworth", "Ceramic Mug, 12 oz, 6 Pack", "mug", 29.99, unit="pack", pack=6, v=["White", "Slate", "Sage"]),
            F("Mugworth", "Stainless Flatware Set, 24 Pieces", "flatware", 34.99, unit="set", pack=24, v=["Stainless"]),
            F("Mugworth", "Glass Tumblers, 14 oz, 12 Pack", "tumbler", 27.99, unit="pack", pack=12, v=["Clear"]),
        ]),
    ]),
    ("cleaning", "Cleaning and Janitorial", "Cleaners, paper towels and tissue, waste receptacles, mops and gloves.", [
        ("cleaners", "Cleaners and disinfectants", [
            F("Sudsworth", "All-Purpose Cleaner, 32 oz, 12 Bottles", "spray", 44.99, unit="case", pack=12, v=["Citrus", "Natural"]),
            F("Sudsworth", "Disinfectant Spray, 19 oz, 12 Cans", "aerosol", 79.99, unit="case", pack=12, v=["Blue"]),
            F("Sudsworth", "Glass Cleaner, 1 gal, 4 Pack", "jug", 36.99, unit="case", pack=4, v=["Blue"]),
            F("Sudsworth", "Disinfecting Wipes, 80 Count, 6 Pack", "wipes", 34.99, unit="pack", pack=6, v=["Green"]),
            F("Sudsworth", "Foaming Hand Soap, 1 L Refill, 6 Pack", "jug", 54.99, unit="case", pack=6, v=["Sage"]),
            F("Sudsworth", "Hand Sanitizer Gel, 1 L Refill, 6 Pack", "jug", 59.99, unit="case", pack=6, v=["Clear"]),
        ]),
        ("paper-towels", "Paper towels and tissue", [
            F("Sudsworth", "Multifold Paper Towels, 4000 Count", "towelcase", 42.99, unit="case", pack=4000, v=["White", "Natural"]),
            F("Sudsworth", "Hardwound Roll Towels, 8 in, 6 Rolls", "roll", 49.99, unit="case", pack=6, v=["White"]),
            F("Sudsworth", "Toilet Tissue, 2-Ply, 80 Rolls", "towelcase", 69.99, unit="case", pack=80, v=["White"]),
            F("Sudsworth", "Facial Tissue, 30 Boxes", "tissue", 44.99, unit="case", pack=30, v=["Sage"]),
            F("Sudsworth", "Touchless Towel Dispenser", "towelbox", 129.00, v=["Black", "White"]),
        ]),
        ("waste", "Waste receptacles and liners", [
            F("Rackmore", "Round Waste Receptacle, 32 gal", "bin32", 54.99,
              v=[("Gray, Trash", None, {"Stream": "Landfill"}, "Gray"), ("Blue, Recycling", None, {"Stream": "Recycling"}, "Blue"),
                 ("Green, Compost", None, {"Stream": "Compost"}, "Green")]),
            F("Tarnwick Essentials", "Desk-Side Wastebasket, 7 gal", "basket", 9.99, v=["Black", "Blue"]),
            F("Sudsworth", "Trash Liners, 33 gal, 1.2 mil, 250 Count", "linerbox", 49.99, unit="case", pack=250, v=["Black", "Clear"]),
            F("Sudsworth", "Compostable Liners, 13 gal, 100 Count", "linerbox", 29.99, unit="box", pack=100, v=["Green"]),
            F("Rackmore", "Stainless Step Can, 13 gal", "stepcan", 89.00, v=["Stainless"]),
        ]),
        ("mops", "Mops, brooms and buckets", [
            F("Sudsworth", "Microfiber Flat Mop Kit", "mop", 59.99, unit="kit", v=["Blue"]),
            F("Sudsworth", "Mop Bucket with Wringer, 35 qt", "bucket", 89.99, v=["Yellow"]),
            F("Sudsworth", "Angle Broom and Dustpan Set", "broom", 24.99, unit="set", v=["Gray"]),
            F("Sudsworth", "Wet Floor Sign, 2-Sided", "wetsign", 19.99, v=["Yellow"]),
        ]),
        ("gloves", "Disposable gloves", [
            F("Cindral", "Nitrile Exam Gloves, 100 Count", "glovebox", 14.99, unit="box", pack=100,
              v=[("Small", None, {"Size": "Small"}, "Blue"), ("Medium", None, {"Size": "Medium"}, "Blue"),
                 ("Large", None, {"Size": "Large"}, "Blue"), ("X-Large", None, {"Size": "X-Large"}, "Blue")]),
            F("Cindral", "Latex-Free Vinyl Gloves, 100 Count", "glovebox", 9.99, unit="box", pack=100,
              v=[("Medium", None, {"Size": "Medium"}, "Clear"), ("Large", None, {"Size": "Large"}, "Clear")]),
        ]),
    ]),
    ("safety", "Safety and First Aid", "First aid, fire safety, protective equipment and safety signs.", [
        ("first-aid", "First aid", [
            F("Cindral", "First Aid Kit, 50 Person", "firstaid", 64.99, v=["Red"], specs={"Pieces": "196"}),
            F("Cindral", "First Aid Kit, 25 Person, Wall Mount", "firstaid", 44.99, v=["White"], specs={"Pieces": "141"}),
            F("Cindral", "Eyewash Station, Wall Mount", "firstaid", 79.99, v=["Green"]),
            F("Cindral", "Defibrillator Wall Cabinet with Alarm", "cabinetbox", 219.00, v=["White"]),
        ]),
        ("fire-safety", "Fire safety", [
            F("Cindral", "Fire Extinguisher, ABC, 5 lb", "extinguisher", 54.99, v=["Red"], specs={"Rating": "3-A:40-B:C"}),
            F("Cindral", "Fire Extinguisher, ABC, 10 lb", "extinguisher", 89.99, v=["Red"], specs={"Rating": "4-A:80-B:C"}),
            F("Cindral", "Semi-Recessed Extinguisher Cabinet", "cabinetbox", 129.00, v=["White"]),
            F("Cindral", "Fire Blanket, 4 x 6 ft", "pouch", 29.99, v=["Red"]),
            F("Cindral", "Smoke Alarm, 10-Year Battery", "alarm", 24.99, v=["White"]),
        ]),
        ("ppe", "Protective equipment", [
            F("Cindral", "Hard Hat, Ratchet Suspension", "hardhat", 18.99, v=["White", "Yellow", "Orange", "Blue"]),
            F("Cindral", "Hi-Vis Safety Vest, Class 2", "vest", 12.99,
              v=[("M/L", None, {"Size": "M/L"}, "Lime"), ("XL/2XL", None, {"Size": "XL/2XL"}, "Lime")]),
            F("Cindral", "Safety Glasses, Clear, 12 Pack", "glasses", 24.99, unit="pack", pack=12, v=["Clear"]),
            F("Cindral", "Cut-Resistant Work Gloves, Level A4", "glove", 11.99,
              v=[("Medium", None, {"Size": "Medium"}, "Gray"), ("Large", None, {"Size": "Large"}, "Gray"), ("X-Large", None, {"Size": "X-Large"}, "Gray")]),
            F("Cindral", "Disposable Dust Masks, 20 Pack", "mask", 21.99, unit="pack", pack=20, v=["White"]),
        ]),
        ("hearing", "Hearing protection", [
            F("Cindral", "Foam Earplugs, 200 Pairs", "earplugs", 29.99, unit="box", pack=200, v=["Orange"]),
            F("Cindral", "Folding Earmuffs", "earmuff", 19.99, v=["Charcoal"]),
        ]),
        ("signs", "Safety and door signs", [
            F("Plaquette", "LED Exit Sign, Battery Backup", "exitsign", 39.99, v=["Red"]),
            F("Plaquette", "Tactile Restroom Sign with Braille", "doorsign", 24.99,
              v=[("Men", None, {"Pictogram": "Men"}, "Charcoal"), ("Women", None, {"Pictogram": "Women"}, "Charcoal"),
                 ("All Gender", None, {"Pictogram": "All gender"}, "Charcoal")]),
            F("Plaquette", "Floor Marking Tape, 2 in x 108 ft", "tape", 21.99, v=[("Yellow", None, {}, "Yellow"), ("Yellow and Black", 24.99, {}, "Yellow")]),
            F("Plaquette", "Suite Number Sign Plate", "doorsign", 49.99, v=["Charcoal"], specs={"Customization": "Number and up to 2 lines of text"}),
            F("Plaquette", "Office Door Nameplate, Brushed", "nameplate", 34.99, v=["Silver", "Black"]),
        ]),
    ]),
    ("packaging", "Packaging and Shipping", "Boxes, tape, cushioning, stretch film and moving equipment.", [
        ("boxes", "Corrugated boxes", [
            F("Boxenford", "Corrugated Shipping Boxes, 25 Pack", "box", 34.99, unit="bundle", pack=25,
              v=[("8 x 8 x 8 in", 22.99, {"Inside size": "8 x 8 x 8 in"}, "Kraft"), ("12 x 12 x 12 in", None, {"Inside size": "12 x 12 x 12 in"}, "Kraft"),
                 ("16 x 12 x 8 in", 31.99, {"Inside size": "16 x 12 x 8 in"}, "Kraft"), ("18 x 18 x 18 in", 54.99, {"Inside size": "18 x 18 x 18 in"}, "Kraft"),
                 ("24 x 18 x 18 in", 69.99, {"Inside size": "24 x 18 x 18 in"}, "Kraft")],
              specs={"Strength": "32 ECT", "Style": "Regular slotted carton"}),
            F("Boxenford", "Large Moving Boxes, 10 Pack", "box", 29.99, unit="bundle", pack=10, v=["Kraft"], specs={"Inside size": "18 x 18 x 24 in"}),
            F("Boxenford", "File Storage Boxes, Letter/Legal, 12 Pack", "filebox", 39.99, unit="pack", pack=12, v=["White"]),
        ]),
        ("tape", "Tape and dispensers", [
            F("Boxenford", "Packing Tape, 2 in x 110 yd, 36 Rolls", "tape", 64.99, unit="case", pack=36, v=["Clear", "Tan"]),
            F("Boxenford", "Tape Gun Dispenser, 2 in", "tapegun", 14.99, v=["Red"]),
            F("Boxenford", "Masking Tape, 1 in x 60 yd, 36 Rolls", "tape", 59.99, unit="case", pack=36, v=["Natural"]),
            F("Boxenford", "Printed Fragile Tape, 6 Rolls", "tape", 19.99, unit="pack", pack=6, v=["Red"]),
        ]),
        ("cushioning", "Cushioning", [
            F("Boxenford", "Bubble Roll, 3/16 in, 12 in x 175 ft", "bubble", 29.99, unit="roll", v=["Clear"]),
            F("Boxenford", "Bubble Roll, 1/2 in, 24 in x 250 ft", "bubble", 69.99, unit="roll", v=["Clear"]),
            F("Boxenford", "Packing Peanuts, 14 cu ft", "bag", 34.99, unit="bag", v=["White"]),
            F("Boxenford", "Foam Sheets, 1/8 in, 12 x 12 in, 200 Pack", "foam", 26.99, unit="pack", pack=200, v=["White"]),
            F("Boxenford", "Kraft Packing Paper Roll, 30 lb, 24 in", "roll", 49.99, unit="roll", v=["Kraft"]),
        ]),
        ("stretch-film", "Stretch film", [
            F("Boxenford", "Stretch Film, 18 in x 1500 ft, 80 Gauge, 4 Rolls", "film", 74.99, unit="case", pack=4, v=["Clear"]),
            F("Boxenford", "Stretch Film Hand Dispenser", "filmtool", 24.99, v=["Black"]),
        ]),
        ("moving", "Moving equipment", [
            F("Boxenford", "Moving Blankets, 72 x 80 in, 12 Pack", "blanket", 119.99, unit="pack", pack=12, v=["Blue"]),
            F("Holtgrove", "Furniture Dolly, 18 x 30 in", "dolly", 39.99, v=["Charcoal"], specs={"Capacity": "1,000 lb"}),
            F("Holtgrove", "Convertible Hand Truck", "handtruck", 159.00, v=["Red"], specs={"Capacity": "800 lb upright, 1,000 lb cart"}),
            F("Holtgrove", "Panel Cart, 500 lb", "panelcart", 229.00, v=["Charcoal"]),
        ]),
    ]),
    ("install-hardware", "Install and Hardware", "Fasteners, tools, bits, cable management and adhesives for install crews.", [
        ("fasteners", "Fasteners and anchors", [
            F("Holtgrove", "Wood Screws, #8 x 1-1/4 in, 1 lb Box", "screws", 9.99, unit="box", v=["Silver"]),
            F("Holtgrove", "Drywall Anchors with Screws, 100 Pack", "screws", 12.99, unit="pack", pack=100, v=["White"]),
            F("Holtgrove", "Toggle Bolts, 1/4 in, 25 Pack", "screws", 17.99, unit="pack", pack=25, v=["Silver"]),
            F("Holtgrove", "Furniture Assembly Hardware Kit", "screws", 24.99, unit="kit", v=["Charcoal"]),
        ]),
        ("hand-tools", "Tools", [
            F("Holtgrove", "Cordless Drill/Driver, 20 V", "drill", 129.00, unit="kit", v=["Orange"], specs={"Battery": "2.0 Ah, charger included"}),
            F("Holtgrove", "Screwdriver Set, 12 Pieces", "screwdriver", 24.99, unit="set", v=["Red"]),
            F("Holtgrove", "Hex Key Set, SAE and Metric", "hexkeys", 16.99, unit="set", v=["Charcoal"]),
            F("Holtgrove", "Retractable Utility Knife", "knife", 9.99, v=["Orange"]),
            F("Holtgrove", "Cross-Line Laser Level", "level", 89.00, v=["Green"]),
            F("Holtgrove", "Tape Measure, 25 ft", "tapemeasure", 14.99, v=["Yellow"]),
            F("Holtgrove", "Rubber Mallet, 16 oz", "mallet", 11.99, v=["Black"]),
        ]),
        ("bits", "Bits and batteries", [
            F("Holtgrove", "Drill Bit Set, 29 Pieces", "bits", 39.99, unit="set", v=["Silver"]),
            F("Holtgrove", "Impact Driver Bits, 40 Pieces", "bits", 29.99, unit="set", v=["Charcoal"]),
            F("Holtgrove", "Spare Battery, 20 V, 4.0 Ah", "toolbattery", 79.00, v=["Orange"]),
        ]),
        ("cable-management", "Cable management", [
            F("Cobaltine", "Cable Ties, 8 in, 1000 Pack", "ties", 12.99, unit="pack", pack=1000, v=["Black", "Natural"]),
            F("Cobaltine", "Hook-and-Loop Cable Wraps, 50 Pack", "ties", 9.99, unit="pack", pack=50, v=["Multi"]),
            F("Cobaltine", "Under-Desk Cable Tray, 30 in", "cabletray", 34.99, v=["Black", "White"]),
            F("Cobaltine", "Cable Raceway Kit, 10 ft", "raceway", 27.99, unit="kit", v=["White"]),
            F("Cobaltine", "Vertical Cable Spine", "spine", 49.99, v=["Black", "White"]),
        ]),
        ("adhesives", "Adhesives and sealants", [
            F("Holtgrove", "Construction Adhesive, 10 oz, 12 Tubes", "caulk", 59.99, unit="case", pack=12, v=["Natural"]),
            F("Holtgrove", "Clear Silicone Sealant, 10 oz", "caulk", 8.99, v=["Clear"]),
            F("Holtgrove", "Heavy-Duty Mounting Tape, 1 in x 60 in", "tape", 9.99, v=["Gray"]),
            F("Holtgrove", "Wood Glue, 16 oz", "glue", 7.99, v=["Natural"]),
        ]),
    ]),
]

# Rough size and weight per shape: (w, d, h in inches, weight in lb, freight class)
SHAPE_DIMS = {
    "chair": (27, 26, 40, 42, "Parcel"), "stool": (20, 20, 34, 24, "Parcel"), "stackchair": (21, 22, 32, 14, "Parcel"),
    "sofa": (36, 32, 31, 70, "LTL"), "ottoman": (18, 18, 17, 12, "Parcel"), "mat": (48, 36, 0.2, 14, "Parcel"),
    "caster": (8, 6, 3, 2, "Parcel"), "cushion": (14, 4, 12, 1.5, "Parcel"), "standdesk": (60, 30, 50, 96, "LTL"),
    "deskframe": (60, 26, 50, 62, "LTL"), "desk": (48, 24, 29.5, 70, "LTL"), "table": (60, 30, 29, 85, "LTL"),
    "bench": (120, 60, 29, 210, "LTL"), "screen": (48, 1, 24, 9, "Parcel"), "desktop": (60, 30, 1, 48, "LTL"),
    "cabinet": (15, 25, 52, 98, "LTL"), "lateral": (36, 18, 28, 120, "LTL"), "pedestal": (16, 22, 27, 55, "Parcel"),
    "bookcase": (36, 14, 72, 85, "LTL"), "cabinet2": (36, 18, 72, 150, "LTL"), "locker": (12, 18, 72, 70, "LTL"),
    "shelf": (48, 24, 72, 90, "LTL"), "bin": (15, 8, 7, 1.2, "Parcel"), "pen": (7, 3, 1, 0.5, "Parcel"),
    "marker": (6, 4, 1, 0.6, "Parcel"), "notebook": (9, 6, 0.8, 1.1, "Parcel"), "pad": (12, 9, 3, 6, "Parcel"),
    "notes": (6, 3, 3, 1, "Parcel"), "stapler": (8, 2, 3, 1, "Parcel"), "punch": (12, 5, 3, 2.2, "Parcel"),
    "smallbox": (4, 3, 2, 1.2, "Parcel"), "organizer": (12, 6, 8, 2, "Parcel"), "riser": (21, 10, 4.5, 6, "Parcel"),
    "tray": (13, 10, 2.5, 2, "Parcel"), "labels": (11, 9, 2, 3, "Parcel"), "labeltape": (4, 4, 1, 0.2, "Parcel"),
    "device": (8, 4, 2, 1.2, "Parcel"), "carton": (18, 12, 11, 50, "Parcel"), "ream": (11, 8.5, 2, 5, "Parcel"),
    "toner": (14, 5, 5, 3, "Parcel"), "ink": (6, 4, 2, 0.6, "Parcel"), "envelope": (10, 5, 4, 6, "Parcel"),
    "mailer": (13, 10, 3, 3, "Parcel"), "roll": (36, 4, 4, 9, "Parcel"), "monitorarm": (8, 8, 18, 9, "Parcel"),
    "monitorarm2": (8, 8, 18, 15, "Parcel"), "laptopstand": (10, 9, 6, 2.5, "Parcel"), "dock": (8, 3, 1.2, 1.4, "Parcel"),
    "hub": (5, 2, 0.6, 0.3, "Parcel"), "cable": (6, 6, 1, 0.4, "Parcel"), "adapter": (4, 2, 1, 0.2, "Parcel"),
    "keyboard": (17, 5, 1, 1.6, "Parcel"), "mouse": (5, 3, 2, 0.3, "Parcel"), "headset": (8, 7, 3, 0.8, "Parcel"),
    "speaker": (5, 5, 1.5, 0.9, "Parcel"), "powerstrip": (12, 3, 2, 1.5, "Parcel"), "grommet": (4, 4, 5, 1, "Parcel"),
    "ups": (11, 4, 6, 12, "Parcel"), "bulb": (8, 6, 5, 1, "Parcel"), "tube": (49, 6, 6, 9, "Parcel"),
    "panel": (48, 24, 2, 20, "Parcel"), "pendant": (48, 4, 3, 15, "Parcel"), "wallpack": (10, 6, 7, 6, "Parcel"),
    "lamp": (8, 8, 18, 4, "Parcel"), "floorlamp": (40, 14, 76, 22, "Parcel"), "cord": (10, 10, 3, 2, "Parcel"),
    "reel": (12, 8, 12, 9, "Parcel"), "battery": (6, 4, 2, 1.4, "Parcel"), "coincell": (4, 3, 0.5, 0.1, "Parcel"),
    "coffee": (6, 4, 11, 2.2, "Parcel"), "podbox": (12, 8, 6, 3, "Parcel"), "teabox": (10, 5, 4, 1.2, "Parcel"),
    "cup": (17, 14, 16, 18, "Parcel"), "lid": (17, 14, 10, 9, "Parcel"), "sticks": (8, 3, 2, 1, "Parcel"),
    "can": (16, 11, 5, 20, "Parcel"), "bottle": (16, 11, 9, 26, "Parcel"), "snackbox": (12, 9, 8, 5, "Parcel"),
    "kettle": (9, 7, 10, 3, "Parcel"), "brewer": (10, 9, 15, 12, "Parcel"), "microwave": (20, 15, 12, 30, "Parcel"),
    "fridge": (19, 18, 33, 52, "LTL"), "dispenser": (12, 13, 39, 35, "Parcel"), "mug": (12, 8, 5, 5, "Parcel"),
    "flatware": (10, 6, 2, 3, "Parcel"), "tumbler": (14, 10, 6, 8, "Parcel"), "spray": (14, 10, 11, 30, "Parcel"),
    "aerosol": (12, 9, 9, 18, "Parcel"), "jug": (13, 13, 12, 36, "Parcel"), "wipes": (16, 11, 8, 12, "Parcel"),
    "towelcase": (17, 13, 15, 28, "Parcel"), "tissue": (24, 18, 12, 14, "Parcel"), "towelbox": (12, 9, 16, 8, "Parcel"),
    "bin32": (22, 22, 27, 12, "Parcel"), "basket": (14, 10, 15, 1.5, "Parcel"), "linerbox": (14, 10, 8, 22, "Parcel"),
    "stepcan": (16, 12, 26, 14, "Parcel"), "mop": (60, 18, 4, 5, "Parcel"), "bucket": (24, 15, 15, 14, "Parcel"),
    "broom": (48, 12, 4, 2.5, "Parcel"), "wetsign": (12, 1, 25, 3, "Parcel"), "glovebox": (10, 5, 3, 1.4, "Parcel"),
    "firstaid": (12, 4, 10, 6, "Parcel"), "cabinetbox": (16, 7, 24, 18, "Parcel"), "extinguisher": (6, 6, 16, 9, "Parcel"),
    "pouch": (6, 2, 8, 1.2, "Parcel"), "alarm": (6, 6, 2, 0.6, "Parcel"), "hardhat": (12, 10, 7, 1, "Parcel"),
    "vest": (12, 9, 1, 0.4, "Parcel"), "glasses": (10, 6, 4, 1.2, "Parcel"), "glove": (10, 5, 1, 0.3, "Parcel"),
    "mask": (8, 6, 4, 0.8, "Parcel"), "earplugs": (8, 6, 6, 1.6, "Parcel"), "earmuff": (8, 7, 4, 0.6, "Parcel"),
    "exitsign": (13, 3, 9, 3, "Parcel"), "doorsign": (8, 1, 8, 0.6, "Parcel"), "tape": (12, 12, 4, 3, "Parcel"),
    "nameplate": (10, 1, 2.5, 0.4, "Parcel"), "box": (24, 12, 6, 14, "Parcel"), "filebox": (24, 16, 4, 12, "Parcel"),
    "tapegun": (10, 4, 8, 1.4, "Parcel"), "bubble": (12, 12, 12, 4, "Parcel"), "bag": (40, 20, 20, 3, "Parcel"),
    "foam": (12, 12, 8, 3, "Parcel"), "film": (18, 12, 12, 24, "Parcel"), "filmtool": (18, 4, 4, 1.6, "Parcel"),
    "blanket": (24, 18, 18, 40, "Parcel"), "dolly": (30, 18, 6, 14, "Parcel"), "handtruck": (20, 18, 52, 38, "Parcel"),
    "panelcart": (48, 24, 40, 78, "LTL"), "screws": (5, 4, 3, 1.2, "Parcel"), "drill": (12, 10, 4, 6, "Parcel"),
    "screwdriver": (10, 6, 2, 2, "Parcel"), "hexkeys": (7, 3, 1, 0.8, "Parcel"), "knife": (7, 2, 1, 0.4, "Parcel"),
    "level": (6, 4, 6, 1.4, "Parcel"), "tapemeasure": (4, 2, 4, 0.9, "Parcel"), "mallet": (13, 4, 3, 1.4, "Parcel"),
    "bits": (8, 5, 2, 1.8, "Parcel"), "toolbattery": (6, 4, 3, 1.8, "Parcel"), "ties": (9, 4, 2, 1, "Parcel"),
    "cabletray": (30, 5, 4, 3, "Parcel"), "raceway": (60, 4, 2, 3, "Parcel"), "spine": (26, 5, 5, 5, "Parcel"),
    "caulk": (14, 10, 10, 9, "Parcel"), "glue": (3, 3, 8, 1.2, "Parcel"),
}

SHAPE_SPECS = {
    "chair": [("Seat height", "17 to 21 in"), ("Seat size", "20 x 19 in"), ("Base", "Nylon, 5 star"),
              ("Casters", "Dual wheel, carpet"), ("Assembly", "Required, tools included")],
    "stool": [("Base", "Steel, 5 star"), ("Assembly", "Required")],
    "stackchair": [("Seat height", "18 in"), ("Assembly", "None")],
    "sofa": [("Seat height", "17 in"), ("Assembly", "Attach legs"), ("Lead time", "Made to order")],
    "standdesk": [("Top thickness", "1 in"), ("Speed", "1.5 in per second"), ("Assembly", "Required, about 45 minutes")],
    "desk": [("Top thickness", "1.25 in"), ("Leveling glides", "Yes"), ("Assembly", "Required")],
    "table": [("Base", "Powder-coated steel"), ("Assembly", "Required")],
    "cabinet": [("Construction", "Welded steel"), ("Drawer slides", "Full extension, ball bearing")],
    "lateral": [("Construction", "Welded steel"), ("Anti-tip", "Interlock, one drawer at a time")],
    "locker": [("Construction", "24 gauge steel"), ("Lock", "Padlock hasp")],
    "shelf": [("Assembly", "Boltless, no tools")],
    "monitorarm": [("Cable management", "Integrated clips"), ("Rotation", "360 degrees"), ("Warranty", "10 years")],
    "monitorarm2": [("Cable management", "Integrated clips"), ("Warranty", "10 years")],
    "cable": [("Connectors", "Gold plated"), ("Jacket", "Braided nylon")],
    "powerstrip": [("Outlets", "6 to 8, 15 A"), ("Certification", "Listed for commercial use"), ("Warranty", "Lifetime connected equipment")],
    "bulb": [("Rated life", "15,000 hours"), ("Base", "E26")],
    "tube": [("Rated life", "50,000 hours"), ("Ballast", "Bypass, direct wire")],
    "panel": [("Rated life", "50,000 hours"), ("Dimming", "0 to 10 V")],
    "lamp": [("Rated life", "30,000 hours"), ("Dimming", "Touch, 5 levels")],
    "glovebox": [("Thickness", "4 mil"), ("Powder free", "Yes")],
    "hardhat": [("Type", "Type I, Class E"), ("Suspension", "4-point ratchet")],
    "box": [("Material", "Corrugated cardboard, single wall")],
    "tape": [("Adhesive", "Acrylic"), ("Thickness", "1.9 mil")],
    "coffee": [("Origin", "Central and South America"), ("Roasted in", "Portland, Oregon")],
    "cup": [("Material", "Paper, PLA lined")],
    "extinguisher": [("Gauge", "Pressure gauge, rechargeable"), ("Mount", "Wall bracket included")],
    "firstaid": [("Meets", "Workplace first aid kit guidance for its size")],
}

DESC = {
    "chair": "Built for full workdays: support where you need it and adjustments you can reach without standing up.",
    "standdesk": "A quiet, steady lift from seated to standing height, with memory presets for every user of the desk.",
    "desk": "A clean-lined desk in commercial-grade laminate that holds up to daily use.",
    "table": "A sturdy table for meetings, training and shared work, finished to match the rest of the range.",
    "cabinet": "Secure steel storage for files and supplies, built for years of daily use.",
    "lateral": "Wide drawers for letter and legal files side by side, with an interlock so only one drawer opens at a time.",
    "bookcase": "Open shelving in a durable finish, for books, binders and display.",
    "shelf": "Heavy-duty storage that goes together in minutes without bolts.",
    "monitorarm": "Lifts the screen to eye level and frees the desk, with smooth gas-spring movement.",
    "monitorarm2": "Two screens at eye level side by side, each adjusted on its own.",
    "cable": "A reliable cable for desks and meeting rooms.",
    "powerstrip": "Protected power where you need it, with outlets spaced for adapters.",
    "bulb": "Instant-on LED light with warm, even color at a fraction of the energy.",
    "panel": "Even, glare-free light for open offices and meeting rooms.",
    "coffee": "Roasted in small batches and packed the same week.",
    "carton": "Smooth, jam-free paper for everyday printing and copying.",
    "toner": "Crisp, consistent pages from the first sheet to the last.",
    "box": "Strong, lightweight boxes for shipping and storage.",
    "glovebox": "Comfortable, durable disposable gloves for cleaning and handling.",
    "extinguisher": "A rechargeable extinguisher for offices, kitchens and workshops.",
}


def money(x):
    return int(round(x * 100))


def upc(rng):
    digits = [2] + [rng.randint(0, 9) for _ in range(10)]
    s = 3 * sum(digits[0::2]) + sum(digits[1::2])
    return "".join(map(str, digits)) + str((10 - s % 10) % 10)


def build(rng):
    tables = {k: [] for k in ("customer", "users", "addresses", "warehouses", "categories", "brands", "products",
                              "price_tiers", "contract_prices", "stock", "cart_items", "orders", "order_lines",
                              "shipments", "invoices", "quotes", "quote_lines", "returns", "return_lines", "notices",
                              "notice_reads", "lists", "list_items", "settings", "tickets")}
    co = fiction.COMPANY
    tables["customer"].append({
        "id": 1, "account_no": "C-20417", "name": co["name"], "legal_name": "Fernlow Workspace Company LLC",
        "tax_id": "93-5550142", "terms": "Net 30", "credit_limit_cents": money(150000), "phone": co["phone"],
        "email": "ap@fernlow.test", "website": "fernlow.test", "since": "2019-03-11", "tier": "Trade Partner",
        "require_po": 1, "approval_limit_cents": money(5000), "tax_rate_bp": 0, "free_freight_cents": pricing.FREE_GROUND_CENTS,
        "rep_name": "Delphine Moreau", "rep_email": "delphine.moreau@tarnwicksupply.com", "rep_phone": "(503) 555-0187"})

    users = [
        (1, "purchasing@fernlow.test", "Fernlow Purchasing", "Shared purchasing login", "Administrator", co["phone"]),
        (2, "jules.navarro@fernlow.test", "Jules Navarro", "Purchasing Coordinator", "Buyer", "(503) 555-0143"),
        (3, "renata.hale@fernlow.test", "Renata Hale", "Principal and Founder", "Approver", "(503) 555-0140"),
        (4, "imani.caldwell@fernlow.test", "Imani Caldwell", "Office Manager", "Buyer", "(503) 555-0145"),
        (5, "elliot.sandoval@fernlow.test", "Elliot Sandoval", "Project Lead", "Buyer", "(503) 555-0151"),
        (6, "ruth.ambrose@fernlow.test", "Ruth Ambrose", "Finance Lead", "Viewer", "(503) 555-0148"),
    ]
    for uid, email, name, title, role, ph in users:
        tables["users"].append({"id": uid, "email": email, "password": "fernlow2026", "name": name, "title": title,
                                "role": role, "phone": ph, "active": 1,
                                "last_signin": (dt.datetime(2026, 10, 16, 8, 0) - dt.timedelta(days=uid * 3, hours=uid)).isoformat()})

    # addresses: HQ, workshop, job sites at key clients
    addrs = [
        dict(label="Fernlow HQ", kind="Bill and ship", attention="Accounts Payable", company=co["name"], line1=co["line1"],
             line2=co["line2"], city="Portland", state="OR", zip="97209", phone=co["phone"],
             instructions="Freight elevator on the Kestrel Ave side. Deliveries 8 AM to 4 PM.", is_default_ship=0, is_default_bill=1),
        dict(label="Fernlow Workshop", kind="Ship", attention="Marcus Bell", company=co["name"], line1="6620 N Millrace Rd",
             line2="Dock door 3", city="Portland", state="OR", zip="97217", phone="(503) 555-0155",
             instructions="Call the install crew lead 30 minutes before arrival. Liftgate required.", is_default_ship=1, is_default_bill=0),
    ]
    jobs = []
    for name, ind, city, st, street in fiction.KEY_CLIENTS[:8]:
        if name in ("Ridgefold Architects",):
            continue
        z = {"Beaverton": "97005", "Portland": "97214", "Lake Oswego": "97034", "Vancouver": "98662", "Hillsboro": "97124",
             "Tigard": "97223"}.get(city, "97201")
        addrs.append(dict(label="Job site: %s" % name, kind="Ship", attention="Fernlow install crew", company=name, line1=street,
                          line2=None, city=city, state=st, zip=z, phone="(503) 555-0155",
                          instructions="Site contact is on the job sheet. No deliveries before 7 AM.", is_default_ship=0, is_default_bill=0))
        jobs.append(name)
    for i, a in enumerate(addrs, 1):
        a["id"] = i
        a["active"] = 0 if a["company"] == "Pemberton Vale Insurance" else 1
        tables["addresses"].append(a)
    job_addr = {a["company"]: a["id"] for a in addrs if a["label"].startswith("Job site")}

    tables["warehouses"] = [
        {"code": "PDX", "name": "Portland DC", "city": "Portland", "state": "OR", "cutoff": "3:00 PM"},
        {"code": "KNT", "name": "Kent DC", "city": "Kent", "state": "WA", "cutoff": "2:00 PM"},
        {"code": "SAC", "name": "West Sacramento DC", "city": "West Sacramento", "state": "CA", "cutoff": "1:00 PM"},
    ]
    for i, b in enumerate(BRANDS, 1):
        tables["brands"].append({"id": i, "slug": b[0], "name": b[1], "blurb": b[2], "origin": b[3]})

    # catalog
    cid = 0
    sku_base = 10000
    used_skus = set()
    products = []
    for dsort, (dslug, dname, ddesc, subs) in enumerate(CATALOG, 1):
        cid += 1
        dept_id = cid
        tables["categories"].append({"id": dept_id, "slug": dslug, "name": dname, "parent_id": None, "description": ddesc, "sort": dsort})
        sku_n = sku_base + dsort * 1000
        for ssort, (sslug, sname, fams) in enumerate(subs, 1):
            cid += 1
            tables["categories"].append({"id": cid, "slug": sslug, "name": sname, "parent_id": dept_id, "description": None, "sort": ssort})
            for fam in fams:
                multi = len(fam["v"]) > 1
                for vi, var in enumerate(fam["v"]):
                    if var is None:
                        label, price, vspecs, color = "", None, {}, fam["color"] or "Black"
                    elif isinstance(var, str):
                        label, price, vspecs, color = var, None, {}, var
                    else:
                        label, price, vspecs, color = var
                        color = color or "Black"
                    sku_n += rng.randint(3, 19)
                    sku = "TW-%05d" % sku_n
                    assert sku not in used_skus
                    used_skus.add(sku)
                    name = fam["name"] + ((", " + label) if label and (multi or label not in fam["name"]) else "")
                    if label and not multi and label in ("White", "Black", "Silver", "Clear", "Natural", "Multi", "Kraft",
                                                         "Charcoal", "Red", "Orange", "Green", "Blue", "Yellow", "Gray",
                                                         "Space Gray", "Stainless", "Lime", "Mustard", "Walnut", "Sage",
                                                         "Canary", "Rust", "Forest", "Beige"):
                        name = fam["name"]
                    p = price if price is not None else fam["price"]
                    if price is None and multi and fam["shape"] in ("toner",) and vi > 0:
                        p = fam["price"]
                    w, d, h, wt, fclass = SHAPE_DIMS.get(fam["shape"], (10, 10, 10, 3, "Parcel"))
                    specs = []
                    specs.append(("Brand", fam["brand"]))
                    specs.append(("Color" if fam["shape"] not in ("bulb", "tube", "panel") else "Finish", color if color != "Multi" else "Assorted"))
                    seen = {"Brand", "Color", "Finish"}
                    for k, v in list(vspecs.items()) + list(fam["specs"].items()) + SHAPE_SPECS.get(fam["shape"], []):
                        if k not in seen:
                            specs.append((k, v))
                            seen.add(k)
                    if fam["pack"] > 1 and "Pack quantity" not in seen:
                        specs.append(("Pack quantity", "{:,}".format(fam["pack"])))
                    specs.append(("Dimensions", "%s W x %s D x %s H in" % (_n(w), _n(d), _n(h))))
                    specs.append(("Shipping weight", "%s lb" % _n(wt)))
                    if "Warranty" not in seen:
                        specs.append(("Warranty", rng.choice(["1 year", "2 years", "Limited lifetime"]) if p > 30 else "90 days"))
                    lead = fam["lead"] or (rng.choice([2, 3, 5]) if fclass == "LTL" else 1)
                    status = fam["status"] or "Active"
                    added = TODAY - dt.timedelta(days=rng.randint(60, 2200))
                    if fam["name"].startswith("Ascend") and "Walnut" in label:
                        added = dt.date(2026, 8, 3)
                        status = "New"
                    elif rng.random() < 0.04 and status == "Active":
                        added = TODAY - dt.timedelta(days=rng.randint(5, 55))
                        status = "New"
                    desc = fam["desc"] or DESC.get(fam["shape"]) or ("%s from %s, stocked in Portland, Kent and West Sacramento." % (fam["name"], fam["brand"]))
                    short = "%s. %s" % (fam["name"], desc.split(".")[0] + ".")
                    pid = dict(sku=sku, name=name, brand_id=BRAND_ID[fam["brand"]], category_id=cid, family=fam["name"],
                               variant=label or None, mfr_part="%s-%s%02d" % (MFR_PREFIX[fam["brand"]], "".join(c for c in fam["name"].upper() if c.isalpha())[:4], vi + 1 + rng.randint(0, 80)),
                               upc=upc(rng), short=short, description=desc, features=fam["feats"], specs=[list(s) for s in specs],
                               unit=fam["unit"], pack_qty=fam["pack"], list_cents=money(p), moq=1, lead_days=lead, status=status,
                               shape=fam["shape"], color=color, color_hex=COLORS.get(color, "#6a7280"),
                               accent_hex=_accent(fam["brand"]), weight_lb=wt,
                               dims={"w": w, "d": d, "h": h, "unit": "in"}, added=added.isoformat(),
                               rating=round(rng.uniform(3.6, 4.9), 1), reviews=rng.randint(0, 240), replacement_sku=None,
                               freight_class=fclass)
                    products.append(pid)
    # the discontinued first-edition Arc points at its successor
    arc_new = next(p for p in products if p["family"] == "Arc Mesh Task Chair" and p["variant"] == "Graphite")
    for p in products:
        if p["status"] == "Discontinued":
            p["replacement_sku"] = arc_new["sku"]
    tables["products"] = products
    by_sku = {p["sku"]: p for p in products}

    # price tiers and contract prices
    for p in products:
        lc = p["list_cents"]
        if lc < 2000:
            steps, disc = [1, 12, 48, 144], [0, 5, 10, 15]
        elif lc < 20000:
            steps, disc = [1, 5, 20, 50], [0, 4, 8, 12]
        else:
            steps, disc = [1, 3, 10, 25], [0, 3, 6, 10]
        bump = rng.choice([0, 0, 1, 2])
        for s, dd in zip(steps, disc):
            dd2 = dd + (bump if dd else 0)
            tables["price_tiers"].append({"sku": p["sku"], "min_qty": s, "unit_cents": int(round(lc * (100 - dd2) / 100.0))})
    contract_fams = {"Arc Mesh Task Chair", "Pivot Ergonomic Chair", "Ascend Dual-Motor Standing Desk", "Single Monitor Arm, Gas Spring",
                     "Dual Monitor Arm, Gas Spring", "Copy Paper, Letter, 20 lb, 92 Bright, Carton of 10 Reams",
                     "Whole Bean Coffee, House Blend, 2 lb", "Paper Hot Cups, 12 oz, 1000 Count", "Multifold Paper Towels, 4000 Count",
                     "Trash Liners, 33 gal, 1.2 mil, 250 Count", "Felt Privacy Screen", "Mobile Pedestal, Box/Box/File",
                     "Commons Conference Table", "Lumen Stacking Chair, Carton of 4", "All-Purpose Cleaner, 32 oz, 12 Bottles",
                     "Nitrile Exam Gloves, 100 Count", "Wireless Keyboard and Mouse Set", "Office Headset, USB, Dual Ear"}
    for p in products:
        if p["family"] in contract_fams and p["status"] != "Discontinued":
            pct = rng.choice([8, 10, 12, 14, 15, 18])
            tables["contract_prices"].append({"sku": p["sku"], "unit_cents": int(round(p["list_cents"] * (100 - pct) / 100.0)),
                                              "valid_to": "2026-12-31", "contract": "FW-2026 Workplace Agreement"})
    contract = {c["sku"]: c["unit_cents"] for c in tables["contract_prices"]}
    tiers = {}
    for t in tables["price_tiers"]:
        tiers.setdefault(t["sku"], []).append((t["min_qty"], t["unit_cents"]))

    # stock
    for p in products:
        big = p["freight_class"] == "LTL"
        out = rng.random() < 0.07 or p["status"] == "Discontinued"
        for wh, share in (("PDX", 1.0), ("KNT", 0.7), ("SAC", 0.5)):
            if out:
                qty = 0
            elif big:
                qty = max(0, int(rng.gauss(14, 9) * share))
            else:
                qty = max(0, int(rng.gauss(220, 160) * share))
            nq, nd = None, None
            if qty == 0 and p["status"] != "Discontinued":
                nq = rng.choice([12, 24, 40, 60, 120]) if big else rng.choice([100, 200, 500])
                nd = (TODAY + dt.timedelta(days=rng.randint(6, 34))).isoformat()
            tables["stock"].append({"sku": p["sku"], "wh": wh, "on_hand": qty, "next_qty": nq, "next_date": nd})
    # the recalled power strip is pulled from every warehouse
    recall = next(p for p in products if p["family"] == "Under-Desk Power Strip, 6 Outlets")
    for s in tables["stock"]:
        if s["sku"] == recall["sku"]:
            s["on_hand"], s["next_qty"], s["next_date"] = 0, 300, "2026-11-09"

    # orders
    def pick(fams=None, depts=None, shapes=None):
        pool = [p for p in products if p["status"] != "Discontinued"
                and (fams is None or p["family"] in fams)
                and (shapes is None or p["shape"] in shapes)
                and (depts is None or _dept_of(tables, p["category_id"]) in depts)]
        return rng.choice(pool)

    order_kinds = [
        ("office", 0.38, ["breakroom", "office-supplies", "paper-printing", "cleaning"], 1),
        ("job", 0.34, ["seating", "desks-tables", "storage", "technology"], None),
        ("install", 0.16, ["install-hardware", "packaging", "lighting-electrical"], 2),
        ("safety", 0.12, ["safety", "cleaning"], 1),
    ]
    start = dt.date(2025, 8, 4)
    days = (dt.date(2026, 10, 16) - start).days
    dates = sorted(start + dt.timedelta(days=rng.randint(0, days)) for _ in range(146))
    # guarantee a few recent orders in every state
    dates += [dt.date(2026, 10, d) for d in (2, 5, 6, 7, 8, 9, 9, 12, 13, 14, 15, 16, 16)]
    dates.sort()
    order_no = 104100
    po_n = 2025310
    inv_n = 88120
    ship_id = 0
    recall_ordered = False
    job_cycle = list(job_addr.items())
    for n, d in enumerate(dates):
        order_no += rng.randint(7, 41)
        r = rng.random()
        acc = 0
        kind = order_kinds[0]
        for k in order_kinds:
            acc += k[1]
            if r <= acc:
                kind = k
                break
        name_k, _w, depts, addr_id = kind
        job_ref = None
        if name_k == "job":
            client, addr_id = job_cycle[n % len(job_cycle)]
            job_ref = "JOB-%d-%03d %s" % (d.year, 10 + (n * 7) % 90, client)
        nlines = rng.randint(1, 4) if name_k == "job" else rng.randint(2, 8)
        lines = []
        seen = set()
        for _ in range(nlines):
            p = pick(depts=depts)
            if p["sku"] in seen:
                continue
            seen.add(p["sku"])
            if p["freight_class"] == "LTL" or p["list_cents"] > 30000:
                q = rng.choice([1, 2, 4, 6, 8, 12]) if name_k == "job" else rng.choice([1, 2])
            elif p["list_cents"] > 5000:
                q = rng.choice([1, 2, 3, 4, 6])
            else:
                q = rng.choice([1, 2, 3, 4, 5, 6, 10, 12, 24])
            lines.append([p, q])
        if not recall_ordered and dt.date(2026, 4, 1) < d < dt.date(2026, 6, 30) and name_k == "job":
            lines.append([recall, 6])
            recall_ordered = True
        addr = next(a for a in addrs if a["id"] == addr_id)
        method = "LTL Freight" if any(p["freight_class"] == "LTL" for p, _ in lines) else rng.choice(["Ground", "Ground", "Ground", "2nd Day", "Will Call"])
        priced = []
        for p, q in lines:
            u = pricing.unit_price(tiers[p["sku"]], q, contract.get(p["sku"]))
            priced.append((p, q, u))
        tot = pricing.totals([(q, u, p["weight_lb"]) for p, q, u in priced], method, addr["state"])
        age = (TODAY - d).days
        uid = rng.choice([1, 1, 2, 2, 4, 5]) if name_k != "job" else rng.choice([1, 5, 5, 2])
        placed = dt.datetime.combine(d, dt.time(rng.randint(7, 16), rng.choice([2, 11, 17, 24, 36, 41, 48, 53])))
        status, approved = "Delivered", None
        if tot["total"] > 500000:
            approved = "Renata Hale"
        if age <= 3:
            status = "Processing"
            if tot["total"] > 500000 and n == len(dates) - 1:
                status, approved = "Pending approval", None
        elif age <= 6:
            status = rng.choice(["Shipped", "Shipped", "Partially shipped"])
        elif age <= 14:
            status = rng.choice(["Delivered", "Shipped", "Partially shipped"])
        if rng.random() < 0.025 and age > 20:
            status = "Cancelled"
        po = "PO-%d" % po_n
        po_n += rng.randint(1, 9)
        ono = "SO-%d" % order_no
        reqd = (d + dt.timedelta(days=rng.choice([3, 5, 7, 10, 14]))).isoformat() if name_k == "job" else None
        order = {"order_no": ono, "po_number": po, "job_ref": job_ref, "user_id": uid, "placed_at": placed.isoformat(),
                 "status": status, "ship_address_id": addr_id, "ship_to": _addr_text(addr), "ship_method": method,
                 "requested_date": reqd, "subtotal_cents": tot["subtotal"], "freight_cents": tot["freight"],
                 "tax_cents": tot["tax"], "total_cents": tot["total"],
                 "notes": rng.choice([None, None, None, "Please call before delivery.", "Deliver to the loading dock.",
                                      "Partial shipments OK.", "Hold for the install date if possible."]),
                 "quote_no": None, "source": rng.choice(["Web", "Web", "Web", "Phone", "Email"]),
                 "approved_by": approved, "cancelled_at": None, "cancel_reason": None}
        if status == "Cancelled":
            order["cancelled_at"] = (placed + dt.timedelta(hours=rng.randint(2, 30))).isoformat()
            order["cancel_reason"] = rng.choice(["Ordered in error", "Client changed the specification", "Duplicate order"])
        tables["orders"].append(order)
        partial_line = rng.randrange(len(priced)) if status == "Partially shipped" else -1
        for ln, (p, q, u) in enumerate(priced, 1):
            shipped = q
            bo = 0
            if status in ("Processing", "Pending approval", "Cancelled"):
                shipped = 0
            elif ln - 1 == partial_line:
                shipped = q // 2
                bo = q - shipped
            tables["order_lines"].append({"order_no": ono, "line_no": ln, "sku": p["sku"], "name": p["name"], "qty": q,
                                          "unit_cents": u, "qty_shipped": shipped, "qty_backordered": bo})
        if status in ("Delivered", "Shipped", "Partially shipped"):
            ship_id += 1
            sd = placed + dt.timedelta(days=rng.choice([0, 1, 1, 2]), hours=rng.randint(2, 6))
            carrier = {"LTL Freight": "Cascade Freightways", "Will Call": "Will call"}.get(method, rng.choice(["Parcelwing", "Northstar Express"]))
            dd = None
            if status == "Delivered":
                dd = (sd + dt.timedelta(days=rng.choice([1, 2, 3, 4]))).replace(hour=rng.randint(9, 16))
            tables["shipments"].append({
                "id": ship_id, "order_no": ono, "wh": rng.choice(["PDX", "PDX", "PDX", "KNT", "SAC"]), "carrier": carrier,
                "service": method, "tracking": None if method == "Will Call" else "%s%010d" % ({"Cascade Freightways": "CFW", "Parcelwing": "PW", "Northstar Express": "NX"}[carrier], rng.randint(10 ** 9, 10 ** 10 - 1)),
                "shipped_at": sd.isoformat(), "delivered_at": dd.isoformat() if dd else None,
                "packages": max(1, sum(q for _, q, _ in priced) // 6), "weight_lb": tot["weight"],
                "lines": [[ln, (q if ln - 1 != partial_line else q // 2)] for ln, (_p, q, _u) in enumerate(priced, 1)]})
            inv_n += rng.randint(3, 14)
            issued = sd.date()
            due = issued + dt.timedelta(days=30)
            paid_at = issued + dt.timedelta(days=rng.choice([18, 22, 26, 28, 29, 31, 34, 41]))
            if paid_at > TODAY:
                paid, pstat, pat, ref = 0, "Open", None, None
            else:
                paid, pstat, pat, ref = tot["total"], "Paid", paid_at.isoformat(), "ACH %d" % rng.randint(400000, 499999)
            if pstat == "Open" and due < TODAY:
                pstat = "Overdue"
            tables["invoices"].append({"invoice_no": "INV-%d" % inv_n, "order_no": ono, "issued": issued.isoformat(), "due": due.isoformat(),
                                       "subtotal_cents": tot["subtotal"], "freight_cents": tot["freight"], "tax_cents": tot["tax"],
                                       "total_cents": tot["total"], "paid_cents": paid, "status": pstat, "paid_at": pat, "pay_ref": ref})
    # one large job order waiting for the approver (over the $5,000 approval limit)
    order_no += 23
    big = [(next(p for p in products if p["family"] == "Arc Mesh Task Chair" and p["variant"] == "Slate Blue"), 12),
           (next(p for p in products if p["family"] == "Ascend Dual-Motor Standing Desk" and p["variant"] == "60 x 30 in, Oak"), 6),
           (next(p for p in products if p["family"] == "Dual Monitor Arm, Gas Spring" and p["variant"] == "Black"), 6)]
    addr = next(a for a in addrs if a["company"] == "Quenby Robotics")
    priced = [(p, q, pricing.unit_price(tiers[p["sku"]], q, contract.get(p["sku"]))) for p, q in big]
    tot = pricing.totals([(q, u, p["weight_lb"]) for p, q, u in priced], "LTL Freight", addr["state"])
    ono = "SO-%d" % order_no
    tables["orders"].append({"order_no": ono, "po_number": "PO-%d" % (po_n + 4), "job_ref": "JOB-2026-118 Quenby Robotics",
                             "user_id": 5, "placed_at": "2026-10-16T15:42:00", "status": "Pending approval",
                             "ship_address_id": addr["id"], "ship_to": _addr_text(addr), "ship_method": "LTL Freight",
                             "requested_date": "2026-10-30", "subtotal_cents": tot["subtotal"], "freight_cents": tot["freight"],
                             "tax_cents": tot["tax"], "total_cents": tot["total"],
                             "notes": "Phase 1 of the engineering floor. Deliver after 10 AM.", "quote_no": None, "source": "Web",
                             "approved_by": None, "cancelled_at": None, "cancel_reason": None})
    for ln, (p, q, u) in enumerate(priced, 1):
        tables["order_lines"].append({"order_no": ono, "line_no": ln, "sku": p["sku"], "name": p["name"], "qty": q,
                                      "unit_cents": u, "qty_shipped": 0, "qty_backordered": 0})

    # make sure some invoices are overdue and one is part paid (Fernlow's finance lead chases these)
    opens = [i for i in tables["invoices"] if i["status"] == "Paid" and dt.date.fromisoformat(i["due"]) < TODAY - dt.timedelta(days=5)
             and dt.date.fromisoformat(i["due"]) > TODAY - dt.timedelta(days=60)]
    for inv in opens[-3:]:
        inv.update(paid_cents=0, status="Overdue", paid_at=None, pay_ref=None)
    if opens[:-3]:
        inv = opens[-4]
        inv.update(paid_cents=inv["total_cents"] // 2, status="Partially paid", paid_at=None, pay_ref="ACH %d" % rng.randint(400000, 499999))

    # quotes
    qn = 2600
    custom = [("Custom reception desk, 96 in, white oak veneer, quartz transaction top", 640000),
              ("Acoustic ceiling baffles, 48 in, charcoal felt", 21500),
              ("Phone booth, single person, with ventilation and lighting", 1190000),
              ("Wall-mounted whiteboard, 8 x 4 ft, magnetic glass", 89000),
              ("Custom millwork cubbies, 12 compartment", 245000),
              ("Upholstered banquette, 10 ft, client fabric", 410000),
              ("Laminate countertop with integrated grommets, 144 in", 98000)]
    qstatuses = ["Accepted", "Accepted", "Accepted", "Quoted", "Quoted", "Declined", "Expired", "Expired", "In review", "Submitted"]
    qdates = sorted([TODAY - dt.timedelta(days=rng.randint(30, 200)) for _ in range(16)]
                    + [TODAY - dt.timedelta(days=x) for x in (24, 17, 11, 8, 4, 2)])
    order_by_job = [o for o in tables["orders"] if o["job_ref"]]
    for i, qd in enumerate(qdates):
        qn += rng.randint(3, 17)
        age = (TODAY - qd).days
        if age < 6:
            st = rng.choice(["Submitted", "In review"])
        elif age < 25:
            st = rng.choice(["Quoted", "Quoted", "In review", "Accepted"])
        else:
            st = rng.choice(["Accepted", "Accepted", "Declined", "Expired", "Quoted"])
        client = jobs[i % len(jobs)]
        qno = "Q-26-%04d" % qn if qd.year == 2026 else "Q-25-%04d" % qn
        valid = qd + dt.timedelta(days=30)
        if st == "Quoted" and valid < TODAY:
            st = "Expired"
        q = {"quote_no": qno, "user_id": rng.choice([1, 5, 2]), "created": dt.datetime.combine(qd, dt.time(rng.randint(8, 16), rng.randint(0, 59))).isoformat(),
             "status": st, "title": "%s fit-out" % client, "job_ref": "JOB-%d-%03d %s" % (qd.year, 10 + i * 3, client),
             "needed_by": (qd + dt.timedelta(days=rng.choice([21, 28, 35, 45]))).isoformat(), "ship_address_id": job_addr.get(client, 2),
             "notes": rng.choice(["Pricing for 2 phases if possible.", "Client needs delivery in one drop.", "Please include freight to site.",
                                  "Matching finishes across all pieces.", None]),
             "valid_until": valid.isoformat() if st in ("Quoted", "Accepted", "Declined", "Expired") else None,
             "rep_note": None, "responded_at": None, "freight_cents": None, "order_no": None}
        nl = rng.randint(2, 6)
        qlines = []
        for ln in range(1, nl + 1):
            if rng.random() < 0.3:
                desc, cents = rng.choice(custom)
                sku = None
            else:
                p = pick(depts=["seating", "desks-tables", "storage", "technology", "lighting-electrical"])
                desc, cents, sku = p["name"], p["list_cents"], p["sku"]
            qty = rng.choice([1, 2, 4, 6, 8, 10, 12, 20])
            tgt = int(cents * rng.choice([0.8, 0.85, 0.9])) if rng.random() < 0.5 else None
            quoted = int(cents * rng.choice([0.82, 0.86, 0.88, 0.9, 0.93])) if st not in ("Submitted", "In review") else None
            qlines.append({"quote_no": qno, "line_no": ln, "sku": sku, "description": desc, "qty": qty, "target_cents": tgt, "quoted_cents": quoted})
        if st not in ("Submitted", "In review"):
            q["responded_at"] = (dt.datetime.fromisoformat(q["created"]) + dt.timedelta(days=rng.randint(1, 4), hours=3)).isoformat()
            q["freight_cents"] = rng.choice([0, 18500, 24500, 36000])
            q["rep_note"] = rng.choice(["Pricing reflects your Trade Partner tier. Lead time 3 to 4 weeks from approval.",
                                        "Custom items need a signed drawing before production.",
                                        "Freight is to the job site with liftgate. Valid 30 days.",
                                        "We matched the target price on most lines; the custom pieces are at cost plus 12%."])
        if st == "Accepted" and order_by_job:
            cand = [o for o in order_by_job if o["placed_at"][:10] > q["created"][:10] and not o["quote_no"]]
            if cand:
                cand[0]["quote_no"] = qno
                q["order_no"] = cand[0]["order_no"]
                cand[0]["source"] = "Quote"
        tables["quotes"].append(q)
        tables["quote_lines"].extend(qlines)

    # returns
    delivered = [o for o in tables["orders"] if o["status"] == "Delivered"]
    rma = 5100
    reasons = ["Damaged in transit", "Wrong item shipped", "Ordered in error", "Defective", "No longer needed"]
    for o in rng.sample(delivered, 7):
        rma += rng.randint(4, 30)
        lines = [l for l in tables["order_lines"] if l["order_no"] == o["order_no"]]
        l = rng.choice(lines)
        created = dt.datetime.fromisoformat(o["placed_at"]) + dt.timedelta(days=rng.randint(4, 20))
        if created.date() >= TODAY:
            continue
        st = "Credited" if (TODAY - created.date()).days > 21 else rng.choice(["Approved", "Awaiting return", "Received"])
        qty = max(1, min(l["qty"], rng.choice([1, 1, 2])))
        tables["returns"].append({"rma_no": "RMA-%d" % rma, "order_no": o["order_no"], "user_id": rng.choice([1, 2, 5]),
                                  "created": created.isoformat(), "status": st, "reason": rng.choice(reasons),
                                  "resolution": rng.choice(["Credit", "Replacement"]), "comments": rng.choice([
                                      "Box arrived crushed on one corner.", "Received the wrong color.", "One unit does not power on.",
                                      "Client changed the finish.", None]),
                                  "credit_cents": qty * l["unit_cents"] if st == "Credited" else None})
        tables["return_lines"].append({"rma_no": "RMA-%d" % rma, "line_no": l["line_no"], "qty": qty})

    # notices
    paper_skus = [p["sku"] for p in products if p["category_id"] == _cat_id(tables, "copy-paper") and p["brand_id"] == BRAND_ID["Folio & Finch"]]
    toner_skus = [p["sku"] for p in products if p["shape"] == "toner"]
    chair_old = next(p for p in products if p["status"] == "Discontinued")
    walnut = [p["sku"] for p in products if p["family"] == "Ascend Dual-Motor Standing Desk" and "Walnut" in (p["variant"] or "")]
    notices = [
        ("2026-10-14", "Price change", "Folio & Finch copy paper prices rise on November 1",
         "List and contract prices for Folio & Finch copy paper go up 6.5% on Nov 1, 2026.",
         "Folio & Finch has raised mill prices for the fourth quarter. From Nov 1, 2026, list and contract prices for all "
         "Folio & Finch copy paper go up 6.5%. Orders placed by 11:59 PM on Oct 31 are billed at today's prices, even if "
         "they ship later. Tarnwick Essentials recycled copy paper is not affected.", "info", 1, paper_skus),
        ("2026-10-12", "Product recall", "Safety recall: Wattmere Under-Desk Power Strip, 6 Outlets (model WM-P6)",
         "Stop using WM-P6 power strips with lot codes 2604 to 2611. Free replacement or full credit.",
         "Wattmere Electric is recalling the Under-Desk Power Strip, 6 Outlets, model WM-P6, lot codes 2604 to 2611 (printed "
         "on the label under the strip). The outlet housing can crack and expose live parts. Stop using affected strips "
         "now and unplug them. Request a return from the order the strips came on, with the reason Defective, and we will "
         "send a replacement or credit the full price. New stock arrives Nov 9.", "high", 1, [recall["sku"]]),
        ("2026-10-08", "Shipping", "Thanksgiving week delivery schedule",
         "No deliveries on Nov 26 and 27. Order cutoff moves to noon on Nov 25.",
         "All three warehouses close on Thursday Nov 26 and Friday Nov 27. Orders placed by noon on Wednesday Nov 25 ship "
         "the same day; later orders ship on Monday Nov 30. LTL freight deliveries booked for that week will be "
         "rescheduled by your account manager.", "info", 0, []),
        ("2026-10-01", "Discontinued", "Velmora Arc Task Chair, First Edition is discontinued",
         "Replaced by the Arc Mesh Task Chair. Contract pricing carries over.",
         "Velmora has ended production of the Arc Task Chair, First Edition. The Arc Mesh Task Chair replaces it, with the "
         "same frame and a new mesh back, in four colors. Your contract price for the Arc range applies to the new chair. "
         "Replacement parts for the first edition stay available until 2031.", "info", 0, [chair_old["sku"], arc_new["sku"]]),
        ("2026-09-24", "Warehouse", "Kent DC closed on Oct 23 for the annual stock count",
         "Orders that would ship from Kent on Oct 23 ship from Portland or on Oct 26.",
         "Our Kent, Washington warehouse is closed on Friday Oct 23 for its annual stock count. Orders are routed to Portland "
         "where stock allows; anything that can only ship from Kent leaves on Monday Oct 26.", "info", 0, []),
        ("2026-09-15", "Contract", "Your FW-2026 Workplace Agreement prices are live",
         "Contract prices now show on product pages and in your cart, valid to Dec 31, 2026.",
         "The FW-2026 Workplace Agreement between Fernlow Workspace Co. and Tarnwick Supply is active. Contract prices show as "
         "Your price on product pages and apply automatically in the cart when they are lower than the quantity price.",
         "info", 0, []),
        ("2026-09-02", "Freight", "Free ground freight now starts at $750",
         "Ground orders of $750 or more in goods ship free.",
         "From Sep 2, 2026, ground shipping is free on orders with $750 or more in goods (before tax). LTL freight, express "
         "services and will call are unchanged.", "info", 0, []),
        ("2026-08-20", "System", "Scheduled maintenance on Sunday Aug 23, 1 AM to 5 AM",
         "The portal will be unavailable for up to four hours.",
         "We are upgrading the ordering portal. Phone and email orders are taken as usual during the window.", "info", 0, []),
        ("2026-08-05", "New products", "New: Alderpoint Ascend standing desks in walnut",
         "The Ascend Dual-Motor Standing Desk now comes with a walnut top.",
         "The Ascend Dual-Motor Standing Desk is now available with a 60 x 30 in walnut top, stocked in Portland.", "info", 0, walnut),
        ("2026-07-15", "Shipping", "Longer will-call hours at Portland DC",
         "Pick up from 6:30 AM to 5:30 PM, Monday to Friday.",
         "Will-call orders at Portland DC can now be collected from 6:30 AM to 5:30 PM. Bring your order number and photo ID.", "info", 0, []),
        ("2026-06-30", "Price change", "Toner prices adjusted on July 15",
         "Tarnwick Essentials toner prices change on Jul 15, 2026.",
         "Black toner prices drop 4% and color toner prices rise 3% on July 15, 2026.", "info", 0, toner_skus),
        ("2026-05-12", "Holiday", "Memorial Day schedule",
         "Closed Monday May 25; orders ship on Tuesday May 26.", "All warehouses are closed on Monday May 25, 2026.", "info", 0, []),
    ]
    for i, (posted, kind, title, summary, body, sev, pinned, skus) in enumerate(notices, 1):
        tables["notices"].append({"id": i, "posted": posted, "kind": kind, "title": title, "summary": summary, "body": body,
                                  "severity": sev, "pinned": pinned, "skus": skus})
        if i > 3:
            tables["notice_reads"].append({"notice_id": i, "user_id": 1, "read_at": posted + "T10:00:00"})

    # saved lists
    lists = [
        ("Monthly breakroom restock", "Imani reorders this on the first Monday of the month.",
         [("Whole Bean Coffee, House Blend, 2 lb", 4), ("Paper Hot Cups, 12 oz, 1000 Count", 1), ("Hot Cup Lids, 12 to 20 oz, 1000 Count", 1),
          ("Spring Water, 16.9 oz, 24 Bottles", 6), ("Sugar Packets, 2000 Count", 1), ("Assorted Tea, 6 Flavors, 120 Bags", 2),
          ("Sparkling Water, Lime, 12 oz, 24 Cans", 4)]),
        ("New hire desk kit", "One per new starter.",
         [("Arc Mesh Task Chair", 1), ("Single Monitor Arm, Gas Spring", 1), ("Wireless Keyboard and Mouse Set", 1),
          ("Office Headset, USB, Dual Ear", 1), ("Mesh Desk Organizer, 5 Compartments", 1), ("Hardcover Notebook, A5, Dot Grid", 1)]),
        ("Janitorial closet", None,
         [("All-Purpose Cleaner, 32 oz, 12 Bottles", 1), ("Multifold Paper Towels, 4000 Count", 2), ("Trash Liners, 33 gal, 1.2 mil, 250 Count", 1),
          ("Nitrile Exam Gloves, 100 Count", 2), ("Disinfecting Wipes, 80 Count, 6 Pack", 1)]),
        ("Install crew consumables", "Check the van before each job.",
         [("Drywall Anchors with Screws, 100 Pack", 2), ("Cable Ties, 8 in, 1000 Pack", 1), ("Packing Tape, 2 in x 110 yd, 36 Rolls", 1),
          ("Moving Blankets, 72 x 80 in, 12 Pack", 1), ("Furniture Assembly Hardware Kit", 3), ("Heavy-Duty Mounting Tape, 1 in x 60 in", 4)]),
    ]
    for i, (name, note, items) in enumerate(lists, 1):
        tables["lists"].append({"id": i, "name": name, "user_id": [4, 5, 4, 5][i - 1], "created": "2026-0%d-1%d" % (i + 2, i), "shared": 1, "note": note})
        for fam, q in items:
            p = next(pp for pp in products if pp["family"] == fam and pp["status"] != "Discontinued")
            tables["list_items"].append({"list_id": i, "sku": p["sku"], "qty": q})

    # settings and tickets
    for uid in range(1, 7):
        for k, v in (("email_order_confirmation", "1"), ("email_shipping", "1"), ("email_invoice", "1" if uid in (1, 6) else "0"),
                     ("email_promotions", "0"), ("default_ship_method", "Ground"), ("items_per_page", "24")):
            tables["settings"].append({"user_id": uid, "key": k, "value": v})
    tk = [("2026-09-29T10:12:00", "Delivery", "Liftgate missing on LTL delivery", "Resolved"),
          ("2026-10-06T14:40:00", "Invoice", "Question about freight on an invoice", "Resolved"),
          ("2026-10-13T09:05:00", "Product", "Availability of the walnut Ascend top", "Open"),
          ("2026-08-18T11:30:00", "Account", "Add a new buyer login", "Resolved"),
          ("2026-07-02T16:20:00", "Return", "Return label for damaged boxes", "Resolved")]
    for i, (c, topic, subj, st) in enumerate(tk, 1):
        tables["tickets"].append({"ticket_no": "TKT-%d" % (31200 + i * 17), "user_id": rng.choice([1, 2, 6]), "created": c, "topic": topic,
                                  "subject": subj, "order_no": None, "message": subj + ". Please advise.",
                                  "preferred_contact": "Email", "status": st})
    return tables


def finish(tables):
    """Fields added after the first seed: delivery estimates on orders and the message threads of support tickets.
 No random numbers are drawn here, so the rest of the seed stays as it was."""
    ships = {}
    for s in tables["shipments"]:
        ships.setdefault(s["order_no"], []).append(s)
    for o in tables["orders"]:
        d = None
        for s in ships.get(o["order_no"], []):
            if s["delivered_at"]:
                d = s["delivered_at"][:10]
        if d is None:
            if o["requested_date"]:
                d = o["requested_date"]
            else:
                placed = dt.date.fromisoformat(o["placed_at"][:10])
                n = 5 if o["ship_method"] == "LTL Freight" else (0 if o["ship_method"] == "Will Call" else 3)
                while n > 0:
                    placed += dt.timedelta(days=1)
                    if placed.weekday() < 5:
                        n -= 1
                d = placed.isoformat()
        if d < TODAY.isoformat() and o["status"] in ("Processing", "Shipped", "Partially shipped"):
            # not delivered yet and the first estimate has passed: the carrier's revised estimate, as a live portal shows it
            nd = TODAY
            for _ in range(2 if o["ship_method"] == "LTL Freight" else 1):
                nd += dt.timedelta(days=1)
                while nd.weekday() >= 5:
                    nd += dt.timedelta(days=1)
            d = nd.isoformat()
        o["est_delivery"] = None if o["status"] == "Cancelled" else d
        o["email_to"] = None
        o["approved_at"] = (o["placed_at"][:10] + "T17:05:00") if o["approved_by"] else None
    replies = {
        "Delivery": "Sorry about that. The carrier has been told that every LTL delivery to your sites needs a liftgate; it is now on your account profile.",
        "Invoice": "The freight on that invoice is for the LTL delivery to the job site. Ground freight is free from $750, LTL is always charged.",
        "Product": "The walnut top is in stock in Portland from Nov 3. I can hold six for you if you send a PO.",
        "Account": "Done: the new buyer login is active and the invitation was emailed.",
        "Return": "A prepaid return label is attached to the email we just sent. Drop the boxes at any Parcelwing location.",
    }
    tables["ticket_messages"] = []
    users = {u["id"]: u["name"] for u in tables["users"]}
    n = 0
    for t in tables["tickets"]:
        n += 1
        tables["ticket_messages"].append({"id": n, "ticket_no": t["ticket_no"], "author": users.get(t["user_id"], "Fernlow"), "sent_at": t["created"], "body": t["message"]})
        if t["status"] == "Resolved" or t["topic"] == "Product":
            n += 1
            sent = (dt.datetime.fromisoformat(t["created"]) + dt.timedelta(hours=3, minutes=12)).isoformat()
            tables["ticket_messages"].append({"id": n, "ticket_no": t["ticket_no"], "author": "Delphine Moreau, Tarnwick Supply", "sent_at": sent,
                                              "body": replies.get(t["topic"], "Thanks, this is sorted.")})
    return tables


def _hist(rr, n, mean):
    """n ratings from 1 to 5 stars whose average is close to `mean` (a smooth, one-peaked shape)."""
    import math
    if n <= 0:
        return {k: 0 for k in range(1, 6)}
    lo, hi = -6.0, 6.0
    for _ in range(60):
        beta = (lo + hi) / 2
        w = [math.exp(beta * k) for k in range(1, 6)]
        m = sum(k * x for k, x in zip(range(1, 6), w)) / sum(w)
        if m < mean:
            lo = beta
        else:
            hi = beta
    p = [x / sum(w) for x in w]
    counts = [int(n * x) for x in p]
    rest = n - sum(counts)
    order = sorted(range(5), key=lambda i: -(n * p[i] - counts[i]))
    for i in order[:rest]:
        counts[i] += 1
    return {k: counts[k - 1] for k in range(1, 6)}


def extras(tables):
    """Reviews, ratings, questions and answers, and promotions (added in loop 1's second run). They draw from their own
 random generator, so every value made by build stays as it was (order numbers, prices, stock, dates)."""
    rr = random.Random(SEED + 7)
    used = set()
    products = tables["products"]
    tables["rating_summary"], tables["reviews"], tables["questions"] = [], [], []
    rid = qid = 0
    recall_sku = next(p["sku"] for p in products if p["family"] == "Under-Desk Power Strip, 6 Outlets")
    arc_sku = next(p["sku"] for p in products if p["family"] == "Arc Mesh Task Chair" and p["variant"] == "Graphite")
    for p in products:
        kind = RT.KIND.get(p["shape"], "desktools")
        added = dt.date.fromisoformat(p["added"])
        age = (TODAY - added).days
        n = p["reviews"] or 0
        if age < 120:
            n = min(n, max(0, age // 6))
        if p["status"] == "Discontinued":
            n = max(n, 40)
        mean = p["rating"] or 4.2
        if p["sku"] == recall_sku:
            mean = 3.1
        h = _hist(rr, n, mean)
        tables["rating_summary"].append({"sku": p["sku"], "s5": h[5], "s4": h[4], "s3": h[3], "s2": h[2], "s1": h[1]})
        p["reviews"] = n
        p["rating"] = round(sum(k * c for k, c in h.items()) / float(n), 1) if n else None
        written = 0 if n == 0 else min(n, 10, int((n ** 0.5) * 0.55) + rr.randint(0, 2))
        pool = [k for k in range(1, 6) for _ in range(h[k])]
        rr.shuffle(pool)
        stars_list = sorted(pool[:written], reverse=True)
        if p["sku"] == recall_sku:
            stars_list = sorted(stars_list)
        for i, st in enumerate(stars_list):
            f, l = fiction.person(rr, used)
            span = max(15, min(age, 700) - 14)
            posted = added + dt.timedelta(days=14 + rr.randint(0, span))
            if posted >= TODAY:
                posted = TODAY - dt.timedelta(days=rr.randint(1, 9))
            pro = rr.choice(RT.PROS[kind])
            pro2 = rr.choice([x for x in RT.PROS[kind] if x != pro])
            con = rr.choice(RT.CONS[kind])
            ctx = rr.choice(RT.CONTEXT).format(n=rr.choice([2, 3, 4, 6, 8, 10, 12, 20, 24]))
            if st == 5:
                parts = [rr.choice(RT.OPEN[5]), pro, ctx, pro2 if rr.random() < 0.5 else "", rr.choice(RT.CLOSE[5])]
            elif st == 4:
                parts = [rr.choice(RT.OPEN[4]), pro, ctx, con, rr.choice(RT.CLOSE[4])]
            elif st == 3:
                parts = [rr.choice(RT.OPEN[3]), pro, con, rr.choice(RT.CLOSE[3])]
            elif st == 2:
                parts = [rr.choice(RT.OPEN[2]), con, rr.choice([c for c in RT.CONS[kind] if c != con] or [con]), rr.choice(RT.CLOSE[2])]
            else:
                parts = [rr.choice(RT.OPEN[1]), con, rr.choice(RT.CLOSE[1])]
            title = rr.choice(RT.TITLES[st])
            if p["sku"] == recall_sku and st <= 2:
                title = rr.choice(["Housing cracked after a few weeks", "Check the lot code on yours"])
                parts = ["Two of our strips cracked along the outlet housing within a month.",
                         "We unplugged the rest and contacted Tarnwick, who pointed us to the recall notice.",
                         rr.choice(RT.CLOSE[1])]
                posted = dt.date(2026, 10, rr.randint(1, 15))
            rid += 1
            tables["reviews"].append({
                "id": rid, "sku": p["sku"], "author": "%s %s." % (f, l[0]), "author_title": rr.choice(RT.ROLES),
                "org_kind": rr.choice(RT.ORGS), "location": rr.choice(RT.PLACES), "rating": st, "title": title,
                "body": " ".join(x for x in parts if x), "posted": posted.isoformat(), "verified": 1 if rr.random() < 0.86 else 0,
                "helpful": int(rr.paretovariate(1.6)) - 1 + (3 if st in (1, 5) else 0), "recommend": 1 if st >= 4 else (0 if st <= 2 else None),
                "status": "Published", "user_id": None})
        if p["sku"] == arc_sku:
            rid += 1
            tables["reviews"].append({
                "id": rid, "sku": p["sku"], "author": "Jules N.", "author_title": "Purchasing Coordinator", "org_kind": "workplace design firm",
                "location": "Portland, OR", "rating": 5, "title": "Our standard chair for every fit-out",
                "body": "We specify this chair on most of our office projects. Clients like the mesh back and the four colors, "
                        "and the contract price makes it easy to say yes. Assembly is quick for our install crew.",
                "posted": "2026-06-18", "verified": 1, "helpful": 14, "recommend": 1, "status": "Published", "user_id": 2})
        # questions: from the specs (answers read the same specs the page shows), a general one, an open one
        specs = dict((k, v) for k, v in p["specs"])
        cands = [(q, a.format(v=specs[k])) for k, q, a in RT.SPEC_QA if k in specs and k not in ("Dimensions", "Shipping weight")]
        heavy = [(q, a.format(v=specs[k])) for k, q, a in RT.SPEC_QA if k in specs and k in ("Dimensions", "Shipping weight")]
        rr.shuffle(cands)
        nq = 0 if n == 0 else rr.choice([0, 1, 1, 2, 2, 3])
        chosen = cands[:nq]
        if nq and heavy and rr.random() < 0.35:
            chosen.append(rr.choice(heavy))
        if nq and kind in RT.GENERAL_QA and rr.random() < 0.4:
            chosen.append(rr.choice(RT.GENERAL_QA[kind]))
        for q, a in chosen:
            f, l = fiction.person(rr, used)
            asked = added + dt.timedelta(days=7 + rr.randint(0, max(8, min(age, 600) - 7)))
            if asked >= TODAY:
                asked = TODAY - dt.timedelta(days=rr.randint(3, 20))
            ans = min(asked + dt.timedelta(days=rr.randint(1, 3)), TODAY)  # never answered after "now"
            qid += 1
            tables["questions"].append({"id": qid, "sku": p["sku"], "asked_by": "%s %s." % (f, l[0]), "asked": asked.isoformat(),
                                        "question": q, "answer": a, "answered_by": rr.choice(RT.ANSWERERS), "answered": ans.isoformat(),
                                        "status": "Answered", "helpful": rr.randint(0, 9), "user_id": None})
        if n > 30 and rr.random() < 0.06:
            f, l = fiction.person(rr, used)
            qid += 1
            tables["questions"].append({"id": qid, "sku": p["sku"], "asked_by": "%s %s." % (f, l[0]),
                                        "asked": (TODAY - dt.timedelta(days=rr.randint(0, 2))).isoformat(), "question": rr.choice(RT.UNANSWERED),
                                        "answer": None, "answered_by": None, "answered": None, "status": "Waiting for an answer",
                                        "helpful": 0, "user_id": None})
    tables["promotions"] = []
    for (code, title, desc, kind, value, min_c, scope, sval, min_qty, starts, ends, active, once, banner, excl) in RT.PROMOTIONS:
        tables["promotions"].append({"code": code, "title": title, "description": desc, "kind": kind, "value": value,
                                     "min_cents": min_c, "scope": scope, "scope_value": sval, "min_qty": min_qty, "starts": starts,
                                     "ends": ends, "active": active, "once_per_account": once, "banner": banner,
                                     "excludes_contract": excl})
    return tables


def _n(x):
    return ("%g" % x)


def _accent(brand):
    return {"Velmora Seating": "#c0392b", "Alderpoint": "#2f6d4f", "Cobaltine": "#2a5bd7", "Lumbrel Lighting": "#d4a23a"}.get(brand, "#e8742c")


def _addr_text(a):
    parts = [a["company"], ("Attn: " + a["attention"]) if a.get("attention") else None, a["line1"], a.get("line2"),
             "%s, %s %s" % (a["city"], a["state"], a["zip"])]
    return "\n".join(p for p in parts if p)


def _dept_of(tables, cat_id):
    cats = {c["id"]: c for c in tables["categories"]}
    c = cats[cat_id]
    while c["parent_id"]:
        c = cats[c["parent_id"]]
    return c["slug"]


def _cat_id(tables, slug):
    return next(c["id"] for c in tables["categories"] if c["slug"] == slug)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default=OUT)
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args(argv)
    rng = random.Random(SEED)
    tables = extras(finish(build(rng)))
    seed = {"site": "supplier", "version": 1,
            "meta": {"clock_anchor": ANCHOR, "autologin": "purchasing@fernlow.test", "brand": "Tarnwick Supply",
                     "customer": fiction.COMPANY["name"], "generated_by": "src/sites/supplier/build_seed.py", "rng_seed": SEED},
            "tables": tables}
    text = json.dumps(seed, indent=None, separators=(",", ":"), ensure_ascii=False, sort_keys=False)
    text = text.replace('],"', '],\n"')
    if a.check:
        cur = open(a.out, encoding="utf-8").read() if os.path.exists(a.out) else ""
        print("current" if cur == text + "\n" else "stale")
        return 0 if cur == text + "\n" else 1
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        f.write(text + "\n")
    print("wrote %s: %s" % (a.out, ", ".join("%s %d" % (k, len(v)) for k, v in tables.items())))
    return 0


if __name__ == "__main__":
    sys.exit(main())
