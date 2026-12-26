"""Every setting fleetslice lets anyone change, with the values it accepts.

This is the only door to the engine: it would accept any key, including custom G-code, so
whatever is not listed here is dropped or refused. Each process setting was checked to change
the G-code of Snapmaker Orca 2.4.2.

Values are text, as the engine's profiles hold them.
"""

import math
from collections.abc import Mapping
from dataclasses import dataclass

TABS = ("Quality", "Strength", "Speed", "Support", "Others")

FLOAT, INT, PERCENT, FLEX, BOOL, CHOICE = "float", "int", "percent", "flex", "bool", "choice"


@dataclass(frozen=True)
class Setting:
    key: str
    label: str
    tab: str
    group: str
    kind: str
    default: str  # the engine's value where a profile says nothing
    tip: str
    unit: str = ""
    low: float = 0.0
    high: float = 0.0  # for FLEX, the largest plain number; percentages go to `percent_high`
    choices: tuple[tuple[str, str], ...] = ()  # shown text and value
    advanced: bool = False
    per_object: bool = False  # one object can have its own value
    percent_high: float = 500.0

    def valid(self, value: object) -> bool:
        if not isinstance(value, str):
            return False
        if self.kind == BOOL:
            return value in ("0", "1")
        if self.kind == CHOICE:
            return any(value == choice for _, choice in self.choices)
        percent = value.endswith("%")
        if self.kind == PERCENT and not percent or self.kind in (FLOAT, INT) and percent:
            return False
        text = value[:-1] if percent else value
        if len(text) > 12 or text != text.strip() or "_" in text:
            return False
        try:
            number = int(text) if self.kind == INT else float(text)
        except ValueError:
            return False
        high = self.percent_high if self.kind == FLEX and percent else self.high
        low = 1.0 if self.kind == FLEX and percent else self.low
        return math.isfinite(number) and low <= number <= high


def _named(text: str) -> tuple[tuple[str, str], ...]:
    """"value=Shown text" pairs separated by "|"."""
    return tuple((shown, value) for value, shown in (p.split("=") for p in text.split("|")))


_SURFACE = _named(
    "monotonicline=Monotonic line|monotonic=Monotonic|rectilinear=Rectilinear|"
    "concentric=Concentric|alignedrectilinear=Aligned rectilinear|hilbertcurve=Hilbert curve|"
    "archimedeanchords=Archimedean chords|octagramspiral=Octagram spiral"
)
_SPARSE = _named(
    "grid=Grid|gyroid=Gyroid|cubic=Cubic|adaptivecubic=Adaptive cubic|crosshatch=Cross hatch|"
    "honeycomb=Honeycomb|3dhoneycomb=3D honeycomb|lightning=Lightning|line=Line|"
    "rectilinear=Rectilinear|alignedrectilinear=Aligned rectilinear|triangles=Triangles|"
    "tri-hexagon=Tri-hexagon|concentric=Concentric|supportcubic=Support cubic|"
    "hilbertcurve=Hilbert curve|archimedeanchords=Archimedean chords|"
    "octagramspiral=Octagram spiral"
)
_HEADS = tuple((f"Toolhead {n}", str(n)) for n in range(1, 5))


