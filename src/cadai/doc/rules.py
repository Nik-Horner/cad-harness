"""Printing defaults Proto applies instead of asking the maker.

Every number here is a hobby-FDM convention (0.4 mm nozzle, PLA/PETG). The
agent and the planner read these; the user only sees them when a report
warns. Keep it boring and cite the reason.
"""

from __future__ import annotations

PRINTER_DEFAULT = {
    "bed_mm": [220.0, 220.0, 250.0],
    "nozzle_mm": 0.4,
    "layer_mm": 0.2,
    "material": "PLA",
}

RULES = {
    "min_wall_mm": 1.2,          # 3 perimeters at 0.4 mm
    "wall_default_mm": 1.6,      # 4 perimeters — stiff enough for boxes
    "min_hole_mm": 2.0,          # smaller holes close up
    "hole_shrink_mm": 0.2,       # FDM holes print small; add this to nominal
    "press_fit_mm": -0.15,       # peg into hole: peg = hole - 0.15
    "clearance_fit_mm": 0.3,     # lid into box, sliding parts
    "max_bridge_mm": 30.0,       # beyond this a bridge sags
    "overhang_deg": 45.0,        # steeper needs supports
    "min_feature_mm": 0.8,       # 2 perimeters
    "fillet_default_mm": 1.0,
}

# Screw clearance holes (ISO 273 medium) and tap-into-plastic sizes.
SCREW_MM = {
    "m2": {"clearance": 2.4, "self_tap": 1.7, "head": 3.8},
    "m2.5": {"clearance": 2.9, "self_tap": 2.1, "head": 4.5},
    "m3": {"clearance": 3.4, "self_tap": 2.5, "head": 5.5},
    "m4": {"clearance": 4.5, "self_tap": 3.3, "head": 7.0},
    "m5": {"clearance": 5.5, "self_tap": 4.2, "head": 8.5},
    "m6": {"clearance": 6.6, "self_tap": 5.0, "head": 10.0},
}

# Board hole patterns makers ask for constantly (x, y from board centre).
BOARD_PATTERNS_MM = {
    "raspberry pi 4": {"size": [85, 56], "holes": [[-29, -24.5], [29, -24.5], [-29, 24.5], [29, 24.5]], "hole_mm": 2.7},
    "raspberry pi zero": {"size": [65, 30], "holes": [[-29, -11.5], [29, -11.5], [-29, 11.5], [29, 11.5]], "hole_mm": 2.75},
    "arduino uno": {"size": [68.6, 53.3], "holes": [[-20.3, 24.1], [-20.3, -23.7], [30.5, 18.4], [30.5, -9.4]], "hole_mm": 3.2},
    "esp32 devkit": {"size": [55, 28], "holes": [], "hole_mm": 0},
}


def screw_hole(size: str, kind: str = "clearance") -> float:
    s = SCREW_MM.get(size.lower().replace(" ", ""))
    if not s:
        return RULES["min_hole_mm"]
    return s.get(kind, s["clearance"])


def rules_for_prompt() -> str:
    return (
        f"Printing rules (apply silently): walls >= {RULES['min_wall_mm']} mm (default {RULES['wall_default_mm']}), "
        f"holes >= {RULES['min_hole_mm']} mm and +{RULES['hole_shrink_mm']} mm for FDM shrink, "
        f"press fit = hole {RULES['press_fit_mm']:+} mm, sliding fit = {RULES['clearance_fit_mm']} mm gap, "
        f"bridges <= {RULES['max_bridge_mm']} mm, overhangs <= {RULES['overhang_deg']}°, bed {PRINTER_DEFAULT['bed_mm']}. "
        "Screw clearance: " + ", ".join(f"{k.upper()} {v['clearance']}" for k, v in SCREW_MM.items()) + " mm."
    )