def _build() -> tuple[Setting, ...]:
    out: list[Setting] = []
    tab = group = ""

    def section(new_tab: str, new_group: str) -> None:
        nonlocal tab, group
        tab, group = new_tab, new_group

    def add(key, label, kind, default, tip, unit="", low=0.0, high=0.0, choices=(), **flags):
        out.append(Setting(key, label, tab, group, kind, default, tip, unit, low, high,
                           choices, **flags))

    def number(key, label, default, low, high, unit, tip, **flags):
        add(key, label, FLOAT, default, tip, unit, low, high, **flags)

    def whole(key, label, default, low, high, tip, unit="", **flags):
        add(key, label, INT, default, tip, unit, low, high, **flags)

    def percent(key, label, default, low, high, tip, **flags):
        add(key, label, PERCENT, default, tip, "%", low, high, **flags)

    def flex(key, label, default, low, high, tip, unit="mm/s", **flags):
        add(key, label, FLEX, default, tip, unit, low, high, **flags)

    def flag(key, label, default, tip, **flags):
        add(key, label, BOOL, default, tip, **flags)

    def choice(key, label, default, choices, tip, **flags):
        add(key, label, CHOICE, default, tip, choices=choices, **flags)

    def width(key, label, default, tip, **flags):
        number(key, label, default, 0.1, 2.0, "mm", tip, **flags)

    def speed(key, label, default, tip, low=1.0, **flags):
        number(key, label, default, low, 500, "mm/s", tip, **flags)

    def accel(key, label, default, tip, **flags):
        number(key, label, default, 100, 20000, "mm/s²", tip, **flags)

    own = {"per_object": True}
    deep = {"advanced": True, "per_object": True}
    adv = {"advanced": True}

    section("Quality", "Layer height")
    number("layer_height", "Layer height", "0.2", 0.04, 0.64, "mm",
           "Thickness of each layer. Thinner looks smoother and takes longer.", **own)
    number("initial_layer_print_height", "First layer height", "0.25", 0.08, 0.64, "mm",
           "A thicker first layer sticks better and hides an uneven bed.")

    section("Quality", "Line width")
    width("line_width", "Default", "0.42", "Width of a printed line where no other one applies.",
          **adv)
    width("initial_layer_line_width", "First layer", "0.5", "Wider lines help the first layer "
          "stick.", **adv)
    width("outer_wall_line_width", "Outer wall", "0.42", "Width of the visible outside wall.",
          **deep)
    width("inner_wall_line_width", "Inner wall", "0.45", "Width of the walls inside.", **deep)
    width("top_surface_line_width", "Top surface", "0.42", "Width of lines on top faces.", **deep)
    width("sparse_infill_line_width", "Sparse infill", "0.45", "Width of infill lines.", **deep)
    width("internal_solid_infill_line_width", "Solid infill", "0.42",
          "Width of solid layers inside the part.", **deep)
    width("support_line_width", "Support", "0.42", "Width of support lines.", **adv)

    section("Quality", "Seam")
    choice("seam_position", "Seam position", "aligned", _named(
        "aligned=Aligned|aligned_back=Aligned, back|nearest=Nearest|back=Back|random=Random"),
        "Where each wall loop starts and ends, which can leave a visible mark.", **own)
    percent("seam_gap", "Seam gap", "15%", 0, 100, "Gap left at the end of a loop, as a share "
            "of the nozzle width, to avoid a blob.", **deep)
    flag("staggered_inner_seams", "Stagger inner seams", "0",
         "Moves the seams of inner walls apart so they do not stack.", **deep)
    choice("seam_slope_type", "Scarf seam", "none", _named(
        "none=Off|external=Outer walls|all=All walls"),
        "Ramps the start and end of a loop to hide the seam on smooth curves.", **deep)
    flag("role_based_wipe_speed", "Wipe at wall speed", "1",
         "Wipes at the speed of the line just printed instead of the wipe speed.", **adv)
    number("wipe_speed", "Wipe speed", "50", 1, 500, "mm/s",
           "Used when 'Wipe at wall speed' is off.", **adv)
    flag("wipe_on_loops", "Wipe inwards on loops", "0",
         "Moves slightly inwards at the end of a loop to hide the seam.", **adv)
    flag("wipe_before_external_loop", "Wipe before outer wall", "0",
         "Starts the outer wall away from its seam to reduce blobs.", **adv)

    section("Quality", "Ironing")
    choice("ironing_type", "Ironing", "no ironing", _named(
        "no ironing=Off|top=All top surfaces|topmost=Topmost surface only|solid=All solid layers"),
        "Runs the hot nozzle over top faces again to flatten them.", **own)
    choice("ironing_pattern", "Ironing pattern", "rectilinear", _named(
        "rectilinear=Rectilinear|concentric=Concentric"), "Path used while ironing.", **adv)
    percent("ironing_flow", "Ironing flow", "10%", 1, 100,
            "Material added while ironing, as a share of a normal line.", **deep)
    number("ironing_spacing", "Ironing spacing", "0.15", 0.02, 2, "mm",
           "Distance between ironing passes.", **deep)
    speed("ironing_speed", "Ironing speed", "30", "How fast the nozzle irons.", **deep)
    number("ironing_angle", "Ironing angle", "-1", -1, 360, "°",
           "Direction of ironing lines; -1 follows the surface.", **adv)
    number("ironing_inset", "Ironing inset", "0", 0, 5, "mm",
           "Keeps ironing this far from the edge.", **adv)

    section("Quality", "Precision")
    number("xy_contour_compensation", "Outside size correction", "0", -2, 2, "mm",
           "Grows (+) or shrinks (-) outer outlines to correct size.", **deep)
    number("xy_hole_compensation", "Hole size correction", "0", -2, 2, "mm",
           "Grows (+) or shrinks (-) holes to correct their size.", **deep)
    number("elefant_foot_compensation", "Elephant foot correction", "0.15", 0, 1, "mm",
           "Pulls in the first layer, which squashes outwards.", **deep)
    flag("precise_outer_wall", "Precise outer wall", "0",
         "Adjusts wall spacing for more accurate outside dimensions.", **deep)
    flag("precise_z_height", "Precise total height", "0",
         "Adjusts the last layers so the part has its exact height.", **deep)
    flag("hole_to_polyhole", "Polygon holes", "0",
         "Prints round holes as polygons that keep their size better.", **deep)
    number("resolution", "Path resolution", "0.012", 0.001, 1, "mm",
           "Detail kept in printed paths; larger gives smaller files.", **adv)
    flag("enable_arc_fitting", "Arc fitting", "0",
         "Writes curves as arc commands, giving smaller files.", **adv)
    number("slice_closing_radius", "Gap closing radius", "0.049", 0, 2, "mm",
           "Closes cracks narrower than this in the model.", **adv)

    section("Quality", "Wall generator")
    choice("wall_generator", "Wall generator", "classic", _named(
        "classic=Classic|arachne=Arachne"),
        "Arachne varies line width to fill thin parts better.", **own)
    percent("min_bead_width", "Smallest line (Arachne)", "85%", 10, 100,
            "Thinnest line Arachne may print, as a share of the nozzle.", **adv)
    flag("detect_thin_wall", "Detect thin walls", "0",
         "Prints walls too thin for two lines as a single line.", **deep)
    choice("wall_sequence", "Wall order", "inner wall/outer wall", _named(
        "inner wall/outer wall=Inner, then outer|outer wall/inner wall=Outer, then inner|"
        "inner-outer-inner wall=Inner, outer, inner"),
        "Outer first is more accurate; inner first handles overhangs better.", **adv)
    flag("is_infill_first", "Print infill before walls", "0",
         "Can leave the infill pattern visible on the surface.", **adv)
    choice("wall_direction", "Wall direction", "auto", _named(
        "auto=Auto|ccw=Counter-clockwise|cw=Clockwise"), "Direction wall loops are printed.",
        **deep)

    section("Quality", "Overhangs and bridges")
    flag("detect_overhang_wall", "Detect overhangs", "1",
         "Treats overhanging walls differently from other walls.", **deep)
    flag("make_overhang_printable", "Make overhangs printable", "0",
         "Changes the shape so steep overhangs need no support. The part is altered.", **deep)
    flag("extra_perimeters_on_overhangs", "Extra walls on overhangs", "0",
         "Adds walls under steep overhangs for something to build on.", **deep)
    flag("overhang_reverse", "Reverse on even layers", "0",
         "Prints overhang walls the other way every second layer to reduce curling.", **deep)
    flag("thick_bridges", "Thick bridges", "0",
         "Rounder, stronger bridge lines that look rougher.", **deep)
    flag("thick_internal_bridges", "Thick internal bridges", "1",
         "Thicker bridges over sparse infill.", **adv)
    number("bridge_flow", "Bridge flow", "1", 0.5, 1.5, "×",
           "Less material makes bridges sag less.", **deep)
    percent("bridge_density", "Bridge density", "100%", 10, 100,
            "How closely outside bridge lines are packed.", **adv)
    choice("counterbore_hole_bridging", "Counterbore bridging", "none", _named(
        "none=Off|partiallybridge=Partial|sacrificiallayer=Sacrificial layer"),
        "Helps print screw recesses that hang in mid air.", **adv)

    section("Quality", "Flow")
    number("print_flow_ratio", "Overall flow", "1", 0.8, 1.2, "×",
           "Scales all material in this print. Tune flow per filament first.", **deep)
    number("top_solid_infill_flow_ratio", "Top surface flow", "1", 0.8, 1.2, "×",
           "Scales material on top faces.", **adv)
    number("bottom_solid_infill_flow_ratio", "Bottom surface flow", "1", 0.8, 1.2, "×",
           "Scales material on bottom faces.", **adv)

    section("Quality", "Fuzzy skin")
    choice("fuzzy_skin", "Fuzzy skin", "none", _named(
        "none=Off|external=Outline|all=Outline and holes|allwalls=All walls"),
        "Jitters the outer wall for a textured surface.", **own)
    number("fuzzy_skin_thickness", "Fuzz depth", "0.2", 0.01, 2, "mm",
           "How far the wall is jittered.", **adv)
    number("fuzzy_skin_point_distance", "Fuzz point spacing", "0.3", 0.05, 5, "mm",
           "Smaller gives a finer texture.", **adv)
    flag("fuzzy_skin_first_layer", "Fuzz the first layer", "0",
         "Can hurt bed adhesion.", **adv)
    choice("fuzzy_skin_mode", "Fuzz by", "displacement", _named(
        "displacement=Moving the path|extrusion=Varying flow|combined=Both"),
        "How the texture is made.", **adv)
    choice("fuzzy_skin_noise_type", "Fuzz noise", "classic", _named(
        "classic=Classic|perlin=Perlin|billow=Billow|ridgedmulti=Ridged|voronoi=Voronoi"),
        "Shape of the texture.", **adv)

    section("Strength", "Walls")
    whole("wall_loops", "Wall loops", "2", 0, 50,
          "Number of walls around the part. The main source of strength.", **own)
    flag("alternate_extra_wall", "Extra wall every other layer", "0",
         "Interlocks walls with infill for strength.", **deep)

    section("Strength", "Top and bottom")
    whole("top_shell_layers", "Top layers", "5", 0, 100, "Solid layers under top faces.", **own)
    number("top_shell_thickness", "Top thickness", "1", 0, 50, "mm",
           "Least thickness of the top; adds layers when they are thin.", **deep)
    choice("top_surface_pattern", "Top pattern", "monotonicline", _SURFACE,
           "Line pattern on top faces.", **own)
    whole("bottom_shell_layers", "Bottom layers", "3", 0, 100, "Solid layers above bottom faces.",
          **own)
    number("bottom_shell_thickness", "Bottom thickness", "0", 0, 50, "mm",
           "Least thickness of the bottom.", **deep)
    choice("bottom_surface_pattern", "Bottom pattern", "monotonic", _SURFACE,
           "Line pattern on the bottom face.", **deep)
    choice("internal_solid_infill_pattern", "Solid infill pattern", "monotonicline", _SURFACE,
           "Line pattern of solid layers inside.", **deep)

    section("Strength", "Infill")
    percent("sparse_infill_density", "Infill", "15%", 0, 100,
            "How full the inside is. More is stronger, heavier and slower.", **own)
    choice("sparse_infill_pattern", "Pattern", "grid", _SPARSE,
           "Shape of the infill. Gyroid and cubic are strong in all directions.", **own)
    number("infill_direction", "Infill direction", "45", 0, 360, "°",
           "Angle of the infill lines.", **deep)
    number("solid_infill_direction", "Solid infill direction", "45", 0, 360, "°",
           "Angle of solid lines.", **adv)
    percent("infill_wall_overlap", "Infill/wall overlap", "15%", 0, 100,
            "How far infill reaches into walls to bond with them.", **deep)
    percent("top_bottom_infill_wall_overlap", "Top/bottom overlap", "25%", 0, 100,
            "Overlap of solid surfaces with walls.", **adv)
    flag("infill_combination", "Combine infill layers", "0",
         "Prints infill every few layers in thicker lines to save time.", **deep)
    number("minimum_sparse_infill_area", "Solid below area", "15", 0, 10000, "mm²",
           "Areas smaller than this are filled solid.", **deep)
    flex("infill_anchor", "Anchor length", "400%", 0, 100,
         "Length of infill line run along the wall to anchor it.", unit="mm",
         percent_high=1000, **adv)
    flex("infill_anchor_max", "Longest anchor", "20", 0, 100,
         "Longest anchor made by joining infill lines.", unit="mm", percent_high=1000, **adv)
    choice("gap_fill_target", "Fill gaps", "topbottom", _named(
        "everywhere=Everywhere|topbottom=Top and bottom|nowhere=Nowhere"),
        "Where narrow gaps between walls are filled.", **deep)
    number("filter_out_gap_fill", "Ignore gaps shorter than", "0", 0, 100, "mm",
           "Skips tiny gap fill lines.", **adv)
    choice("ensure_vertical_shell_thickness", "Vertical shell", "ensure_all", _named(
        "none=Off|ensure_critical_only=Critical only|ensure_moderate=Moderate|ensure_all=All"),
        "Adds solid infill so sloped walls have no holes.", **deep)
    flag("detect_narrow_internal_solid_infill", "Narrow solid as concentric", "1",
         "Fills narrow solid areas along their outline, with less shaking.", **deep)
    number("bridge_angle", "Bridge angle", "0", 0, 360, "°",
           "Direction of outside bridges; 0 picks it automatically.", **adv)
    number("internal_bridge_angle", "Internal bridge angle", "0", 0, 360, "°",
           "Direction of bridges over infill; 0 is automatic.", **adv)

    section("Speed", "First layer")
    speed("initial_layer_speed", "First layer", "50",
          "Slow first layers stick much better.")
    speed("initial_layer_infill_speed", "First layer infill", "105",
          "Speed of solid areas on the first layer.", **adv)
    flex("initial_layer_travel_speed", "First layer travel", "100%", 1, 500,
         "Travel speed on the first layer; % of travel speed.", **adv)
    whole("slow_down_layers", "Slow first layers", "0", 0, 100,
          "Ramps up to full speed over this many layers.", **adv)

    section("Speed", "Printing speed")
    speed("outer_wall_speed", "Outer wall", "200",
          "Slower gives a smoother, more accurate surface.", **own)
    speed("inner_wall_speed", "Inner wall", "300", "Speed of hidden walls.", **own)
    flex("small_perimeter_speed", "Small loops", "50%", 1, 500,
         "Speed of small holes and posts; % of the outer wall speed. Needs a threshold.", **deep)
    number("small_perimeter_threshold", "Small loop radius", "0", 0, 100, "mm",
           "Loops up to this radius use the small loop speed.", **deep)
    speed("sparse_infill_speed", "Sparse infill", "270", "Speed of infill.", **own)
    speed("internal_solid_infill_speed", "Solid infill", "250", "Speed of solid layers inside.",
          **deep)
    speed("top_surface_speed", "Top surface", "200", "Slower gives a nicer top.", **own)
    speed("gap_infill_speed", "Gap fill", "250", "Speed of gap fill.", **deep)
    speed("support_speed", "Support", "150", "Speed of support.", **own)
    speed("support_interface_speed", "Support interface", "80",
          "Speed of the layers touching the model.", **adv)
    speed("travel_speed", "Travel", "500", "Speed of moves without printing.")
    speed("travel_speed_z", "Travel, Z", "0", "Speed of vertical moves; 0 is automatic.", low=0,
          **adv)

    section("Speed", "Overhangs and bridges")
    flag("enable_overhang_speed", "Slow for overhangs", "1",
         "Uses the speeds below on overhanging walls.", **own)
    for key, part, default in (("1_4", "10-25%", "0"), ("2_4", "25-50%", "50"),
                               ("3_4", "50-75%", "30"), ("4_4", "75-100%", "10")):
        speed(f"overhang_{key}_speed", f"Overhang {part}", default,
              f"Speed when {part} of the line hangs in the air; 0 does not slow down.", low=0,
              **deep)
    flag("slowdown_for_curled_perimeters", "Slow where edges may curl", "0",
         "Slows down where an overhang is likely to curl up.", **deep)
    speed("bridge_speed", "Bridge", "50", "Speed of outside bridges.", **own)
    flex("internal_bridge_speed", "Internal bridge", "150%", 1, 500,
         "Bridges over infill; % of the bridge speed.", **deep)

    section("Speed", "Acceleration")
    accel("default_acceleration", "Default", "10000",
          "How quickly speed changes. Lower reduces ringing and takes longer.", **own)
    accel("outer_wall_acceleration", "Outer wall", "5000", "Lower for a cleaner surface.", **deep)
    accel("inner_wall_acceleration", "Inner wall", "10000", "Acceleration on inner walls.",
          **deep)
    accel("top_surface_acceleration", "Top surface", "2000", "Acceleration on top faces.", **deep)
    accel("initial_layer_acceleration", "First layer", "500",
          "Gentle first layers stay stuck.", **adv)
    accel("travel_acceleration", "Travel", "10000", "Acceleration of non-printing moves.", **adv)
    for key, label, default in (
        ("bridge_acceleration", "Bridge", "50%"),
        ("sparse_infill_acceleration", "Sparse infill", "100%"),
        ("internal_solid_infill_acceleration", "Solid infill", "100%"),
    ):
        flex(key, label, default, 100, 20000, f"{label} acceleration; % of the default.",
             unit="mm/s²", percent_high=200, **deep)

    section("Speed", "Jerk and flow smoothing")
    number("default_jerk", "Default jerk", "0", 0, 20, "mm/s",
           "Cornering speed. At 0 the printer keeps its own, and the jerks below do nothing.",
           **adv)
    for key, label, default in (
        ("outer_wall_jerk", "Outer wall jerk", "9"), ("inner_wall_jerk", "Inner wall jerk", "9"),
        ("infill_jerk", "Infill jerk", "9"), ("top_surface_jerk", "Top surface jerk", "9"),
        ("initial_layer_jerk", "First layer jerk", "9"), ("travel_jerk", "Travel jerk", "12"),
    ):
        number(key, label, default, 1, 20, "mm/s",
               "Cornering speed there. Needs a default jerk above 0.", **adv)
    number("max_volumetric_extrusion_rate_slope", "Flow change limit", "0", 0, 1000, "mm³/s²",
           "Smooths sudden changes of flow; 0 is off.", **adv)

    section("Support", "Support")
    flag("enable_support", "Support", "0", "Prints removable structure under overhangs.", **own)
    choice("support_type", "Type", "tree(auto)", _named(
        "tree(auto)=Tree (auto)|normal(auto)=Normal (auto)|"
        "tree(manual)=Tree (painted only)|normal(manual)=Normal (painted only)"),
        "Tree uses less material; normal suits large flat overhangs.", **own)
    choice("support_style", "Style", "default", _named(
        "default=Default|grid=Grid (normal)|snug=Snug (normal)|tree_slim=Slim (tree)|"
        "tree_strong=Strong (tree)|tree_hybrid=Hybrid (tree)|organic=Organic (tree)"),
        "Shape of the support. A style that does not suit the type is ignored.", **deep)
    whole("support_threshold_angle", "Threshold angle", "30", 1, 90,
          "Surfaces flatter than this get support.", "°", **own)
    flag("support_on_build_plate_only", "Only from the bed", "0",
         "No support resting on the model itself.", **own)
    flag("support_critical_regions_only", "Critical areas only", "0",
         "Supports only places likely to fail, such as sharp tails (tree support).", **adv)
    choice("support_filament", "Body toolhead", "0",
           (("Whichever is loaded", "0"), *_HEADS), "Toolhead printing the support.")
    choice("support_interface_filament", "Interface toolhead", "0",
           (("Same as body", "0"), *_HEADS),
           "Toolhead for the layers touching the model. Another material comes off cleanly.")

    section("Support", "Gaps and interface")
    number("support_top_z_distance", "Top gap", "0.2", 0, 2, "mm",
           "Air gap between support and the model above it.", **own)
    number("support_bottom_z_distance", "Bottom gap", "0.2", 0, 2, "mm",
           "Gap where support rests on the model.", **adv)
    number("support_object_xy_distance", "Side gap", "0.35", 0, 10, "mm",
           "Sideways distance between support and model.", **deep)
    number("support_object_first_layer_gap", "First layer side gap", "0.2", 0, 10, "mm",
           "Sideways distance on the first layer.", **adv)
    whole("support_interface_top_layers", "Interface layers", "2", 0, 20,
          "Dense layers between support and model.", **deep)
    whole("support_interface_bottom_layers", "Bottom interface layers", "2", -1, 20,
          "Dense layers where support rests on the model; -1 matches the top.", **adv)
    number("support_interface_spacing", "Interface line spacing", "0.5", 0, 10, "mm",
           "0 makes a solid interface.", **deep)
    choice("support_interface_pattern", "Interface pattern", "auto", _named(
        "auto=Auto|rectilinear=Rectilinear|concentric=Concentric|"
        "rectilinear_interlaced=Interlaced|grid=Grid"), "Pattern of the interface.", **adv)
    flag("support_interface_loop_pattern", "Loop interface", "0",
         "Outlines the interface with loops.", **adv)

    section("Support", "Shape")
    choice("support_base_pattern", "Base pattern", "default", _named(
        "default=Default|rectilinear=Rectilinear|rectilinear-grid=Rectilinear grid|"
        "honeycomb=Honeycomb|lightning=Lightning|hollow=Hollow"), "Pattern inside support.",
        **deep)
    number("support_base_pattern_spacing", "Base line spacing", "2.5", 0, 10, "mm",
           "Wider spacing uses less material.", **adv)
    number("support_angle", "Pattern angle", "0", 0, 359, "°", "Angle of support lines.", **adv)
    number("support_expansion", "Expansion", "0", -10, 10, "mm",
           "Widens (+) or narrows (-) normal support.", **adv)
    flag("bridge_no_support", "No support under bridges", "0",
         "Leaves bridges unsupported.", **adv)
    number("tree_support_branch_angle_organic", "Branch angle", "45", 0, 60, "°",
           "How far tree branches may lean.", **adv)
    number("tree_support_branch_diameter_organic", "Branch diameter", "2", 1, 10, "mm",
           "Thickness of tree branches.", **adv)
    number("tree_support_tip_diameter", "Branch tip", "0.8", 0.1, 5, "mm",
           "Thickness where a branch meets the model.", **adv)
    whole("tree_support_wall_count", "Branch walls", "0", 0, 3,
          "Walls of tree support; 0 is automatic.", **deep)

    section("Support", "Raft")
    whole("raft_layers", "Raft layers", "0", 0, 20,
          "Printed pad under the part, for warping materials.", **deep)
    number("raft_expansion", "Raft expansion", "1.5", 0, 20, "mm",
           "How far the raft reaches beyond the part.", **adv)
    number("raft_first_layer_expansion", "Raft first layer expansion", "-1", -1, 20, "mm",
           "Widens the raft's first layer; -1 is automatic.", **adv)
    percent("raft_first_layer_density", "Raft first layer density", "90%", 10, 100,
            "How solid the raft's first layer is.", **adv)

    section("Others", "Bed adhesion")
    choice("brim_type", "Brim", "auto_brim", _named(
        "auto_brim=Auto|outer_only=Outer only|inner_only=Inner only|"
        "outer_and_inner=Outer and inner|brim_ears=Mouse ears|no_brim=None"),
        "A flat rim that helps the part stay on the bed.")
    number("brim_width", "Brim width", "5", 0, 100, "mm", "Width of the brim.")
    number("brim_object_gap", "Brim gap", "0.1", 0, 2, "mm",
           "A small gap makes the brim easier to remove.", **adv)
    number("brim_ears_max_angle", "Mouse ear corner angle", "125", 0, 180, "°",
           "Corners sharper than this get an ear.", **adv)
    whole("skirt_loops", "Skirt loops", "0", 0, 10, "Lines around the print to prime the nozzle.")
    number("skirt_distance", "Skirt distance", "2", 0, 50, "mm", "Gap from skirt to part.", **adv)
    whole("skirt_height", "Skirt layers", "1", 1, 100, "Height of the skirt.", **adv)
    number("skirt_speed", "Skirt speed", "50", 1, 500, "mm/s", "Speed of the skirt.", **adv)
    number("min_skirt_length", "Least skirt length", "0", 0, 10000, "mm",
           "Adds loops until this much is printed.", **adv)
    choice("skirt_type", "Skirt style", "combined", _named(
        "combined=Around everything|perobject=Around each object"), "Where the skirt goes.",
        **adv)
    choice("draft_shield", "Draft shield", "disabled", _named("disabled=Off|enabled=On"),
           "A tall skirt that keeps drafts off the part. Needs skirt loops.", **adv)

    section("Others", "Prime tower and toolchanges")
    flag("enable_prime_tower", "Prime tower", "1",
         "A small tower that primes a toolhead before it returns to the part.")
    number("prime_tower_width", "Tower width", "30", 10, 100, "mm", "Width of the tower.", **adv)
    number("prime_volume", "Prime volume", "45", 1, 300, "mm³",
           "Material spent on the tower at each change.", **adv)
    number("prime_tower_brim_width", "Tower brim", "5", 0, 30, "mm", "Brim of the tower.", **adv)
    choice("wipe_tower_wall_type", "Tower wall", "rib", _named(
        "rib=Ribbed|rectangle=Rectangle|cone=Cone"), "Shape of the tower's wall.", **adv)
    percent("wipe_tower_extra_spacing", "Tower line spacing", "120%", 100, 300,
            "Spreads the tower's purge lines.", **adv)
    number("wipe_tower_rotation_angle", "Tower rotation", "0", 0, 360, "°",
           "Turns the tower.", **adv)
    number("wipe_tower_extra_rib_length", "Rib extra length", "8", 0, 50, "mm",
           "Longer ribs steady a tall tower.", **adv)
    number("wipe_tower_rib_width", "Rib width", "8", 1, 30, "mm", "Width of the ribs.", **adv)
    flag("wipe_tower_fillet_wall", "Rounded tower wall", "1", "Rounds the wall's corners.", **adv)
    whole("wipe_tower_filament", "Tower wall toolhead", "0", 0, 4,
          "Toolhead printing the tower's wall; 0 is whichever is loaded.", **adv)
    flag("flush_into_infill", "Purge into infill", "0",
         "Uses infill to clean the nozzle after a change.", **adv)
    flag("flush_into_objects", "Purge into objects", "0",
         "Uses the model to clean the nozzle; its colours may mix.", **adv)
    whole("standby_temperature_delta", "Standby temperature change", "-150", -200, 0,
          "How much an idle toolhead cools.", "°C", **adv)
    flag("ooze_prevention", "Ooze prevention", "1", "Cools idle toolheads so they drip less.",
         **adv)
    number("preheat_time", "Preheat ahead", "30", 0, 120, "s",
           "Starts heating the next toolhead this early.", **adv)
    whole("preheat_steps", "Preheat steps", "1", 1, 10, "Number of preheat commands.", **adv)
    return tuple(out)


PROCESS: tuple[Setting, ...] = _build()
# Set by engine.Support from the materials; accepted, but not offered to edit.
HIDDEN: tuple[Setting, ...] = (
    Setting("independent_support_layer_height", "Independent support layers", "Support", "Shape",
            BOOL, "0", "Support layers need not match the model's."),
)
BY_KEY: dict[str, Setting] = {s.key: s for s in (*PROCESS, *HIDDEN)}

# Settings of one toolhead's filament. "bed_temperature" stands for the fitted plate's own.
# Nozzle temperatures are further held to the filament profile's range when slicing.
NOZZLE_KEYS = ("nozzle_temperature", "nozzle_temperature_initial_layer")
BED_KEYS = ("bed_temperature", "bed_temperature_initial_layer")


def _filament(key, label, group, kind, default, low, high, unit, tip, **flags) -> Setting:
    return Setting(key, label, "Filament", group, kind, default, tip, unit, low, high, **flags)


FILAMENT: tuple[Setting, ...] = (
    _filament("nozzle_temperature", "Nozzle", "Temperature", INT, "220", 170, 300, "°C",
              "Nozzle temperature after the first layer."),
    _filament("nozzle_temperature_initial_layer", "Nozzle, first layer", "Temperature", INT,
              "220", 170, 300, "°C", "Nozzle temperature of the first layer."),
    _filament("bed_temperature", "Bed", "Temperature", INT, "60", 20, 110, "°C",
              "Temperature of the fitted plate."),
    _filament("bed_temperature_initial_layer", "Bed, first layer", "Temperature", INT, "60",
              20, 110, "°C", "Plate temperature of the first layer."),
    _filament("filament_flow_ratio", "Flow ratio", "Flow", FLOAT, "1", 0.85, 1.15, "×",
              "Scales the material pushed out. Calibrate for accurate walls."),
    _filament("pressure_advance", "Pressure advance", "Flow", FLOAT, "0.02", 0, 0.5, "",
              "Compensates pressure in the nozzle for sharper corners."),
    _filament("filament_max_volumetric_speed", "Max volumetric speed", "Flow", FLOAT, "12",
              0.5, 40, "mm³/s", "Most material per second; caps every printing speed."),
    _filament("fan_min_speed", "Fan, least", "Cooling", INT, "100", 0, 100, "%",
              "Part cooling fan on slow-to-cool layers."),
    _filament("fan_max_speed", "Fan, most", "Cooling", INT, "100", 0, 100, "%",
              "Part cooling fan on quick layers."),
    _filament("additional_cooling_fan_speed", "Auxiliary fan", "Cooling", INT, "0", 0, 100, "%",
              "The printer's side fan."),
    _filament("close_fan_the_first_x_layers", "No fan for first layers", "Cooling", INT, "1",
              0, 20, "", "Keeps the fan off so the first layers stick."),
    _filament("full_fan_speed_layer", "Full fan from layer", "Cooling", INT, "0", 0, 100, "",
              "Ramps the fan up to this layer."),
    _filament("fan_cooling_layer_time", "Fan ramp layer time", "Cooling", INT, "60", 0, 600, "s",
              "Quicker layers than this speed up the fan."),
    _filament("slow_down_layer_time", "Least layer time", "Cooling", INT, "8", 0, 120, "s",
              "Slows printing so each layer takes at least this long."),
    _filament("slow_down_min_speed", "Slowest speed", "Cooling", INT, "20", 1, 100, "mm/s",
              "Cooling never slows printing below this."),
    Setting("slow_down_for_layer_cooling", "Slow down for cooling", "Filament", "Cooling", BOOL,
            "1", "Allows printing to slow down on small layers."),
)
FILAMENT_BY_KEY: dict[str, Setting] = {s.key: s for s in FILAMENT}


# Settings that only mean something where one print can use several toolheads.
MULTI_TOOLHEAD = frozenset(
    {"support_filament", "support_interface_filament"}
    | {s.key for s in PROCESS if s.group == "Prime tower and toolchanges"}
)


def valid(key: str, value: object) -> bool:
    """Whether key is a process setting and value is safe to hand to the engine."""
    setting = BY_KEY.get(key)
    return setting is not None and setting.valid(value)


def process_values(values: Mapping) -> dict[str, str]:
    """The entries that are process settings with acceptable values."""
    return {key: value for key, value in values.items() if valid(key, value)}


def object_values(values: Mapping) -> dict[str, str]:
    """The entries that one object may have to itself."""
    return {k: v for k, v in process_values(values).items() if BY_KEY[k].per_object}


def filament_values(values: Mapping) -> dict[str, str]:
    return {
        key: value
        for key, value in values.items()
        if key in FILAMENT_BY_KEY and FILAMENT_BY_KEY[key].valid(value)
    }


def _first(value, default: float | None = None) -> float | None:
    if isinstance(value, list):
        value = value[0] if value else None
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def machine_limits(setting: Setting, machine: Mapping) -> tuple[float, float]:
    """The range of a setting on this printer: the schema's, narrowed by the machine profile."""
    low, high = setting.low, setting.high
    nozzle = _first(machine.get("nozzle_diameter"))
    if setting.key in ("layer_height", "initial_layer_print_height"):
        # The first layer may be thinner than the machine's usual least layer.
        if setting.key == "layer_height":
            low = max(low, _first(machine.get("min_layer_height"), low))
        high = min(high, _first(machine.get("max_layer_height"), high))
    elif setting.key.endswith("line_width") and nozzle:
        low, high = max(low, round(nozzle * 0.5, 3)), min(high, round(nozzle * 2, 3))
    elif setting.unit == "mm/s" and high == 500:
        high = min(high, _first(machine.get("machine_max_speed_x"), high))
    elif setting.unit == "mm/s²":
        kind = "travel" if setting.key.startswith("travel") else "extruding"
        high = min(high, _first(machine.get(f"machine_max_acceleration_{kind}"), high))
    return low, high


def printer_problems(values: Mapping[str, str], machine: Mapping) -> list[str]:
    """Process values that are not allowed at all, or not on this printer."""
    found = []
    for key, value in values.items():
        if not valid(key, value):
            found.append(f"{key} = {value!r} is not an accepted setting")
            continue
        setting = BY_KEY[key]
        if setting.kind in (FLOAT, INT, FLEX) and not value.endswith("%"):
            low, high = machine_limits(setting, machine)
            if not low <= float(value) <= high:
                found.append(
                    f"{setting.label} must be {low:g} to {high:g} {setting.unit} on this printer"
                )
    return found


def nozzle_range(profile: Mapping) -> tuple[float, float]:
    """The nozzle temperatures this filament may be set to."""
    setting = FILAMENT_BY_KEY["nozzle_temperature"]
    low = _first(profile.get("nozzle_temperature_range_low"), setting.low)
    high = _first(profile.get("nozzle_temperature_range_high"), setting.high)
    return max(setting.low, low or setting.low), min(setting.high, high or setting.high)


def with_filament_overrides(
    profile: Mapping, values: Mapping[str, str], plate_key: str | None
) -> dict:
    """A filament profile with a toolhead's overrides applied.

    plate_key is the fitted plate's temperature setting. A bed temperature is never put on a
    plate the profile gives 0 °C, so that the refusal to print there still holds.
    Raises ValueError for anything out of range.
    """
    merged = dict(profile)
    for key, value in values.items():
        setting = FILAMENT_BY_KEY.get(key)
        if setting is None or not setting.valid(value):
            raise ValueError(f"{key} = {value!r} is not an accepted filament setting")
        if key in NOZZLE_KEYS:
            low, high = nozzle_range(profile)
            if not low <= float(value) <= high:
                raise ValueError(f"{setting.label} temperature must be {low:g} to {high:g} °C")
        if key in BED_KEYS:
            if not plate_key:
                continue
            names = (plate_key, f"{plate_key}_initial_layer")
            if any(_first(profile.get(name), 1.0) <= 0 for name in names if name in profile):
                continue
            merged[names[key.endswith("initial_layer")]] = [value]
            continue
        merged[key] = [value]
        if key == "pressure_advance":
            merged["enable_pressure_advance"] = ["1"]
    low, high = (_first(merged.get(k)) for k in ("fan_min_speed", "fan_max_speed"))
    changed = {"fan_min_speed", "fan_max_speed"} & values.keys()
    if changed and low is not None and high is not None and low > high:
        raise ValueError("the least fan speed is above the most")
    return merged
