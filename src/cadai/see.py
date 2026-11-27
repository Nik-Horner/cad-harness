"""Let the harness LOOK at the drawing, not just at what it already built.

The toolloop shipped nine tools — execute, validate, measure, render_view,
cross_section, silhouette, save_snapshot, restore_snapshot, export — and every
one of them measures the part the model has ALREADY MADE. Not one touches the
drawing. The word "drawing" appears eighteen times in toolloop.py and every
occurrence is prose telling the model to "compare against the drawing's view",
with no function that can. So it built blind and then checked itself against
itself, and every instrument read green while the shape was wrong.

Fixture 136 is the whole argument. Its sheet is a 3051x2104 A2 with eleven
views. The plan view draws a three-lobe scalloped cover. The model built a
seven-face slab at 788.72 x 658.63 x 105.00 — the envelope exact to 0.01 mm,
validate() valid, the benchmark gate passed, and the part not remotely the
right thing.

Two measurements explain how it saw the sheet:

    the part outline is drawn at grey ~215 on white. A 16% contrast line.
    the dimension text and leaders are near-black.

So the faintest ink on the sheet is the geometry, the boldest is the annotation,
and the model receives all eleven views as ONE image capped at 1568 px on the
long edge with no way to zoom, no way to isolate a view, and no way to drop the
annotation layer. It read the numbers correctly and never saw the shape.

Everything below exists to close that. `crop` gives the model a zoom and a
contrast stretch. `compare` puts its own silhouette on top of the drawing, which
is the check the operator performs by eye in about one second and the harness
has never once performed.
"""

import base64
from pathlib import Path
import io

import numpy as np
from PIL import Image

# Ink bands, measured on the 136 plan view and consistent across the set.
# Below DARK is annotation: dimension text, leaders, arrowheads, view labels.
# Between DARK and PAPER is geometry: outlines, centrelines, hidden lines.
DARK = 100
PAPER = 244
# THE SHEET HAS MORE INK WEIGHTS THAN IT HAS MEANINGS, AND WHICH IS WHICH VARIES.
#
# Missing that invalidated every outline measurement taken before it was found.
# On 136 the operator looked at the sheet and said the three big circles are not
# the part — they sit under it "like faint pencil". They are the OUTERMOST ink,
# so the ruler had been reporting them as the part's silhouette.
#
# On that sheet the part is the FAINTER population and the construction is the
# bolder one, which is backwards from drawing convention, so no fixed threshold
# and no fixed "part is darker" rule survives contact with the next drawing.
# `ink_layers` therefore finds the split per sheet with Otsu and names the
# layers by a property that is intrinsic rather than conventional: construction
# geometry is DASHED, real edges are continuous, and dashes fragment into many
# small connected components while an outline forms few long ones.
#
# It reports both layers with their numbers either way. The model looks at each
# and decides; the split only makes the question answerable.


def _otsu(vals):
    """Threshold maximising between-class variance. No tuned constant."""
    hist = np.bincount(vals, minlength=256).astype(float)
    if hist.sum() == 0:
        return None
    idx = np.arange(256)
    w0 = np.cumsum(hist)
    w1 = hist.sum() - w0
    with np.errstate(invalid="ignore", divide="ignore"):
        m0 = np.cumsum(hist * idx) / w0
        m1 = (np.cumsum((hist * idx)[::-1])[::-1] - hist * idx) / w1
        between = w0 * w1 * (m0 - m1) ** 2
    between[~np.isfinite(between)] = -1
    return int(np.argmax(between))


def _dashedness(mask):
    """Small components mean dashes; long ones mean a real edge.

    Returned as mean component size in pixels — low is dashed. Compared between
    the two layers of one sheet, never against an absolute cutoff, because the
    number scales with resolution and view size.
    """
    from scipy import ndimage
    lab, n = ndimage.label(mask, structure=np.ones((3, 3)))
    if n == 0:
        return 0.0, 0
    sizes = ndimage.sum(mask, lab, range(1, n + 1))
    sizes = sizes[sizes >= 3]
    return (float(sizes.mean()) if len(sizes) else 0.0), len(sizes)


def ink_layers(png, region=None):
    """Split this view's pale ink into two weight populations and describe them.

    Returns the Otsu split, and for each side its grey range, ink count, mean
    component size and a dashed/solid call. The SOLID side is proposed as the
    part. Proposed, not decided — look at layer='part' and layer='construction'
    before trusting it.
    """
    img = _load(png)
    x0, y0, x1, y1 = _region_px(img, region)
    sub = img[y0:y1, x0:x1]
    # Otsu on the raw pale band splits the DIMENSION TEXT'S ANTIALIASED SKIRT
    # off instead of the two line weights — on 136 it landed at 192 and left
    # the construction circles sitting inside the "part" layer. Every near-black
    # glyph contributes a halo of mid-greys that swamps the real populations, so
    # the halo is excluded before the histogram is taken.
    from scipy import ndimage
    halo = ndimage.binary_dilation(sub < DARK, np.ones((5, 5)))
    body = (sub >= DARK) & (sub < PAPER) & ~halo
    pale = sub[body]
    if pale.size < 200:
        # SINGLE-WEIGHT SHEETS ARE NOT AN ERROR, THEY ARE A DIFFERENT SHEET.
        #
        # The two-population model (pale part, black annotation) was
        # calibrated on 136. On 118 there is one ink weight: 92.5% of the
        # DARK..PAPER band sheet-wide is anti-alias halo, and inside the four
        # part views it is 100%. Every layer='part' call on that sheet
        # returned this error, on every view, so the layer the prompt tells
        # the model to use was dead for the whole run and it fell back to
        # looking twenty times. Say what the sheet is and what to use.
        return {"error": "no separate pale ink layer in that region",
                "why": ("this sheet draws geometry and annotation at the SAME "
                        "ink weight, so there is no pale/black split to make; "
                        "the pale band here is just the anti-alias halo of "
                        "black strokes"),
                "use_instead": ("layer='all' — it is the only faithful view of "
                                "a single-weight sheet. layer='geometry' would "
                                "hand you the halo, drawing every dimension "
                                "glyph as a hollow outline in the same weight "
                                "as a part edge; layer='outline' would delete "
                                "real part edges along with the leaders."),
                "single_ink_weight": True}
    cut = _otsu(pale.astype(np.int64))
    lo_m = body & (sub < cut)
    hi_m = body & (sub >= cut)
    lo_d, lo_n = _dashedness(lo_m)
    hi_d, hi_n = _dashedness(hi_m)

    # HOW FAR APART THE TWO SIDES ARE DECIDES WHETHER THERE IS AN ANSWER.
    #
    # On 136 the split is emphatic: mean runs of 6.9 px against 24.2, and the
    # short-run side really is the dashed construction circles. On 131's main
    # view it is 19.2 against 17.8, which is nothing, and a verdict read off
    # that gap would be a coin toss wearing a number. So the ratio is reported
    # and a weak one says AMBIGUOUS outright. Guessing here is expensive: the
    # whole reason this function exists is that the ruler spent a day measuring
    # construction circles while every check it had read green.
    # An EMPTY side is one ink weight, not an infinitely good split. The 1e-6
    # floor below turned fixture 148's empty faint layer into a separation of
    # 21,291,666x, which sorted straight to the top of a survey as the most
    # confident result on the board. A ratio against nothing is not a ratio.
    MIN_INK = 200
    if min(lo_m.sum(), hi_m.sum()) < MIN_INK or min(lo_d, hi_d) <= 0:
        return {"split_grey": cut, "separation": 1.0,
                "bolder": {"grey": [DARK, cut], "ink_px": int(lo_m.sum()),
                           "mean_run_px": round(lo_d, 1), "pieces": lo_n,
                           "reads_as": "unclear"},
                "fainter": {"grey": [cut, PAPER], "ink_px": int(hi_m.sum()),
                            "mean_run_px": round(hi_d, 1), "pieces": hi_n,
                            "reads_as": "unclear"},
                "part_layer": "AMBIGUOUS",
                "note": ("ONE INK WEIGHT HERE. One side of the split holds "
                         "almost no ink, so there is nothing to separate — use "
                         "layer='geometry' with ink='all' and read the shape "
                         "yourself.")}
    hi, lo = max(hi_d, lo_d), min(hi_d, lo_d)
    ratio = hi / lo
    clear = ratio >= 1.5
    part_is_faint = hi_d > lo_d          # the more continuous side is the part

    def side(name, m, dash, n, is_part):
        return {"grey": [DARK, cut] if name == "bolder" else [cut, PAPER],
                "ink_px": int(m.sum()), "mean_run_px": round(dash, 1),
                "pieces": n,
                "reads_as": ("continuous/part" if is_part else
                             "dashed/construction") if clear else "unclear"}

    out = {"split_grey": cut,
           "separation": round(ratio, 2),
           "bolder": side("bolder", lo_m, lo_d, lo_n, not part_is_faint),
           "fainter": side("fainter", hi_m, hi_d, hi_n, part_is_faint),
           "part_layer": ("fainter" if part_is_faint else "bolder")
                         if clear else "AMBIGUOUS"}
    out["note"] = (
        ("The SOLID side is proposed as the part: dashes fragment into short "
         "pieces and real edges do not. Confirm with see_drawing(layer='part') "
         "against layer='construction' before measuring — on one sheet the part "
         "was the FAINTER ink, backwards from convention.")
        if clear else
        (f"NO USABLE SPLIT HERE. The two weights differ by {ratio:.2f}x in run "
         f"length, under the 1.5x needed to call one dashed. This view probably "
         f"has a single line weight, so use layer='geometry' and ink='all' and "
         f"read the shape yourself. Do NOT assume the outermost ink is the "
         f"outline without looking."))
    return out


def _split_at(png, region):
    """The part/construction cut for this view, or None if there is no split."""
    d = ink_layers(png, region)
    if "error" in d:
        return None
    return d["split_grey"], d["part_layer"]


def _load(png):
    return np.asarray(Image.open(png).convert("L")).astype(np.int16)


def _region_px(img, region):
    """region is [x0, y0, x1, y1] in 0..1 sheet coordinates."""
    h, w = img.shape
    if not region:
        return 0, 0, w, h
    x0, y0, x1, y1 = region
    return (max(0, int(x0 * w)), max(0, int(y0 * h)),
            min(w, int(x1 * w)), min(h, int(y1 * h)))


def _thicken_for_resize(mask, src_long, out_px):
    """Fatten strokes so the downscale cannot average them into the paper.

    THIS IS WHERE MOST OF THE DRAWING WAS BEING LOST. The image goes crop ->
    thumbnail -> the API's own 1568 px cap, and a one-pixel line resampled with
    its white neighbours lands near grey 235, which is invisible. Measured on
    136's full sheet, of 251,157 ink pixels in the source the model was
    receiving 25,759 legible ones. Binarising first raises that to 90,344, and
    thickening one pixel before the resize raises it to 195,168 — 7.6x what the
    grey-stretch pipeline delivered.

    The widening is tied to how far the image is about to shrink: none when it
    is not shrinking, one pixel at about half scale. Two pixels was tried and
    rejected — it reads bolder but the callout digits merge into blobs, and the
    numbers are the half of the sheet that was already working.
    """
    from scipy import ndimage
    shrink = src_long / max(out_px, 1)
    if shrink <= 1.2:
        return mask
    k = 3 if shrink < 3 else 5
    return ndimage.binary_dilation(mask, np.ones((k, k)))


def _b64(im, out_px=1400):
    im.thumbnail((out_px, out_px), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return base64.standard_b64encode(buf.getvalue()).decode()


def geometry_mask(img):
    """The part's own lines, with the annotation layer removed.

    Erasing below DARK takes the dimension text out. What survives at the text's
    anti-aliased edges is a thin ghost outline of each digit, which is loud
    enough to read as geometry — hence the erosion, which strokes one pixel wide
    do not survive but real outlines do.
    """
    from scipy import ndimage
    ink = (img >= DARK) & (img < PAPER)
    solid = ndimage.binary_closing(ink, np.ones((3, 3)))
    return solid & ~ndimage.binary_dilation(img < DARK, np.ones((5, 5)))


# WHY THERE IS NO drawing_fill / drawing_aspect NUMBER HERE.
#
# Two attempts at one. Measuring the raw ink bounding box put fixture 136's plan
# view at aspect 1.53 against a part that had correctly built the printed
# 788.72 / 658.63 = 1.198: the extension lines run out past the outline to reach
# their arrowheads and had inflated the box. Filling the outline to discard them
# was worse — witness lines form a closed rectangular CAGE around the view, so
# binary_fill_holes filled the cage and returned 1.30, still a false alarm, and
# the leak guard missed it because the cage covers only 24% of the region.
#
# Both versions would have reported ASPECT MISMATCH on geometry that was right.
# This repo already knows where that leads: a callout checker once marked 23 of
# 45 callouts unbound on a correct part and sent the model breaking it to
# comply. A checker that invents faults is worse than no checker.
#
# So the drawing side stays a PICTURE and the model does the comparing. That is
# also the honest description of what works today — the operator spots these in
# about a second by eye, and has done it every time, on renders the harness
# already had and never once placed beside the drawing.


def crop(png, region=None, layer="geometry", out_px=1400):
    """A zoomed, contrast-stretched window on the sheet, as an image.

    layer="geometry" deletes the annotation and stretches the pale outline to
    full black — on 136 this is the difference between a ghost and a legible
    three-lobe cover. layer="all" is the sheet untouched. layer="dims" keeps
    only the annotation, for reading a dense callout cluster.

    layer="outline" additionally removes the LEADER AND WITNESS WEB. The
    part/construction split is by ink weight, and on sheets where the outline
    and the dimension lines are drawn at the same weight it separates nothing
    useful: measured on 104's plan view, layer='part' still returned every
    extension line, leader and glyph lying across the part, and the run built
    an outline out of three printed radii plus three invented ones. These
    strippers delete a straight run only when annotation sits at one of its
    ends, which is the one thing the sheet says reliably about a witness line.
    """
    img = _load(png)
    x0, y0, x1, y1 = _region_px(img, region)
    if x1 - x0 < 8 or y1 - y0 < 8:
        return {"error": f"region too small: {x1-x0}x{y1-y0} px"}
    sub = img[y0:y1, x0:x1]

    info = None
    ink_m = None
    if layer == "all":
        ink_m = None                      # the raw sheet, deliberately untouched
    elif layer == "dims":
        ink_m = sub < DARK
    elif layer == "outline":
        dark = sub < DARK
        ink_m = (sub >= DARK) & (sub < PAPER)
        # Order matters: axis-aligned witness lines first (cheap, and it takes
        # the ordinate stacks out), then the Hough pass for leaders at any
        # angle. Both keep a run whose ends touch no annotation, so a part edge
        # that happens to be long and straight survives.
        ink_m = _strip_lines(ink_m, dark)
        # THE THRESHOLD SCALES WITH THE VIEW, OR IT EATS THE BIG ARCS.
        #
        # At the ruler's fixed 45 px, this deleted 104's outline: R120.0 and
        # R84.3 are so shallow that across a few dozen pixels they ARE straight
        # to a Hough transform, and a leader points at each of them, so both
        # ends test positive and the arcs we most need vanish. Witness lines on
        # these sheets span the view; a shallow arc segment does not. A fifth
        # of the crop's long side separates them.
        minlen = max(45, int(0.20 * max(sub.shape)))
        ink_m = _strip_leaders(ink_m, dark, minlen=minlen)
    elif layer in ("part", "construction"):
        # split THIS view, never a sheet-wide constant. Run over a whole A2 the
        # detector answered "part = bolder" on 136, the exact opposite of what
        # it answers on 136's plan view alone, because the title block and ten
        # other views drown the population being asked about.
        info = ink_layers(png, region)
        if "error" in info:
            return info
        # A REGION SPANNING SEVERAL VIEWS GIVES THE WRONG LAYER, SILENTLY.
        #
        # Asked for layer='part' on the whole 136 sheet, the detector answers
        # part=bolder and this returns a NEARLY BLANK image — the real part is
        # the fainter ink, but eleven views and a title block outvote the one
        # being asked about. The model's first call is almost always the whole
        # sheet, so without this it sees an empty panel and can conclude the
        # drawing has no part in it.
        frac = ((x1 - x0) * (y1 - y0)) / float(img.shape[0] * img.shape[1])
        wide = frac > 0.35
        if wide:
            info = dict(info, warning=(
                f"THIS REGION IS {frac*100:.0f}% OF THE SHEET, so the part/"
                f"construction split is unreliable — it is computed from the "
                f"ink in the region, and several views together outvote the one "
                f"you care about. On 136 a whole-sheet call returns the wrong "
                f"layer and an almost empty picture. Use layer='geometry' to "
                f"find the views, then re-ask for 'part' on ONE view."))
        cut, pl = info["split_grey"], info["part_layer"]
        faint = (sub >= cut) & (sub < PAPER)
        bold = (sub >= DARK) & (sub < cut)
        if pl == "AMBIGUOUS":
            want = faint | bold          # no split to make; show it all
        elif (pl == "fainter") == (layer == "part"):
            want = faint
        else:
            want = bold
        ink_m = want
    else:
        # BINARY, NOT A GREY STRETCH.
        #
        # A stretch keeps a one-pixel line at whatever grey the stretch maps it
        # to, and the resize then averages it back toward the paper. Committing
        # to black first is what survives. Measured on 136's sheet: 25,759
        # legible pixels reaching the model before, 195,168 after this and the
        # thickening below.
        ink_m = (sub >= DARK) & (sub < PAPER)

    if ink_m is None:
        out = sub
    else:
        out = np.where(_thicken_for_resize(ink_m, max(sub.shape), out_px), 0, 255)

    im = Image.fromarray(out.astype(np.uint8))
    # Upscale small crops so a thin line lands on more than one pixel after the
    # API's own 1568 px cap. A detail bubble read at source scale is unreadable.
    if max(im.size) < out_px:
        f = min(3.0, out_px / max(im.size))
        im = im.resize((int(im.width * f), int(im.height * f)), Image.LANCZOS)
    r = {"_image": _b64(im, out_px),
         "region_px": [x0, y0, x1, y1], "layer": layer}
    if info:
        r["ink"] = {k: info[k] for k in
                    ("split_grey", "separation", "part_layer", "note", "warning")
                    if k in info}
    return r


def _runs(mask, axis):
    """Every maximal True run along `axis`, as (row, start, length) arrays.

    axis=1 scans rows, axis=0 scans columns. Vectorised over the whole array —
    the per-row Python loop in _strip_lines takes seconds on a 3072x2118 sheet
    and this is called on every tile.
    """
    m = mask if axis else mask.T
    p = np.zeros((m.shape[0], m.shape[1] + 2), bool)
    p[:, 1:-1] = m
    d = np.diff(p.astype(np.int8), axis=1)
    s = np.argwhere(d == 1)
    e = np.argwhere(d == -1)
    return s[:, 0], s[:, 1], e[:, 1] - s[:, 1]


def _paint_runs(shape, rows, starts, lens, axis):
    """Rebuild a mask from run triples, via a difference array."""
    h, w = shape if axis else (shape[1], shape[0])
    acc = np.zeros((h, w + 1), np.int32)
    np.add.at(acc, (rows, starts), 1)
    np.add.at(acc, (rows, starts + lens), -1)
    out = np.cumsum(acc[:, :-1], axis=1) > 0
    return out if axis else out.T


def _drop_long_runs(ink, minlen):
    """Ink with every straight run of >= minlen removed, both axes.

    Not a leader stripper — it takes part edges too, deliberately. Its only job
    is to leave the SHORT ink standing so glyph-sized blobs can be counted; a
    dimension line and a plate edge are equally unwanted for that count.
    """
    out = ink
    for axis in (1, 0):
        r, s, L = _runs(out, axis)
        k = L >= minlen
        if k.any():
            out = out & ~_paint_runs(ink.shape, r[k], s[k], L[k], axis)
    return out


def _runs_per_scanline(mask, n=200):
    """Mean ink runs per sampled row and column — a scale-free stroke count."""
    h, w = mask.shape
    if h < 2 or w < 2:
        return 0.0
    rows = np.linspace(0, h - 1, min(h, n)).astype(int)
    cols = np.linspace(0, w - 1, min(w, n)).astype(int)
    tot, lines = 0, 0
    for a in (mask[rows], mask[:, cols].T):
        p = np.zeros((a.shape[0], a.shape[1] + 2), bool)
        p[:, 1:-1] = a
        tot += int((np.diff(p.astype(np.int8), axis=1) == 1).sum())
        lines += a.shape[0]
    return tot / max(1, lines)


# THE API CAP IS THE REAL RESOLUTION, NOT out_px. Whatever crop() renders, the
# image is resampled again to 1568 px on its long edge before the model sees it,
# so a crop wider than that is a downscale no matter what out_px says.
API_CAP_PX = 1568


def _legible_span_px(sub, keep=0.95):
    """Largest SOURCE span, in px, that still delivers `keep` of its strokes.

    Measured, not derived from a gap statistic. Anti-aliasing puts a 1 px gap
    almost everywhere on these sheets, so the minimum inter-stroke gap saturates
    at 1 and separates nothing; what the model actually needs to know is how far
    this patch of drawing can shrink before its strokes merge. So shrink it and
    count: ink runs per scanline at source against runs per scanline after a
    LANCZOS downscale, over a ladder of shrink factors, and report the span at
    which that ratio crosses `keep` once passed through the API's 1568 px cap.

    On fixture 118's dense underside view a 2.0 mm wall draws as two 4 px
    strokes with a 4 px gap; the whole-sheet call shrinks it 0.51x and the two
    faces touch, which is how two independent runs read one wall as one line.
    """
    long = max(sub.shape)
    if long < 8:
        return API_CAP_PX
    src = _runs_per_scanline(sub < PAPER)
    if src <= 0:
        return API_CAP_PX
    im = Image.fromarray(np.clip(sub, 0, 255).astype(np.uint8))
    ok = 1.0
    for s in (1.25, 1.5, 2.0, 2.5, 3.0, 4.0):
        t = im.copy()
        t.thumbnail((max(8, int(long / s)), max(8, int(long / s))),
                    Image.LANCZOS)
        got = _runs_per_scanline(np.asarray(t).astype(np.int16) < PAPER)
        if got / src < keep:
            break
        ok = s
    return int(API_CAP_PX * ok)


def sheet_map(png, region=None, tiles=4):
    """WHERE THE INFORMATION IS, AT WHAT ZOOM, IN WHICH LAYER — costing no picture.

    Every reading failure this was built from is the same failure: the model had
    no map. It picked crop rectangles by eye off a whole-sheet thumbnail in which
    the target was ninety pixels wide, at a layer calibrated on a different
    sheet, and spent a sixteen-picture budget on views that hold nothing.

    Five diagnosed fixtures, one shape. On 118 the entire footprint-to-Z map
    lives in ONE view and two independent runs never cropped it. On 140 the run
    transcribed 22 of ~54 callouts and all 26 it missed sit in four dense
    regions nothing pointed it at. On 133, 149 and 118 the layer the prompt tells
    it to use is INAPPLICABLE — those sheets have one ink weight, so
    layer='part' errors outright and layer='geometry' renders the anti-alias
    halo, which draws "50.0" and "R2 TYP" as geometry. On 115 and 149 the crop
    that makes the numbers legible is the crop that merges the 1-3 px nesting
    which is the only thing saying a feature is FORMED rather than CUT.

    Returns TEXT, never an image. Give it the sheet and it tiles it; give it a
    region and it tiles that. Four things are measured per tile, and the first
    three are hard measurements rather than rankings:

        pale        share of the tile's PALE INK BAND that is not the anti-alias
                    halo of a black stroke. Near zero means the tile has ONE ink
                    weight, and then layer='part'/'construction' can only error
                    and layer='geometry' renders the halo — the dimension text
                    comes back drawn as hollow black outlines in the same weight
                    as a part edge. Measured 0.000 on every part view of 118 and
                    0.0002 on 149's DETAIL A, against 0.45-0.91 on 136 and 140.
        encloses    share of the tile lying inside a closed ink loop. Near zero
                    is TEXT WITH NO GEOMETRY UNDER IT — a notes block, an orphan
                    caption, a stack of ordinates whose features are elsewhere.
                    0.000 on 115's notes block and 140's stray dia-195 caption,
                    0.07-0.44 on every real view.
        max_span_px the widest crop of this material that still delivers 95% of
                    its strokes through the API's 1568 px cap. Crop wider and
                    strokes merge: this is what turns 115's three nested 1 px
                    outlines into one fat line that reads as a plain slot.
        callouts    glyph-sized ink blobs, and how long a line they run in. A
                    dimension callout is a short isolated group; prose runs long,
                    which is how a title block and a notes list get named as text
                    rather than as dimensions.

    LIMITS. `callouts` is a DENSITY RANKING, not a census: small corner arcs
    survive the long-run filter and inflate it, so on 118 the dense view scores
    20 per 1% of sheet against the plan view's 17 where a human count of
    annotation alone is 16 against 1. Never conclude a region is bare because
    this reads low. This tool does not read numbers, does not bind a callout to
    the feature it dimensions, and does not name views. It says where to spend
    the picture, at what width, in which layer.
    """
    from scipy import ndimage

    img = _load(png)
    H, W = img.shape
    x0, y0, x1, y1 = _region_px(img, region)
    if x1 - x0 < 16 or y1 - y0 < 16:
        return {"error": f"region too small: {x1-x0}x{y1-y0} px"}
    sub = img[y0:y1, x0:x1]
    rh, rw = sub.shape
    long = max(H, W)
    ink = sub < PAPER
    if not ink.any():
        return {"error": "no ink in that region"}

    # WHICH LAYER APPLIES, MEASURED ON THIS SHEET RATHER THAN ASSUMED.
    #
    # DARK/PAPER was calibrated on 136, where the part is pale grey ~215 and the
    # annotation near-black. On 118 and 149 there is exactly ONE ink weight and
    # every pale pixel is the anti-alias skirt of a black stroke. Dilating the
    # dark mask and asking what fraction of the PALE BAND survives is the whole
    # test — against the pale band, not against all ink, because on a
    # single-weight sheet the halo IS the band and dividing by total ink just
    # measures how black the drawing is.
    #
    # Taken over the whole sheet the number is polluted: 118 answers 0.075
    # because the title block and border carry genuine grey that no view does.
    # It is therefore computed per tile and the sheet verdict is the median, so
    # a survey of one view answers for that view.
    halo = ndimage.binary_dilation(sub < DARK, np.ones((5, 5)))
    band = (sub >= DARK) & (sub < PAPER)
    pale = band & ~halo

    # Structure computed ONCE over the whole survey, then cropped per tile. Doing
    # it per tile instead is wrong twice over: a view outline cut by a tile edge
    # no longer closes, so a real view reads as annotation-only, and a dimension
    # line cut by a tile edge becomes short enough to count as a glyph.
    short = _drop_long_runs(ink, max(8, int(round(long / 120.0))))
    lab, n = ndimage.label(short, structure=np.ones((3, 3)))
    g_lo = max(3, int(round(long / 700.0)))
    g_hi = max(g_lo + 4, int(round(long / 90.0)))
    blobs = np.zeros(sub.shape, bool)
    widths = []
    if n:
        sizes = ndimage.sum(short, lab, range(1, n + 1))
        for i, sl in enumerate(ndimage.find_objects(lab)):
            bh = sl[0].stop - sl[0].start
            bw = sl[1].stop - sl[1].start
            if not (g_lo <= bh <= g_hi and g_lo <= bw <= g_hi):
                continue
            if sizes[i] < 0.25 * bh * bw:      # a thin arc fragment, not a digit
                continue
            blobs[sl][lab[sl] == i + 1] = True
            widths.append(bw)
    blab, _ = ndimage.label(blobs, structure=np.ones((3, 3)))
    # PROSE RUNS LONG, A CALLOUT DOES NOT. Join glyphs across 0.7 of a glyph
    # width of white and measure how long the runs get, in glyph widths. The
    # longest tenth is the statistic that separates them: a title block reaches
    # 8.2 and a notes list 18.8, against 2.5-4.8 for every drawing view measured
    # — 118's dense underside, 118's plan, 149's DETAIL A, 149's V-pocket, 140's
    # DETAIL C, 133's SECTION A-A. Normalising by the MEASURED glyph width and
    # not by the size band matters: a detail bubble draws its callouts at twice
    # the scale, and against a fixed band DETAIL A read as prose and got
    # suppressed, which is the one region that decides fixture 149.
    mw = float(np.median(widths)) if widths else float(g_hi)
    linked = ndimage.binary_dilation(blobs, np.ones((1, max(3, int(0.7 * mw)))))
    tlab, tn = ndimage.label(linked, structure=np.ones((3, 3)))
    tlen = np.zeros(tn + 1)
    for i, sl in enumerate(ndimage.find_objects(tlab), start=1):
        tlen[i] = (sl[1].stop - sl[1].start) / mw
    # A tile that holds prose AND geometry must not be thrown away for the prose:
    # on 115 the formed-feature cluster shares its tile with the worded bend
    # stacks, and suppressing that tile suppresses the feature the whole fixture
    # turns on. So the SHORT runs are counted separately as dimension callouts
    # and the ranking uses those; the prose is reported, not punished.
    prose = np.zeros(tn + 1, bool)
    prose[1:] = tlen[1:] >= 6.0
    dlab = np.where(prose[tlab], 0, blab)

    # THE SHEET BORDER IS ONE CLOSED LOOP AROUND EVERYTHING. Left in, it makes
    # binary_fill_holes report 0.85 "enclosed" for every tile of a whole-sheet
    # survey, which destroys the one clean signal here — 115's notes block and
    # 140's orphan caption both measure 0.000 on their own and 0.85 through the
    # frame. Runs spanning 85% of the surveyed region are the frame and the
    # title-block ruling; a part edge inside a view crop does not reach that.
    unframed = ink.copy()
    for axis, span in ((1, rw), (0, rh)):
        r_, s_, L_ = _runs(unframed, axis)
        k_ = L_ >= 0.85 * span
        if k_.any():
            unframed &= ~_paint_runs(ink.shape, r_[k_], s_[k_], L_[k_], axis)
    holes = ndimage.binary_fill_holes(unframed) & ~unframed
    hl, hn = ndimage.label(holes)
    if hn:
        hs = ndimage.sum(holes, hl, range(1, hn + 1))
        small = np.where(hs < (long / 90.0) ** 2)[0] + 1
        if small.size:
            holes &= ~np.isin(hl, small)       # the inside of an 8 is not a view

    tiles = max(1, min(6, int(tiles)))
    # OVERLAP IS NOT COSMETIC. On 118 the ten Y ordinates sit 140-300 px left of
    # the walls they dimension, so a tile that stops between them hands back a
    # picture of pure numbers. A sixth of a tile each way puts the callouts and
    # their features in the same crop.
    ov = 1.0 / (6.0 * tiles)
    cells = []
    for j in range(tiles):
        for i in range(tiles):
            fx0 = max(0.0, i / tiles - ov)
            fx1 = min(1.0, (i + 1) / tiles + ov)
            fy0 = max(0.0, j / tiles - ov)
            fy1 = min(1.0, (j + 1) / tiles + ov)
            a, b = int(fx0 * rw), int(fy0 * rh)
            c, d = int(fx1 * rw), int(fy1 * rh)
            t_ink = ink[b:d, a:c]
            ip = 100.0 * t_ink.mean()
            gl = int(np.unique(blab[b:d, a:c]).size - 1)   # minus background
            dg = int(np.unique(dlab[b:d, a:c]).size - 1)
            tl = np.unique(tlab[b:d, a:c])
            tl = tlen[tl[tl > 0]]
            pb = int(band[b:d, a:c].sum())
            pct_sheet = 100.0 * ((c - a) * (d - b)) / float(H * W)
            cells.append({
                "region": [round(x0 / W + fx0 * (x1 - x0) / W, 3),
                           round(y0 / H + fy0 * (y1 - y0) / H, 3),
                           round(x0 / W + fx1 * (x1 - x0) / W, 3),
                           round(y0 / H + fy1 * (y1 - y0) / H, 3)],
                "px": [c - a, d - b],
                "ink_pct": round(float(ip), 2),
                "callouts": dg,
                "prose_glyphs": gl - dg,
                "callouts_per_pct_sheet": round(dg / max(pct_sheet, 1e-9), 1),
                "longest_text_run": round(float(np.percentile(tl, 90)), 1)
                                    if tl.size else 0.0,
                "encloses": round(float(holes[b:d, a:c].mean()), 3),
                "pale": round(float(pale[b:d, a:c].sum()) / max(pb, 1), 4)
                        if pb >= 200 else 0.0,
                # "empty" needs BOTH: an ordinate stack is 0.4% ink and thirty
                # numbers, and calling that empty is exactly the mistake that
                # loses 118's Y stack.
                "_live": bool(ip >= 0.5 or gl >= 3),
                "max_span_px": (_legible_span_px(sub[b:d, a:c])
                                if (ip >= 0.5 or gl >= 3) else API_CAP_PX)})

    # The dense/sparse cut is taken against THIS survey's own median rather than
    # a constant: tiling a whole A2 and tiling one detail bubble put the same
    # drawing at densities an order of magnitude apart, and a fixed threshold
    # calls every tile of one and no tile of the other.
    live = [c for c in cells if c["_live"]]
    mid = float(np.median([c["callouts_per_pct_sheet"] for c in live])) \
        if live else 0.0
    rows, ranked = [], []
    for k, c in enumerate(cells):
        if not c.pop("_live"):
            c["reads_as"], ch = "empty", "."
        elif c["encloses"] < 0.01:
            c["reads_as"], ch = ("text only, NO GEOMETRY UNDER IT — a notes "
                                 "list, an orphan caption, or an ordinate "
                                 "stack whose features are in another tile"), "n"
        elif c["longest_text_run"] >= 6.0:
            c["reads_as"], ch = ("holds worded text — title block, a notes "
                                 "list, or worded callouts"), "T"
        elif c["callouts_per_pct_sheet"] >= 1.25 * mid:
            c["reads_as"], ch = "geometry + dense callouts", "G"
        else:
            c["reads_as"], ch = "geometry, sparse callouts", "g"
        if max(c["px"]) > c["max_span_px"]:
            c["split_further"] = (
                f"{max(c['px'])} px of material against a {c['max_span_px']} px "
                f"legible span — one crop of this tile MERGES strokes. Halve it.")
        # T TILES ARE RANKED, NOT SUPPRESSED. Suppressing them puts the title
        # block out of the top slots, which is what it deserves — and on 115 it
        # also buried the formed-feature cluster, whose tile happens to share
        # room with the worded bend stacks, and that cluster is the whole
        # fixture. Ranking by DIMENSION callouts (prose glyphs excluded from the
        # count) demotes the title block on its own without hiding anything.
        if ch != ".":
            ranked.append(c)
        if k % tiles == 0:
            rows.append("")
        rows[-1] += ch
    ranked.sort(key=lambda c: -c["callouts_per_pct_sheet"])

    pv = [c["pale"] for c in live if c["pale"] > 0] or [0.0]
    single = float(np.median(pv)) < 0.05
    delivered = _legible_span_px(sub)
    return {
        "surveyed": [round(x0 / W, 3), round(y0 / H, 3),
                     round(x1 / W, 3), round(y1 / H, 3)],
        "px": [rw, rh],
        "ink": {
            "single_weight": bool(single),
            "median_tile_pale_share": round(float(np.median(pv)), 4),
            "use_layer": "all" if single else "geometry",
            "why": (
                f"Median over inked tiles: {np.median(pv)*100:.1f}% of the pale "
                f"ink band survives once the anti-alias halo of the black "
                f"strokes is removed. "
                + ("THIS DRAWING HAS ONE INK WEIGHT. layer='part' and "
                   "layer='construction' can only return "
                   "'almost no pale ink in that region', and layer='geometry' "
                   "renders the halo — every dimension glyph comes back as a "
                   "hollow black outline in the same weight as a part edge. "
                   "Use layer='all' and read the shape yourself."
                   if single else
                   "There is a real pale population, so the part/construction "
                   "split is available. Confirm with ink_layers on the ONE view "
                   "you care about — on one sheet the part was the FAINTER "
                   "ink, backwards from convention."))},
        "legible_span_px": delivered,
        "note_on_zoom": (
            f"One crop of this whole region is {max(rh, rw)} px of material "
            f"against a {delivered} px legible span"
            + (" — it fits."if max(rh, rw) <= delivered else
               " — IT DOES NOT FIT. Strokes will merge; crop the tiles below "
               "rather than the whole thing.")),
        "map": {"legend": ". empty | g geometry, sparse callouts | "
                          "G geometry + dense callouts | "
                          "n callouts only, geometry elsewhere | T text block",
                "rows": rows},
        "tiles": cells,
        "look_here_first": [
            {"region": c["region"], "reads_as": c["reads_as"],
             "callouts": c["callouts"], "max_span_px": c["max_span_px"]}
            for c in ranked[:5]],
        "note": (
            "Costs no picture. Spend the ones you have on 'look_here_first' in "
            "order, at the layer named above. Never spend one on a tile marked "
            "'callouts only' expecting to see the feature it dimensions — that "
            "geometry is in a different tile; widen the region until 'encloses' "
            "rises. A tile carrying 'split_further' cannot be read in one crop "
            f"at any out_px, because the API resamples to {API_CAP_PX} px "
            "regardless; call this again with that tile as the region. LIMITS: "
            "'callouts' is a density ranking, not a census — small corner arcs "
            "inflate it — so never conclude a region is bare because it reads "
            "low. The densest text on any sheet is the TITLE BLOCK, so on a "
            "whole-sheet survey expect it near the top of the ranking marked "
            "'T'; it is not suppressed, because on one fixture suppressing "
            "text-bearing tiles also buried the feature the fixture turned on. "
            "'pale', 'encloses' and 'max_span_px' are measurements.")}


def find_circles(png, region, mm_wide, mm_tall, part_box, min_dia_mm=1.0,
                 max_dia_mm=400.0, out_px=1500):
    """Measure every circle drawn in one view, in millimetres.

    USE IT TO SIZE A HOLE. DO NOT USE IT TO COUNT THEM.

    Benchmarked against fixture 117's plan view, whose 18 drawn circles an
    independent agent ring-fitted at 8.0mm. Four iterations:

      filled mask + Hough      1 circle
      + Canny + octave sweep   1 circle    524 candidates, ZERO passed coverage
      + banded coverage       11 circles   scattered 3.6..9.1
      contours + circularity  29 circles   a TIGHT CLUSTER at 7.62..7.86

    That cluster is the result. Ten circles land within 3% of the printed
    8.00, which separates 8 from 6 with room to spare — and telling those
    apart is the entire point, because interface scoring is a cliff and
    fixture 117 shipped NINE holes at 6mm where the sheet draws 8.

    WHY CONTOURS. A drawn hole is a closed inked ring, so it IS a contour;
    Hough's accumulator has too few votes to localise a 7px radius. Keeping a
    contour only when 4*pi*A/P^2 >= 0.6 is what rejects centre-mark crosses
    and hatching corners.

    THE LIMIT, MEASURED: it recovers 8-10 of 117's 18 holes, because a
    centre-mark cross drawn through a small ring breaks the contour. So a
    diameter it reports is evidence; a COUNT it reports is a floor, never a
    census. Do not use it for rule C (hole counting) — that still needs the
    radial-profile fit. Sizes carry a systematic ~2-3% low bias against the
    printed value; treat a reading as "which callout is this nearest", not as
    a dimension to build from.

    WHY THIS SHOULD BE A TOOL AND NOT A PROMPT RULE. We first wrote it as a rule —
    "calibrate px/mm and fit the drawn radius rather than inventing a
    diameter" — and re-ran six fixtures. It fixed the one whose defect was
    literally an invented number and did nothing for 137 or 112, whose holes
    are also the wrong size, because the model simply did not perform the fit.
    A measurement you ask for is a measurement you usually do not get; a
    measurement the harness hands back is one you cannot skip.

    This matters more than its size suggests: interface is 40% of the
    generation score and it is a CLIFF — sub-volume IoU >=0.95 scores 1.0 and
    <=0.80 scores 0.0. A hole at 6mm where the sheet draws 8mm is IoU 0.5625,
    a flat zero, and fixture 117 shipped NINE of them.

    Same part_box contract as grid() and ruler(): the box you declare is
    exactly mm_wide x mm_tall, and everything is measured from its
    bottom-left. Calibration is checked on both axes and refuses to answer if
    they disagree, because a wrong scale silently rescales every diameter.

    Returns the circles sorted by diameter, plus an overlay image with each
    detection drawn on it so the reading can be SEEN, not trusted.
    """
    import cv2

    img = _load(png)
    x0, y0, x1, y1 = _region_px(img, region)
    sub = img[y0:y1, x0:x1]
    rh, rw = sub.shape

    if not part_box or len(part_box) != 4:
        return {"error": "part_box [x0,y0,x1,y1] in region fractions is required"}
    bx0, by0, bx1, by1 = part_box
    bw_px, bh_px = abs(bx1 - bx0) * rw, abs(by1 - by0) * rh
    if bw_px < 20 or bh_px < 20:
        return {"error": f"part_box is {bw_px:.0f}x{bh_px:.0f} px, too small"}
    mmx, mmy = mm_wide / bw_px, mm_tall / bh_px
    # 5%, not 2%. The box is placed by eye off a rendered view, so a couple of
    # percent is the reading, not an error — the guard exists to catch a box on
    # the WRONG FEATURE (the first test here was 41% out) rather than to demand
    # pixel perfection. 5% on an 8mm hole is 0.4mm, still nowhere near
    # confusing 6mm with 8mm, which is the call this tool exists to make. The
    # residual is reported either way so it can be carried into the reading.
    disagree = abs(mmx - mmy) / max(mmx, mmy)
    if disagree > 0.05:
        return {"error": f"calibration disagrees by {disagree*100:.1f}% between "
                         f"axes ({mmx:.4f} vs {mmy:.4f} mm/px). The part_box is "
                         f"on the wrong feature; every diameter would scale "
                         f"with it. Re-place it on the span you declared."}
    mm_per_px = (mmx + mmy) / 2.0

    ink = ((sub >= DARK) & (sub < PAPER)) | (sub < DARK)
    rmin = max(3, int(0.5 * min_dia_mm / mm_per_px))
    rmax = max(rmin + 2, int(0.5 * max_dia_mm / mm_per_px))

    # CONTOURS, NOT HOUGH. Hough was tried three ways on 117 (filled mask,
    # Canny, octave sweep) and peaked at 11 scattered detections against a
    # known 18-at-8.0mm — at r~7px the accumulator simply has too few votes to
    # localise. A drawn hole is a CLOSED INKED RING, so the ring is a contour:
    # find it, take its minimum enclosing circle, and keep it only if the
    # contour really is round (area and perimeter both agree with that circle).
    # That test is what rejects centre-mark crosses, hatching corners and text.
    cnts, _ = cv2.findContours(np.where(ink, 255, 0).astype(np.uint8),
                               cv2.RETR_LIST, cv2.CHAIN_APPROX_NONE)
    raw = []
    for c in cnts:
        if len(c) < 8:
            continue
        (cx, cy), r = cv2.minEnclosingCircle(c)
        if not (rmin <= r <= rmax):
            continue
        peri = cv2.arcLength(c, True)
        if peri <= 0:
            continue
        # circularity 4*pi*A/P^2 is 1.0 for a perfect circle; a ring traced as
        # a contour comes back near 1 on the outside, a cross or a corner does
        # not. 0.6 keeps slightly broken rings and still rejects crosses.
        circ = 4.0 * np.pi * cv2.contourArea(c) / (peri * peri)
        if circ < 0.6:
            continue
        raw.append((cx, cy, r))
    if not raw:
        return {"error": "no circular contours in that region",
                "mm_per_px": round(mm_per_px, 5)}
    found = [np.array(raw, dtype=float)]

    # COVERAGE, NOT THE HOUGH VOTE. A centre-mark cross and a hatch corner both
    # win votes; only a real circle has ink all the way round. Sampling the ring
    # and demanding most of it be inked is what separates them.
    ang = np.linspace(0, 2 * np.pi, 72, endpoint=False)

    def coverage(cx, cy, r):
        """Fraction of the ring that lands on ink, over a +/-1px band.

        SAMPLING AT EXACTLY r FINDS NOTHING. A hole 8mm across on these sheets
        is r ~ 7px and the drawn ring is 1-2px wide, so Hough's radius estimate
        being one pixel out puts every sample just inside or outside the line:
        measured on 117, 524 candidates and ZERO passed. Taking the best of
        r-1, r, r+1 tolerates that without loosening the threshold itself.
        """
        best = 0.0
        for rr in (r - 1.0, r, r + 1.0):
            if rr < 2:
                continue
            px = np.clip((cx + rr * np.cos(ang)).astype(int), 0, rw - 1)
            py = np.clip((cy + rr * np.sin(ang)).astype(int), 0, rh - 1)
            best = max(best, float(ink[py, px].mean()))
        return best

    out = []
    for cx, cy, r in found[0]:
        cov = coverage(cx, cy, r)
        if cov < 0.85:
            continue
        out.append({"dia_mm": round(2 * r * mm_per_px, 2),
                    "x_mm": round((cx - min(bx0, bx1) * rw) * mm_per_px, 2),
                    "y_mm": round((max(by0, by1) * rh - cy) * mm_per_px, 2),
                    "coverage": round(cov, 2)})

    out.sort(key=lambda d: (-d["dia_mm"], d["x_mm"]))
    # collapse concentric duplicates from thick lines
    keep = []
    for c in out:
        if not any(abs(c["dia_mm"] - k["dia_mm"]) < 0.15
                   and abs(c["x_mm"] - k["x_mm"]) < 0.5
                   and abs(c["y_mm"] - k["y_mm"]) < 0.5 for k in keep):
            keep.append(c)

    vis = cv2.cvtColor(np.where(ink, 0, 255).astype(np.uint8), cv2.COLOR_GRAY2BGR)
    for cx, cy, r in found[0]:
        if coverage(cx, cy, r) >= 0.85:
            cv2.circle(vis, (int(cx), int(cy)), int(r), (0, 0, 255), 2)
    im = Image.fromarray(cv2.cvtColor(vis, cv2.COLOR_BGR2RGB))

    tally = {}
    for c in keep:
        tally[c["dia_mm"]] = tally.get(c["dia_mm"], 0) + 1
    return {"_image": _b64(im, out_px),
            "mm_per_px": round(mm_per_px, 5),
            "calibration_spread_pct": round(disagree * 100, 1),
            "circles": keep[:80],
            "count": len(keep),
            "by_diameter": dict(sorted(tally.items(), key=lambda kv: -kv[1])),
            "note": ("Every circle here was MEASURED off the sheet, not read "
                     "from a callout. Each is drawn on the overlay — look at "
                     "it and drop any that sit on a centre-mark or hatching. "
                     "A diameter callout applies only to the circles its "
                     "leader touches; for the rest these numbers are the "
                     "evidence. Interface scoring is a cliff, so a hole built "
                     "at 6mm where the sheet draws 8mm scores ZERO, not "
                     "partial credit. TWO LIMITS, both measured: readings run "
                     "about 2-3% LOW, so match a reading to the nearest "
                     "printed callout rather than building from it; and the "
                     "COUNT is a floor, not a census — a centre-mark cross "
                     "through a small ring breaks its contour, and on the "
                     "fixture this was benchmarked against it recovered 10 of "
                     "18 holes. Never conclude a hole is absent because it is "
                     "missing here.")}


def grid(png, region, mm_wide, mm_tall, part_box, step_mm=50, layer="part",
         out_px=1600):
    """Lay a labelled mm grid over one view so positions can be READ, not guessed.

    The ruler tried to hand back measured positions and failed twice: it cannot
    trace an outline (seven methods) and it cannot bind a callout to a feature
    (0.99x against random). Both failed the same way — it reported where ink is,
    and there is too much ink for that to mean anything.

    A grid inverts the direction. It draws KNOWN mm positions onto the picture
    and lets the reader say what sits on them. Nothing is detected, so nothing
    can be detected wrong; the only thing that can be off is the calibration,
    and part_box already has the span and aspect guards for that.

    Same part_box contract as ruler: the box you draw is declared to be exactly
    mm_wide x mm_tall, and every label is measured from its bottom-left.
    """
    img = _load(png)
    x0, y0, x1, y1 = _region_px(img, region)
    sub = img[y0:y1, x0:x1]
    rh, rw = sub.shape

    if not part_box or len(part_box) != 4:
        return {"error": "part_box required: [x0,y0,x1,y1] as fractions of this "
                         "region, drawn tight around the part in ONE view"}
    bx0, by0 = int(part_box[0] * rw), int(part_box[1] * rh)
    bx1, by1 = int(part_box[2] * rw) - 1, int(part_box[3] * rh) - 1
    w_px, h_px = bx1 - bx0 + 1, by1 - by0 + 1
    if w_px < 8 or h_px < 8:
        return {"error": f"part_box too small: {w_px}x{h_px} px"}
    sx, sy = mm_wide / w_px, mm_tall / h_px

    info = ink_layers(png, region)
    if layer in ("part", "construction") and "error" not in info:
        cut, pl = info["split_grey"], info["part_layer"]
        faint = (sub >= cut) & (sub < PAPER)
        bold = (sub >= DARK) & (sub < cut)
        if pl == "AMBIGUOUS":
            ink_m = faint | bold
        elif (pl == "fainter") == (layer == "part"):
            ink_m = faint
        else:
            ink_m = bold
    else:
        ink_m = (sub >= DARK) & (sub < PAPER)

    scale = out_px / max(rw, rh)
    im = Image.fromarray(np.where(ink_m, 0, 255).astype(np.uint8)).convert("RGB")
    if scale > 1:
        im = im.resize((int(rw * scale), int(rh * scale)), Image.LANCZOS)
    else:
        scale = 1.0
    from PIL import ImageDraw, ImageFont
    d = ImageDraw.Draw(im)
    try:
        f = ImageFont.truetype("arial.ttf", max(11, int(13 * scale)))
    except Exception:
        f = ImageFont.load_default()

    # Grid AFTER the ink and in colour, so it can never be mistaken for a line
    # on the drawing. Every fifth line is heavier purely to make counting easy.
    n_v = int(mm_wide // step_mm) + 1
    n_h = int(mm_tall // step_mm) + 1
    for i in range(n_v):
        mm = i * step_mm
        px = (bx0 + mm / sx) * scale
        major = i % 5 == 0
        d.line([(px, 0), (px, im.height)],
               fill=(0, 150, 255) if major else (170, 215, 245),
               width=2 if major else 1)
        if major:
            d.text((px + 3, 3), f"{mm:g}", fill=(0, 110, 200), font=f)
    for j in range(n_h):
        mm = j * step_mm
        py = (by1 - mm / sy) * scale
        major = j % 5 == 0
        d.line([(0, py), (im.width, py)],
               fill=(230, 100, 0) if major else (245, 200, 165),
               width=2 if major else 1)
        if major:
            d.text((3, py + 2), f"{mm:g}", fill=(200, 80, 0), font=f)
    d.rectangle([bx0 * scale, by0 * scale, bx1 * scale, by1 * scale],
                outline=(0, 200, 90), width=3)

    out = {"_image": _b64(im, out_px),
           "step_mm": step_mm,
           "mm_per_px": [round(float(sx), 4), round(float(sy), 4)],
           "note": (f"BLUE verticals are X in mm, ORANGE horizontals are Y in mm, "
                    f"both measured from the bottom-left of the GREEN box, "
                    f"every {step_mm} mm with a label every {step_mm*5} mm. "
                    f"Read a feature's position by which lines it sits between "
                    f"and interpolate. Nothing here is detected — the grid is "
                    f"drawn at known positions, so the only thing that can be "
                    f"wrong is the green box, which you declared.")}
    if "error" not in info:
        out["ink"] = {k: info[k] for k in ("split_grey", "separation",
                                           "part_layer") if k in info}
    return out


# --------------------------------------------------------------------------
# the ruler
# --------------------------------------------------------------------------
#
# WHAT THIS TOOL IS NOT FOR, ESTABLISHED BY TEST.
#
# It cannot trace an outline: seven methods tried on 136, seven failures, listed
# in ruler()'s note. It also cannot help BIND a printed callout to a feature,
# which was the fallback hope. Of 136's twelve printed X ordinates, seven have a
# crossing within 2 mm — and twelve RANDOM values over the same span score 7.0.
# A ratio of 0.99. Twenty-four scanlines yield 169 distinct crossings across
# 788 mm, one every 4.7 mm, so at any useful tolerance every number hits
# something and the match carries no information.
#
# Both failures have one cause: annotation still in the measured mask. Until a
# scanline crosses only the part, density defeats every use of the numbers.
#
# What survives is calibration and verification — part_box with its span and
# aspect guards caught a 24 mm displacement and settled 131's dimension
# orientation unaided, and those are real. Treat this as an instrument the model
# aims deliberately at one question, never as a source of an outline.
#
# The model can read every printed number on the sheet and still trace a blob,
# because the outline's shape BETWEEN dimensioned points is drawn, not printed.
# Asked to reproduce it, the model types coordinates it estimated by eye from
# the image — 39 guessed vertices on the 136 run — which is freehand drawing.
# The operator can trace the outline correctly because a human eye on a zoomed
# view has an implicit ruler. This is the explicit one.
#
# Why this is not the auto-measurement that failed three times: those tried to
# hand the model FINISHED numbers (an aspect, a fill, fitted circles) with no
# way to see whether the extraction was garbage. The ruler answers one narrow
# question — "where does ink cross this line" — and returns the overlay image
# WITH the numbers, so the model judges every crossing against its own eyes.
# The drawing stays a picture; the model stays the judge.

def _strip_leaders(ink, dark, minlen=45):
    """Delete straight segments at ANY angle that end at annotation.

    _strip_lines below finds candidates with binary_opening against horizontal
    and vertical structuring elements, so it is blind to every diagonal. On 136
    that left the whole fan of leader lines running from the callout text into
    the casting, and they were still in the mask the ruler measured: the part
    layer held 26,687 px of ink and only about 10,000 of it was the part.

    A Hough transform finds segments regardless of angle. The keep/delete rule
    is the one already established here — annotation at an end means it is a
    leader or a witness line, a part edge ends at a corner and touches none.
    """
    import cv2
    from scipy import ndimage
    seg = cv2.HoughLinesP(np.where(ink, 255, 0).astype(np.uint8), 1,
                          np.pi / 360, threshold=40,
                          minLineLength=minlen, maxLineGap=4)
    if seg is None:
        return ink
    near = ndimage.binary_dilation(dark, np.ones((17, 17)))
    h, w = near.shape
    # A part edge is on the ink convex hull at BOTH ends. A leader has
    # one end in callout text (inside or off the hull) and one on a
    # feature. Dimension arrows parked ON a plate end used to condemn
    # the plate — fixture 133's wing ends vanished and read invented.
    ys, xs = np.where(ink)
    hull = None
    if xs.size >= 8:
        hull = cv2.convexHull(
            np.stack([xs, ys], axis=1).astype(np.int32))
    on_hull = lambda x, y: (
        hull is not None
        and cv2.pointPolygonTest(hull, (float(x), float(y)), True) >= -3.0)
    kill = np.zeros(ink.shape, np.uint8)
    for s in seg.reshape(-1, 4):
        a, b, c, d = (int(v) for v in s)
        if on_hull(a, b) and on_hull(c, d):
            continue
        if (near[min(max(b, 0), h - 1), min(max(a, 0), w - 1)]
                or near[min(max(d, 0), h - 1), min(max(c, 0), w - 1)]):
            cv2.line(kill, (a, b), (c, d), 1, 3)
    return ink & ~kill.astype(bool)


def _strip_lines(ink, dark=None, run=140):
    """Ink minus the dimension and witness lines, keeping straight PART edges.

    Length alone cannot tell them apart. The first version deleted every
    axis-aligned run over 140 px, which is fine on a casting made of curves and
    silently amputates a plate: a rectangular part's own edges are exactly long
    straight runs, and removing them leaves the ruler measuring the inside of a
    part whose boundary it just erased.

    What actually separates them is where they END. A witness or dimension line
    terminates at an arrowhead or runs into the dimension text, and on these
    sheets that annotation is near-black while the geometry is pale — the one
    distinction the sheet makes reliably. So a long straight run is deleted only
    if annotation sits at one of its ends. A part edge ends at a corner, touches
    no arrowhead, and stays.

    `dark` is the annotation mask. Without it this falls back to the old
    length-only rule, which is wrong for plates but better than nothing.
    """
    from scipy import ndimage
    lines = (ndimage.binary_opening(ink, np.ones((1, run)))
             | ndimage.binary_opening(ink, np.ones((run, 1))))
    if dark is None or not dark.any():
        return ink & ~ndimage.binary_dilation(lines, np.ones((3, 3)))

    # Per RUN, not per connected component. Classifying components deleted a
    # whole plate: its outline, its witness lines and its dimension line are one
    # blob, so a single arrowhead condemned all of it. A maximal straight run is
    # the right unit — one edge, one witness line, one dimension line each.
    near = ndimage.binary_dilation(dark, np.ones((15, 15)))
    doomed = np.zeros_like(lines)
    # Rejoin plate corners that overall-arrows painted dark (119) without
    # jumping the gap to a nearby dimension line. Then the largest blob's
    # AABB is the OD.
    pale = ink & ~dark
    joined = ndimage.binary_dilation(pale, np.ones((5, 5))) & ink
    labeled, ncc = ndimage.label(joined.astype(np.uint8))
    boxes = []
    if ncc:
        for i in range(1, ncc + 1):
            if int((labeled == i).sum()) < run:
                continue
            ys, xs = np.where(labeled == i)
            boxes.append((int(ys.min()), int(ys.max()),
                          int(xs.min()), int(xs.max()),
                          int((labeled == i).sum())))
    cluster = []
    if boxes:
        boxes.sort(key=lambda b: -b[4])
        cluster = [boxes[0][:4]]

        def sep(a, b):
            dy = (0 if a[0] <= b[1] and b[0] <= a[1]
                  else min(abs(a[0] - b[1]), abs(b[0] - a[1])))
            dx = (0 if a[2] <= b[3] and b[2] <= a[3]
                  else min(abs(a[2] - b[3]), abs(b[2] - a[3])))
            return max(dx, dy)

        changed = True
        while changed:
            changed = False
            for b in boxes:
                bb = b[:4]
                if bb in cluster:
                    continue
                if any(sep(bb, c) <= 8 for c in cluster):
                    cluster.append(bb)
                    changed = True
    rmin = rmax = cmin = cmax = None
    if cluster:
        rmin = min(b[0] for b in cluster)
        rmax = max(b[1] for b in cluster)
        cmin = min(b[2] for b in cluster)
        cmax = max(b[3] for b in cluster)

    # 118: cluster AABB filled the crop (rmin=0) so ±4 px missed the
    # single-weight top OD at the first dense ink row (row 8, 8 px in).
    # Keep that row. Do not keep the last dense row — that is usually
    # the overall dimension under the part.
    dense_r = np.where(ink.sum(1) >= 0.55 * ink.shape[1])[0]
    dense_c = np.where(ink.sum(0) >= 0.55 * ink.shape[0])[0]

    for axis in (0, 1):
        m = lines if axis else lines.T
        nr = near if axis else near.T
        out = np.zeros_like(m)
        for i in range(m.shape[0]):
            row = m[i]
            if not row.any():
                continue
            d = np.diff(np.concatenate(([0], row.view(np.int8), [0])))
            for a, b in zip(np.where(d == 1)[0], np.where(d == -1)[0]):
                if (b - a) < run:
                    continue
                if nr[i, a] or nr[i, b - 1]:
                    on_od = False
                    if rmin is not None:
                        if axis and min(abs(i - rmin), abs(i - rmax)) <= 4:
                            on_od = True
                        if (not axis) and min(abs(i - cmin), abs(i - cmax)) <= 4:
                            on_od = True
                    if axis and dense_r.size and abs(i - int(dense_r[0])) <= 3:
                        on_od = True
                    if (not axis) and dense_c.size and min(
                            abs(i - int(dense_c[0])),
                            abs(i - int(dense_c[-1]))) <= 3:
                        on_od = True
                    if on_od:
                        continue
                    out[i, a:b] = True
        doomed |= out if axis else out.T
    return ink & ~ndimage.binary_dilation(doomed, np.ones((3, 3)))


def ruler(png, region, scan, at, mm_wide, mm_tall, part_box=None,
          ink="part", out_px=1500):
    """Measured ink crossings along scanlines, in mm, plus the overlay to judge.

    region   the view rectangle in 0..1 sheet coords (same as see_drawing)
    scan     "h": horizontal lines, crossings reported as X positions in mm
             "v": vertical lines, crossings reported as Y positions in mm
    at       up to 6 fractions (0..1) across the view: for "h", 0=top of the
             part bbox, 1=bottom; for "v", 0=left, 1=right
    mm_wide/mm_tall
             the PRINTED envelope of the part in this view. The scale is
             anchored to these transcribed numbers, never fitted.

    Positions are measured from the part's bottom-left corner, matching the
    ordinate dimensions on the sheet. The tool also reports the cleaned blob's
    aspect against mm_wide/mm_tall — if they disagree past 2% the calibration
    is suspect and it says so rather than letting the numbers stand.
    """
    img = _load(png)
    x0, y0, x1, y1 = _region_px(img, region)
    sub = img[y0:y1, x0:x1]
    # Which ink is the part gets decided PER VIEW, by ink_layers, never by a
    # constant. ink="part" measures only that layer, which is what stops the
    # ruler doing what it did on 136: reporting the dashed construction circles
    # as the silhouette because they are the outermost strokes on the sheet.
    layers = ink_layers(png, region)
    used = "all"
    if ink != "all" and "error" not in layers:
        cut, pl = layers["split_grey"], layers["part_layer"]
        faint = (sub >= cut) & (sub < PAPER)
        bold = (sub >= DARK) & (sub < cut)
        if pl in ("fainter", "bolder"):
            mask = faint if pl == "fainter" else bold
            # A CONSTRUCTION STROKE ANTIALIASES INTO THE PART'S BAND.
            #
            # Splitting on grey alone left the three circles' soft edges sitting
            # in the part layer, so they still crossed every scanline and the
            # ruler still reported them. Their cores are on the other side of
            # the split, so widening that side by two pixels and subtracting it
            # takes the skirt with it: 26,687 px of "part" fell to 19,598, and
            # the circles left the mask entirely.
            from scipy import ndimage as _nd
            other = bold if pl == "fainter" else faint
            mask = mask & ~_nd.binary_dilation(other, np.ones((5, 5)))
            used = f"part ({pl})"
        else:
            mask = (sub >= DARK) & (sub < PAPER)
            used = "all (no usable split — see ink.note)"
    else:
        mask = (sub >= DARK) & (sub < PAPER)
    dark_m = sub < DARK
    # LEADER REMOVAL ONLY. Running _strip_lines first as well ate the part.
    #
    # Stacked, the two over-delete: _strip_lines drops long axis-aligned runs
    # whose end touches annotation, and on 136's right side the casting's own
    # straightish edges sit right against the ordinate stack, so they qualify.
    # Scanline F then reported the part ending at x=284.5 where it actually
    # reaches ~700 — the ruler measuring the inside of a boundary it had just
    # deleted, which is the exact failure _strip_lines' own docstring warns
    # about for plates. _strip_leaders alone handles both cases, because a Hough
    # segment is found at any angle and the same annotation-at-an-end rule
    # applies; the axis-aligned pass adds nothing it does not already catch.
    clean = _strip_leaders(mask, dark_m)
    if clean.sum() < 400:
        return {"error": "almost no geometry ink in that region after removing "
                         "dimension/witness lines — wrong view?"}

    # THE MODEL SUPPLIES THE CALIBRATION BOX. The first version auto-detected
    # the part as the largest ink blob and its box overshot the part into the
    # ordinate arrow stack — visible instantly on the overlay, and exactly the
    # arrowhead-debris coincidence that fooled the offline aspect check twice.
    # The model can see the view and an axis-aligned box around the part is the
    # easiest thing in the world to eyeball AND to verify when drawn back.
    if not part_box or len(part_box) != 4:
        return {"error": "part_box required: [x0,y0,x1,y1] fractions of this "
                         "region marking the part's envelope — the box the "
                         "printed overall dimensions span. It is drawn back on "
                         "the overlay so you can check it."}
    rw, rh = sub.shape[1], sub.shape[0]
    bx0, by0 = int(part_box[0] * rw), int(part_box[1] * rh)
    bx1, by1 = int(part_box[2] * rw) - 1, int(part_box[3] * rh) - 1
    w_px, h_px = bx1 - bx0 + 1, by1 - by0 + 1
    if w_px < 40 or h_px < 40:
        return {"error": f"part_box is {w_px}x{h_px} px — too small to be a view"}
    sx, sy = mm_wide / w_px, mm_tall / h_px

    aspect_err = abs((w_px / h_px) / (mm_wide / mm_tall) - 1)
    # Twelve, not six. The pure test traced 136 correctly but needed EIGHT
    # calls to get 94 boundary points, and turns are the scarce thing in this
    # harness — one run once spent 23 of 30 just looking. At twelve, one h-call
    # plus one v-call is a full outline trace.
    ats = list(at)[:12] if isinstance(at, (list, tuple)) else [at]

    # Draw the SAME ink the numbers came from. An overlay showing everything
    # while the crossings come from one layer invites the model to blame the
    # tool for missing strokes it was told to ignore. Black = measured, grey =
    # the rest of the view, for context only.
    g = np.where(clean, 0, np.where((sub >= DARK) & (sub < PAPER), 190, 255))
    im = Image.fromarray(g.astype(np.uint8)).convert("RGB")
    from PIL import ImageDraw
    d = ImageDraw.Draw(im)
    d.rectangle([bx0, by0, bx1, by1], outline=(0, 140, 255), width=2)

    out_lines = []
    for i, frac in enumerate(ats):
        label = chr(ord("A") + i)
        if scan == "h":
            r = int(by0 + frac * (h_px - 1))
            row = clean[max(r, 0), bx0:bx1 + 1]
            d.line([(bx0, r), (bx1, r)], fill=(220, 0, 0), width=2)
            runs = np.diff(np.concatenate(([0], row.view(np.int8), [0])))
            cross = [(a + b - 2) / 2 for a, b in
                     zip(np.where(runs == 1)[0], np.where(runs == -1)[0])]
            mm = [round(float(c) * sx, 1) for c in cross]
            for c in cross:
                d.line([(bx0 + c, r - 7), (bx0 + c, r + 7)], fill=(220, 0, 0), width=2)
            pos_mm = round(float(by1 - r) * sy, 1)      # image rows run down
            out_lines.append({"line": label, "scan": "h", "at_y_mm": pos_mm,
                              "outer_mm": [mm[0], mm[-1]] if mm else None,
                              "x_crossings_mm": mm})
        else:
            c = int(bx0 + frac * (w_px - 1))
            col = clean[by0:by1 + 1, c]
            d.line([(c, by0), (c, by1)], fill=(220, 0, 0), width=2)
            runs = np.diff(np.concatenate(([0], col.view(np.int8), [0])))
            cross = [(a + b - 2) / 2 for a, b in
                     zip(np.where(runs == 1)[0], np.where(runs == -1)[0])]
            mm = [round(float(h_px - 1 - c2) * sy, 1) for c2 in cross][::-1]
            for c2 in cross:
                d.line([(c - 7, by0 + c2), (c + 7, by0 + c2)], fill=(220, 0, 0), width=2)
            pos_mm = round(float(c - bx0) * sx, 1)
            out_lines.append({"line": label, "scan": "v", "at_x_mm": pos_mm,
                              "outer_mm": [mm[0], mm[-1]] if mm else None,
                              "y_crossings_mm": mm})

    # NO EDGE-FOLLOWING HERE ON PURPOSE.
    #
    # A nearest-crossing tracker lived here to survive the witness-line comb on
    # 136's right-hand profile. Once _strip_leaders removed the leaders the
    # comb was gone, and the tracker became the problem: seeded on the widest
    # span it drifts onto whichever interior rib or bore is nearest the previous
    # row, and the traced extent shrank from 0..787 to 43..765 — it started
    # measuring the inside of the part. Clean the input, delete the compensator.
    # outer_mm is the first and last crossing, and that is correct when the mask
    # holds only the part.


    # DOES THE MEASURED GEOMETRY ACTUALLY FILL THE BOX?
    #
    # The aspect check above catches a box of the wrong SHAPE. It cannot catch a
    # box of the right shape in the wrong PLACE, and that is the error actually
    # made in testing: a hand-drawn box passed aspect at 1.210 vs 1.198 while
    # sitting ~25 mm high, so every recovered position was offset by 25 mm and
    # nothing complained. A translated box silently corrupts every ordinate.
    #
    # The tool's own crossings settle it for free. If the box hugs the part, the
    # outermost crossings must reach both ends of the span. Falling short means
    # the box is bigger than the part or slid off it.
    span = mm_wide if scan == "h" else mm_tall
    got = [v for L in out_lines for v in (L.get("outer_mm") or [])]
    # A row whose span collapsed is the leader filter having eaten a real edge.
    # Silence here is what let a bad outline look finished; count them instead.
    thin = sum(1 for L in out_lines
               if L.get("outer_mm") and L["outer_mm"][1] - L["outer_mm"][0]
               < 0.05 * span)
    out = {"_image": _b64(im, out_px), "lines": out_lines,
           "measured_ink": used,
           "ink": {k: layers[k] for k in ("split_grey", "separation",
                                          "part_layer", "note")
                   if k in layers},
           "mm_per_px": [round(float(sx), 4), round(float(sy), 4)],
           "collapsed_lines": thin,
           "note": ("Blue = YOUR part_box, the calibration; positions are mm "
                    "from its bottom-left, like the sheet's ordinates. Black "
                    "ink is what was measured, grey is the rest of the view. "
                    "Each red line's crossings are where the measured ink "
                    "crosses it.\n\n"
                    "outer_mm IS NOT A VERIFIED SILHOUETTE. It is the first and "
                    "last crossing, nothing more. Seven ways of turning these "
                    "crossings into an outline have been tried on 136 and all "
                    "seven failed differently — raw extremes follow the witness "
                    "lines, a median despike misses a ladder that hits every "
                    "row, the largest connected component traces the witness "
                    "cage because witness lines start at part features, an edge "
                    "follower drifts onto interior ribs, and the leader filter "
                    "that finally cleaned the mask also deletes part edges that "
                    "run alongside dimension text. On 136 scanline F reports "
                    "the part ending at x=284 where it reaches about 700.\n\n"
                    "So READ THE PICTURE. Use the crossings you can see lying "
                    "on the part, ignore the ones you can see lying on a "
                    "witness line, and do not string outer_mm into a polygon "
                    "without checking every point against the image first.")}
    # TWO GUARDS THAT CAN DISAGREE, AND MUST NOT TRAP YOU.
    #
    # Aspect catches a box of the wrong shape; span catches one of the right
    # shape in the wrong place. On 136 no box satisfies both: filling the X
    # span forces the aspect to 1.158 against a printed 1.198. The drawn ink
    # and the dimensioned envelope are simply not the same rectangle, because
    # an overall callout is measured to a face, not to the outermost stroke of
    # the view.
    #
    # So these REPORT and rank themselves. A checker that cannot be satisfied
    # is worse than none: this repo's callout checker once marked 23 of 45
    # callouts unbound on a correct part and the model went and broke the part
    # to comply. Span wins ties because it is computed from the geometry the
    # tool actually measured, while aspect compares against a number whose
    # extent is assumed.
    notes = []
    if got:
        lo, hi = round(float(min(got)), 1), round(float(max(got)), 1)
        out["measured_span_mm"] = [lo, hi]
        slack = max(lo, span - hi)
        if slack > 0.02 * span:
            notes.append(
                f"SPAN: geometry covers {lo}..{hi} of a declared 0..{span} mm, "
                f"{slack:.0f} mm short — part_box is larger than the part or "
                f"slid off it, which offsets every position reported above. "
                f"Fix this one first; it is measured, not assumed.")
    if aspect_err > 0.02:
        notes.append(
            f"ASPECT: part_box is {w_px}x{h_px} px = {w_px/h_px:.3f}, but "
            f"{mm_wide}/{mm_tall} = {mm_wide/mm_tall:.3f}, {aspect_err*100:.0f}% "
            f"apart." + ("  Under 8% with SPAN satisfied this is usually the "
                         "overall dimension being measured to a face rather "
                         "than to the outermost stroke — accept it and move on."
                         if aspect_err <= 0.08 else
                         "  Over 8% is too much to be that: the box is on the "
                         "wrong view, clipping the part, or those are not this "
                         "view's envelope."))
    if notes:
        out["check"] = notes
    return out


# --------------------------------------------------------------------------
# the comparison the operator makes by eye
# --------------------------------------------------------------------------

AXES = {"top": (0, 1), "front": (0, 2), "right": (1, 2)}


def _as_solid(shape):
    """import_step / boolean results are often a ShapeList, not a Solid.

    When several shells exist, fuse them. Taking only max(volume) hid
    fixture 140's upper 37 mm — A-A project_diff was the bottom 98 mm
    of a 135 mm part.
    """
    if shape is None:
        return None

    def vol(s):
        try:
            return float(s.volume)
        except Exception:
            return 0.0

    def tessellable(s):
        return callable(getattr(s, "tessellate", None))

    sols = []
    try:
        sols = [s for s in list(shape.solids()) if tessellable(s)]
    except Exception:
        sols = []
    if not sols and tessellable(shape):
        return shape
    if not sols:
        try:
            sols = [s for s in list(shape) if tessellable(s)]
        except TypeError:
            return None
    if not sols:
        return None
    if len(sols) == 1:
        return sols[0]
    fused = sols[0]
    for s in sols[1:]:
        try:
            nxt = fused.fuse(s)
        except Exception:
            nxt = None
        if nxt is not None:
            fused = nxt
    if tessellable(fused):
        return fused
    try:
        more = [s for s in list(fused.solids()) if tessellable(s)]
        if more:
            return max(more, key=vol)
    except Exception:
        pass
    return max(sols, key=vol)


def part_silhouette(step_path, axis="top", n=600, z_lo_frac=0.0, z_hi_frac=1.0,
                    frame_lo=None, frame_span=None, shape=None):
    """Filled projection of the solid along a view axis, as a boolean mask.

    Tessellate and rasterise the triangles rather than rendering. A shaded
    render of a coarse mesh made planar faces look rippled once already and
    hours went into hunting lofts that did not exist.

    z_lo_frac/z_hi_frac clip along the view's UP axis as a fraction of bbox.
    Fixture 149's plan is the UPPER scalloped band; the lower cylinder is a
    full Ø150. Projecting the whole solid made a correct upper band look
    circular. Pass frame_lo/frame_span (the FULL solid's UV bbox) so a
    smaller top is not scaled up to the part_box.
    """
    from build123d import import_step
    a, b = AXES.get(axis, (0, 1))
    up = ({0, 1, 2} - {a, b}).pop()
    if shape is None:
        shape = import_step(str(step_path))
    shape = _as_solid(shape)
    if shape is None:
        return np.zeros((8, 8), dtype=bool), np.array([1.0, 1.0])
    if not (z_lo_frac <= 0.0 and z_hi_frac >= 1.0):
        bb = shape.bounding_box()
        loz = (bb.min.X, bb.min.Y, bb.min.Z)[up]
        hiz = (bb.max.X, bb.max.Y, bb.max.Z)[up]
        z0 = loz + float(z_lo_frac) * (hiz - loz)
        z1 = loz + float(z_hi_frac) * (hiz - loz)
        shape = _as_solid(_clip_along(shape, up, z0, z1))
        if shape is None:
            return np.zeros((8, 8), dtype=bool), np.array([1.0, 1.0])
    verts, tris = shape.tessellate(0.4)
    p = np.array([[v.X, v.Y, v.Z] for v in verts])[:, [a, b]]

    lo, hi = p.min(0), p.max(0)
    if frame_lo is not None:
        lo = np.asarray(frame_lo, dtype=float)
        span = np.maximum(np.asarray(frame_span, dtype=float), 1e-9)
        nxy = n
    else:
        span = np.maximum(hi - lo, 1e-9)
        nxy = n
    q = (p - lo) / span.max()
    q = np.round(q * (n - 1)).astype(np.int32)
    q[:, 0] = np.clip(q[:, 0], 0, n - 1)
    q[:, 1] = np.clip(q[:, 1], 0, n - 1)
    w = max(int(q[:, 0].max()) + 1, 2)
    h = max(int(q[:, 1].max()) + 1, 2)
    im = Image.new("1", (w, h), 0)
    from PIL import ImageDraw
    d = ImageDraw.Draw(im)
    for t in tris:
        d.polygon([tuple(q[i]) for i in t], fill=1)
    return np.flipud(np.asarray(im, dtype=bool)), span


def _raster_in_part_box(shape, axis, W, H, mm_wide, mm_tall, center_mm,
                        z_lo_frac=0.0, z_hi_frac=1.0):
    """Paint a view into the part_box at declared mm/px, origin at center_mm."""
    a, b = AXES.get(axis, (0, 1))
    up = ({0, 1, 2} - {a, b}).pop()
    shape = _as_solid(shape)
    if shape is None or mm_wide <= 0 or mm_tall <= 0 or W < 2 or H < 2:
        return np.zeros((H, W), dtype=bool)
    if not (z_lo_frac <= 0.0 and z_hi_frac >= 1.0):
        bb = shape.bounding_box()
        loz = (bb.min.X, bb.min.Y, bb.min.Z)[up]
        hiz = (bb.max.X, bb.max.Y, bb.max.Z)[up]
        z0 = loz + float(z_lo_frac) * (hiz - loz)
        z1 = loz + float(z_hi_frac) * (hiz - loz)
        shape = _as_solid(_clip_along(shape, up, z0, z1))
        if shape is None:
            return np.zeros((H, W), dtype=bool)
    verts, tris = shape.tessellate(0.4)
    p = np.array([[v.X, v.Y, v.Z] for v in verts])[:, [a, b]]
    sx, sy = W / float(mm_wide), H / float(mm_tall)
    xs = (p[:, 0] - center_mm[0]) * sx + (W / 2.0)
    ys = (H / 2.0) - (p[:, 1] - center_mm[1]) * sy
    q = np.stack([xs, ys], axis=1)
    im = Image.new("1", (W, H), 0)
    from PIL import ImageDraw
    d = ImageDraw.Draw(im)
    for t in tris:
        d.polygon([tuple(q[i]) for i in t], fill=1)
    return np.asarray(im, dtype=bool)


def _clip_along(shape, up, z0, z1):
    """Keep material between z0 and z1 along world axis 0/1/2."""
    from build123d import Box, Location
    bb = shape.bounding_box()
    cx = (bb.min.X + bb.max.X) / 2
    cy = (bb.min.Y + bb.max.Y) / 2
    cz = (bb.min.Z + bb.max.Z) / 2
    sx = (bb.max.X - bb.min.X) + 4
    sy = (bb.max.Y - bb.min.Y) + 4
    sz = (bb.max.Z - bb.min.Z) + 4
    mid = (z0 + z1) / 2
    thick = max(z1 - z0, 0.05) + 0.02
    if up == 2:
        cutter = Location((cx, cy, mid)) * Box(sx, sy, thick)
    elif up == 1:
        cutter = Location((cx, mid, cz)) * Box(sx, thick, sz)
    else:
        cutter = Location((mid, cy, cz)) * Box(thick, sy, sz)
    try:
        out = shape.intersect(cutter)
    except Exception:
        return None
    if out is None:
        return None
    return _as_solid(out)



def _rowspan_fill(mask):
    """Area between the first and last ink pixel of each row, over the bbox.

    Comparable between a filled silhouette and a drawing made of strokes, which
    a plain pixel count is not. A rectangle scores ~1.00 whatever its linework;
    136's three-lobe cover scores far less, and that gap is the entire defect.
    """
    rows = np.where(mask.any(1))[0]
    if not len(rows):
        return 0.0
    cols = np.where(mask.any(0))[0]
    w = cols.max() - cols.min() + 1
    tot = 0
    for r in rows:
        c = np.where(mask[r])[0]
        tot += c.max() - c.min() + 1
    return float(tot) / float(w * len(rows))


def depth_map(step_path=None, axis="top", n=520, out_px=1400, shape=None):
    """The part as a field of heights — a million needles pressed onto it.

    THE MISSING REPRESENTATION. Every tool here is either a 2D look at the
    drawing or a scalar about the solid. Nothing lets the model see WHERE its
    part is high and where it is low, so it has been writing build123d code and
    hoping, holding the whole shape in its head. Seven runs on 136 produced flat
    plates with a boss stuck on and nothing ever showed that back.

    A cast cover is 2.5D: for each (x, y) there is a top surface and a bottom
    surface, and the drawing's plan view says WHERE while its sections say HOW
    HIGH. Rendered as colour-mapped height the two become one picture that can
    be compared at a glance, which is what a silhouette comparison cannot do —
    a flat plate and a dished casting share a silhouette exactly.

    Returned as top and bottom together, because the underside is where a cast
    cover keeps its cavity and the top view alone shows none of it.
    """
    a, b = AXES.get(axis, (0, 1))
    up = ({0, 1, 2} - {a, b}).pop()
    # Accept a live shape, not only a path. Going through a STEP round trip is
    # how the wall measurement silently produced nothing on three of four test
    # parts: build123d raises "Failed to write STEP file" re-exporting an
    # imported solid, the same round-trip failure that once cost fixture 146 its
    # whole salvage. Nothing needs a file here.
    if shape is None:
        from build123d import import_step
        shape = import_step(str(step_path))
    verts, tris = shape.tessellate(0.35)
    p = np.array([[v.X, v.Y, v.Z] for v in verts])
    uv, h = p[:, [a, b]], p[:, up]

    lo, hi = uv.min(0), uv.max(0)
    span = max((hi - lo).max(), 1e-9)
    q = ((uv - lo) / span * (n - 1)).astype(np.int32)
    w, ht = int(q[:, 0].max()) + 1, int(q[:, 1].max()) + 1

    top = np.full((ht, w), -np.inf)
    bot = np.full((ht, w), np.inf)
    from PIL import ImageDraw
    for t in tris:
        idx = list(t)
        zs = h[idx]
        pts = [tuple(q[i]) for i in idx]
        m = Image.new("1", (w, ht), 0)
        ImageDraw.Draw(m).polygon(pts, fill=1)
        sel = np.asarray(m, dtype=bool)
        if not sel.any():
            continue
        np.maximum(top, np.where(sel, zs.max(), -np.inf), out=top)
        np.minimum(bot, np.where(sel, zs.min(), np.inf), out=bot)

    solid = np.isfinite(top) & np.isfinite(bot)
    if not solid.any():
        return {"error": "nothing to map"}
    zlo, zhi = float(h.min()), float(h.max())
    rng = max(zhi - zlo, 1e-9)

    def paint(field, invert):
        v = np.where(solid, (field - zlo) / rng, np.nan)
        if invert:
            v = 1.0 - v
        rgb = np.zeros(field.shape + (3,), np.uint8)
        rgb[..., 0] = np.nan_to_num(np.clip(v * 255, 0, 255))
        rgb[..., 1] = np.nan_to_num(np.clip((1 - abs(v - 0.5) * 2) * 255, 0, 255))
        rgb[..., 2] = np.nan_to_num(np.clip((1 - v) * 255, 0, 255))
        rgb[~solid] = 255
        return Image.fromarray(np.flipud(rgb))

    # WALL THICKNESS AS A THIRD FIELD.
    #
    # Top and underside separately still let a slab pass: cli136_depth answered
    # a flatness warning by stacking blocks, and its two maps looked structured
    # while the part was solid through. top-minus-bottom is the needle LENGTH at
    # every point, and on a 5 mm-wall casting almost all of it should read thin.
    thick = np.where(solid, top - bot, np.nan)
    tmax = float(np.nanmax(thick)) if solid.any() else 1.0

    def paint_thick():
        v = np.where(solid, thick / max(tmax, 1e-9), np.nan)
        rgb = np.zeros(thick.shape + (3,), np.uint8)
        rgb[..., 0] = np.nan_to_num(np.clip(v * 255, 0, 255))
        rgb[..., 1] = np.nan_to_num(np.clip((1 - abs(v - 0.5) * 2) * 255, 0, 255))
        rgb[..., 2] = np.nan_to_num(np.clip((1 - v) * 255, 0, 255))
        rgb[~solid] = 255
        return Image.fromarray(np.flipud(rgb))

    tiles = [("TOP  height of the upper surface", paint(top, False)),
             ("UNDERSIDE  depth of the cavity", paint(bot, True)),
             ("WALL  material thickness at each point", paint_thick())]
    pad, lh = 16, 26
    H = out_px // 2
    tiles = [(t, im.resize((int(im.width * H / im.height), H), Image.LANCZOS))
             for t, im in tiles]
    W = sum(t[1].width for t in tiles) + pad * 3
    out = Image.new("RGB", (W, H + lh + pad), (255, 255, 255))
    d = ImageDraw.Draw(out)
    x = pad
    for t, im in tiles:
        out.paste(im, (x, lh))
        d.text((x, 6), t, fill=(0, 0, 0))
        x += im.width + pad

    steps = np.unique(np.round(top[solid], 1))
    tv = thick[solid]
    med = float(np.median(tv))
    return {"_image": _b64(out, out_px),
            "z_min_mm": round(zlo, 2), "z_max_mm": round(zhi, 2),
            "distinct_top_heights": int(len(steps)),
            "wall_mm": {"median": round(med, 1),
                        "p10": round(float(np.percentile(tv, 10)), 1),
                        "p90": round(float(np.percentile(tv, 90)), 1)},
            "solid_through_pct": round(float((tv > 0.9 * rng).mean() * 100), 1),
            "note": (f"BLUE low, GREEN mid, RED high, white is outside the "
                     f"part. Z range {zlo:.1f} to {zhi:.1f} mm. "
                     f"LEFT is the top surface. MIDDLE is the underside, "
                     f"colours flipped so a deep cavity reads red. RIGHT is "
                     f"how much MATERIAL sits at each point — for a cast cover "
                     f"this should be thin and even nearly everywhere, red only "
                     f"at bosses and ribs. "
                     f"solid_through_pct is the share of the part that is solid "
                     f"for its full depth. A casting is near zero; a slab is "
                     f"near a hundred. One flat colour across the body means a "
                     f"flat extrusion however good the plan outline looks. "
                     f"Compare against the drawing's SECTION views: every step "
                     f"they draw should appear here as a colour band.")}


def arc_at(png, region, mm_wide, mm_tall, part_box, at_mm, window_mm=60,
           printed_radii=None, out_px=1100):
    """Point at a curve on the outline; get back the ARC that is actually there.

    THE GAP EVERY RUN FELL INTO. With the ink split, the binarised vision, the
    grid and the ruler all working, the best 136 run still defined its outline
    as thirty-four hand-typed points — (242,0), (437,0), (698,6) — none of them
    a printed callout, two of them outside the envelope it had just declared.
    Then it blanket-filleted every vertex and retried at 24, 16, 10 and 0 mm
    until the kernel stopped complaining. A polygon cannot be a shape made of
    arcs, and that is why the parts look nothing like the sheet.

    38 of 136's 94 callouts are radii. They land in the UNUSED list every run,
    because nothing connects "I can see this curve" to "this is R135 centred
    here". drawing.py has had a least-squares fit_circle since before any of
    this and the whole repo never called it once.

    Local on purpose. The model names a point on the curve and a window around
    it, so a witness line on the far side of the view cannot pull the fit — and
    when one does cross the window, rms says so instead of the number quietly
    being wrong. Returns the fitted centre and radius in mm, the residual, and
    the nearest printed radius, so the printed value can be adopted when it
    agrees and questioned when it does not.
    """
    from scipy import ndimage
    from cadai.drawing import fit_circle

    img = _load(png)
    x0, y0, x1, y1 = _region_px(img, region)
    sub = img[y0:y1, x0:x1]
    rh, rw = sub.shape
    if not part_box or len(part_box) != 4:
        return {"error": "part_box required, same as ruler/grid"}
    bx0, by0 = int(part_box[0] * rw), int(part_box[1] * rh)
    bx1, by1 = int(part_box[2] * rw) - 1, int(part_box[3] * rh) - 1
    sx, sy = mm_wide / max(bx1 - bx0 + 1, 1), mm_tall / max(by1 - by0 + 1, 1)

    lay = ink_layers(png, region)
    cut = lay.get("split_grey", DARK)
    if lay.get("part_layer") == "bolder":
        mask = (sub >= DARK) & (sub < cut)
    elif lay.get("part_layer") == "fainter":
        mask = (sub >= cut) & (sub < PAPER)
    else:
        mask = (sub >= DARK) & (sub < PAPER)
    mask = _strip_leaders(mask, sub < DARK)

    cx_px = bx0 + at_mm[0] / sx
    cy_px = by1 - at_mm[1] / sy
    rad = max(window_mm / max(sx, sy), 6)
    yy, xx = np.ogrid[:rh, :rw]
    win = ((xx - cx_px) ** 2 + (yy - cy_px) ** 2) <= rad ** 2
    sel = mask & win
    if sel.sum() < 12:
        return {"error": f"only {int(sel.sum())} ink pixels within {window_mm} mm "
                         f"of that point — is it on the outline?"}

    # keep the piece nearest the query, so a second edge inside the window does
    # not get averaged into the same circle
    # NEAREST piece was wrong: it latched onto single-pixel flecks and five of
    # six probes died with "too few points". Score on size AND proximity, so a
    # long edge two pixels away beats a speck touching the query.
    lab, n = ndimage.label(sel, structure=np.ones((3, 3)))
    if n > 1:
        best, bs = None, -1e18
        for k in range(1, n + 1):
            ys_, xs_ = np.where(lab == k)
            if len(ys_) < 8:
                continue
            d = float(np.sqrt(((xs_ - cx_px) ** 2 + (ys_ - cy_px) ** 2).min()))
            score = len(ys_) - 4.0 * d
            if score > bs:
                best, bs = k, score
        if best is not None:
            sel = lab == best
    ys_, xs_ = np.where(sel)
    pts = np.column_stack([(xs_ - bx0) * sx, (by1 - ys_) * sy])
    if len(pts) < 12:
        return {"error": "too few points after isolating the nearest edge"}

    fcx, fcy, r, rms = fit_circle(pts)
    out = {"centre_mm": [round(fcx, 2), round(fcy, 2)],
           "radius_mm": round(r, 2),
           "rms_mm": round(rms, 3),
           "points_used": int(len(pts)),
           "window_mm": window_mm}
    if printed_radii:
        near = min(printed_radii, key=lambda v: abs(v - r))
        out["nearest_printed_R"] = near
        out["off_by_mm"] = round(abs(near - r), 2)
    out["note"] = (
        "rms is the residual of the least-squares circle. Under about 1 mm the "
        "points really do lie on one arc and this radius is real. Several mm "
        "means the window spans a blend or a corner, or a witness line crossed "
        "it — shrink window_mm or move the point, do not use the number. When "
        "the fit agrees with a printed R, BUILD THE PRINTED ONE: the sheet is "
        "exact and the fit is a measurement. When it disagrees badly the "
        "printed radius belongs to a different feature.")
    return out


def compare(png, step_path, axis="top", region=None, out_px=1500):
    """The drawing's view and your part's outline, side by side in one image.

    This is the check the operator performs by eye, and the only one that has
    caught every wrong-shape part in this project. The harness had the renders
    and the drawing the whole time and never put them in the same frame — the
    drawing sits in message[0] and gets buried, and renders older than two are
    deleted to save cost, so the two halves were never on screen together.

    A filled silhouette goes on the right, not a shaded render: a 2D view is
    what the drawing shows, so a 2D projection is what compares to it. Shading a
    coarse mesh also made planar faces look rippled once already and sent hours
    into hunting lofts that did not exist.
    """
    img = _load(png)
    x0, y0, x1, y1 = _region_px(img, region)
    sub = img[y0:y1, x0:x1]
    if geometry_mask(sub).sum() < 200:
        return {"error": "almost no geometry ink in that region — is it the "
                         "right view? crop(layer='geometry') to find one."}

    g = np.where(sub < DARK, 255, sub)
    g = np.clip((g - 150) * (255.0 / (PAPER - 150)), 0, 255).astype(np.uint8)
    left = Image.fromarray(g).convert("RGB")

    pm, extent = part_silhouette(step_path, axis)
    right = Image.fromarray(np.where(pm, 40, 255).astype(np.uint8)).convert("RGB")

    h = max(left.height, right.height)
    left = left.resize((int(left.width * h / left.height), h), Image.LANCZOS)
    right = right.resize((int(right.width * h / right.height), h), Image.LANCZOS)
    out = Image.new("RGB", (left.width + right.width + 24, h), (255, 255, 255))
    out.paste(left, (0, 0))
    out.paste(right, (left.width + 24, 0))

    return {"_image": _b64(out, out_px),
            "axis": axis,
            "part_extent_mm": [round(float(v), 2) for v in extent],
            "part_fill": round(_rowspan_fill(pm), 3),
            "note": f"LEFT = the drawing at region {region or 'whole sheet'}, "
                    f"annotation removed. RIGHT = your part seen along {axis}. "
                    f"Same height, so compare SHAPE: outline, lobes, ears, "
                    f"notches, hole positions. part_fill is how much of its own "
                    f"bounding box your outline occupies — a plain block is "
                    f"1.00, and every scallop, waist and notch lowers it."}


def ink_probe(png, region, mm_wide, mm_tall, part_box, mode,
              centre=None, n_rays=72, r_window=None,
              scan=None, at_mm=None, expect=None):
    """Measure the ink itself, in millimetres: ray fans and scanline spans.

    Winning-combination item 3. This is the instrument the hand-built 139
    used to win (+0.515 over the harness): "R 62.57 (31 clean rays, sd
    0.05)" — a fan of rays from a centre, each returning where it first
    crosses a stroke, then statistics tight enough to accept or reject a
    number-to-feature binding. The harness's 139 read all 41 callouts and
    still bound them to the wrong features; a 0.05-sd ring measurement is
    what settles "which circle is the Ø125.1" without guessing.

    modes:
      rays  — fan of n_rays from `centre` [x_mm, y_mm]; per-ray first stroke
              hit in mm; stats over hits inside r_window [rmin, rmax] if
              given. Accept a binding when sd is small (the hand accepted
              ~0.2); reject otherwise.
      spans — ink intervals along one scanline: scan='h' at height at_mm, or
              scan='v' at x position at_mm. With `expect` = [predicted mm
              crossings], returns each prediction's nearest measured crossing
              and the error, sorted worst-first — 108's reprojection check.

    Same part_box contract as grid()/find_circles; mm origin is the
    part_box's bottom-left; two-axis calibration guard applies.
    """
    img = _load(png)
    x0, y0, x1, y1 = _region_px(img, region)
    sub = img[y0:y1, x0:x1]
    rh, rw = sub.shape
    bx0, by0, bx1, by1 = part_box
    px0, px1 = sorted((int(bx0 * rw), int(bx1 * rw)))
    py0, py1 = sorted((int(by0 * rh), int(by1 * rh)))
    bw, bh = px1 - px0, py1 - py0
    if bw < 20 or bh < 20:
        return {"error": "part_box too small"}
    mmx, mmy = mm_wide / bw, mm_tall / bh
    if abs(mmx - mmy) / max(mmx, mmy) > 0.05:
        # AN ERROR WITH NO REPAIR PATH GETS RETRIED VERBATIM. A run on 139
        # sent this call twice, byte identical, because the message said what
        # was wrong and nothing about how to fix it. Hand back both scales and
        # what the box would have to measure for each to be right, so the next
        # call can move the box instead of guessing.
        return {"error": f"calibration disagrees "
                         f"{abs(mmx-mmy)/max(mmx,mmy)*100:.1f}% between axes: "
                         f"{mmx:.4f} mm/px across vs {mmy:.4f} mm/px down.",
                "you_declared": {"mm_wide": mm_wide, "mm_tall": mm_tall},
                "box_is_px": {"w": bw, "h": bh},
                "if_width_is_right": f"box spans {bw*mmx:.1f} x {bh*mmx:.1f} mm, "
                                     f"so mm_tall should be ~{bh*mmx:.1f}, "
                                     f"not {mm_tall}",
                "if_height_is_right": f"box spans {bw*mmy:.1f} x {bh*mmy:.1f} mm, "
                                      f"so mm_wide should be ~{bw*mmy:.1f}, "
                                      f"not {mm_wide}",
                "fix": ("Either the corners are not on the feature you named, "
                        "or the two printed dimensions belong to different "
                        "features. Re-place part_box on one feature whose "
                        "width AND height are both printed, or see_drawing "
                        "that region to check what it contains before "
                        "probing again.")}
    mm_per_px = (mmx + mmy) / 2.0

    dark = sub < DARK
    ink = ((sub >= DARK) & (sub < PAPER)) | dark
    # Crop first. Stripping the whole view lets title-block ink sit 15 px
    # from a plate corner and condemn the OD (119: three of four edges
    # gone, outer_excess 0.63 while red sat on the printed 32×29.5).
    dark = dark[py0:py1, px0:px1]
    ink = ink[py0:py1, px0:px1]
    if dark.any():
        ink = _strip_lines(ink, dark)
        ink = _strip_leaders(ink, dark,
                             minlen=max(45, int(0.20 * max(ink.shape))))
    H, W = ink.shape

    def to_px(xm, ym):                      # mm (y up) -> ink array (row down)
        return xm / mm_per_px, H - ym / mm_per_px

    if mode == "rays":
        if not centre:
            return {"error": "rays mode needs centre=[x_mm, y_mm]"}
        cx, cy = to_px(*centre)
        rmax_px = min(W, H)
        hits = []
        for k in range(int(n_rays)):
            th = 2 * np.pi * k / n_rays
            dx, dy = np.cos(th), -np.sin(th)
            r, hit = 2.0, None
            while r < rmax_px:
                xi, yi = int(cx + dx * r), int(cy + dy * r)
                if not (0 <= xi < W and 0 <= yi < H):
                    break
                if ink[yi, xi]:
                    # stroke centre: advance to the middle of the ink run
                    r2 = r
                    while r2 < rmax_px:
                        x2, y2 = int(cx + dx * r2), int(cy + dy * r2)
                        if not (0 <= x2 < W and 0 <= y2 < H) or not ink[y2, x2]:
                            break
                        r2 += 0.5
                    hit = (r + r2) / 2 * mm_per_px
                    break
                r += 0.5
            hits.append(round(hit, 3) if hit is not None else None)
        got = [h for h in hits if h is not None]
        if r_window:
            got = [h for h in got if r_window[0] <= h <= r_window[1]]
        stats = {}
        if got:
            arr = np.array(got)
            stats = {"n": len(got), "mean_mm": round(float(arr.mean()), 3),
                     "sd_mm": round(float(arr.std()), 3),
                     "min_mm": round(float(arr.min()), 3),
                     "max_mm": round(float(arr.max()), 3)}
        return {"mode": "rays", "centre_mm": centre,
                "mm_per_px": round(mm_per_px, 5),
                "hits_mm": hits, "fit": stats,
                "note": ("First-stroke hit per ray, stroke-centred. A tight "
                         "sd (~0.2mm) over many rays is an ACCEPTED binding; "
                         "a loose one means the fan is crossing more than "
                         "one feature — narrow r_window or move the centre.")}

    if mode == "spans":
        if scan not in ("h", "v") or at_mm is None:
            return {"error": "spans mode needs scan='h'|'v' and at_mm"}
        if scan == "h":
            row = int(H - at_mm / mm_per_px)
            if not (0 <= row < H):
                return {"error": f"at_mm {at_mm} outside the part_box"}
            line = ink[row]
        else:
            col = int(at_mm / mm_per_px)
            if not (0 <= col < W):
                return {"error": f"at_mm {at_mm} outside the part_box"}
            line = ink[:, col][::-1]        # bottom-up so mm increase
        d = np.diff(np.concatenate(([0], line.view(np.int8), [0])))
        starts, ends = np.where(d == 1)[0], np.where(d == -1)[0]
        spans = [[round(s * mm_per_px, 2), round(e * mm_per_px, 2)]
                 for s, e in zip(starts, ends)]
        centres = [round((s + e) / 2, 2) for s, e in spans]
        out = {"mode": "spans", "scan": scan, "at_mm": at_mm,
               "mm_per_px": round(mm_per_px, 5),
               "ink_spans_mm": spans, "stroke_centres_mm": centres}
        if expect:
            deltas = []
            for p in expect:
                if centres:
                    nearest = min(centres, key=lambda c: abs(c - p))
                    deltas.append({"expected": p, "nearest": nearest,
                                   "error_mm": round(abs(nearest - p), 2)})
                else:
                    deltas.append({"expected": p, "nearest": None,
                                   "error_mm": None})
            deltas.sort(key=lambda d2: -(d2["error_mm"] or 1e9))
            out["expect_check"] = deltas
            out["note"] = ("expect_check is sorted worst-first. An error "
                          ">0.5mm means the predicted feature is NOT where "
                          "the sheet draws it — rebind before building.")
        return out

    if mode == "circles":
        return _probe_circles(ink, mm_per_px, H,
                              min_dia_mm=(r_window or [1.0, 400.0])[0],
                              max_dia_mm=(r_window or [1.0, 400.0])[1],
                              about=centre, n_rays=int(n_rays))

    return {"error": f"unknown mode {mode!r}; "
                     f"use 'rays', 'spans' or 'circles'"}


def _fit_circle(xs, ys):
    """Algebraic (Kasa) circle fit. Returns (cx, cy, r, rms) or None.

    Least squares on x^2+y^2 + Dx + Ey + F = 0, which is linear in D,E,F.
    Biased towards large arcs when the points cover only a short one, which
    is exactly why the rms comes back with it: a fit whose residual is not
    small is a fit the caller must refuse, not round.
    """
    import numpy as np
    xs, ys = np.asarray(xs, float), np.asarray(ys, float)
    if len(xs) < 5:
        return None
    A = np.column_stack([xs, ys, np.ones_like(xs)])
    b = -(xs ** 2 + ys ** 2)
    try:
        d, e, f = np.linalg.lstsq(A, b, rcond=None)[0]
    except Exception:
        return None
    cx, cy = -d / 2, -e / 2
    v = cx ** 2 + cy ** 2 - f
    if v <= 0:
        return None
    r = float(np.sqrt(v))
    rms = float(np.sqrt(np.mean((np.hypot(xs - cx, ys - cy) - r) ** 2)))
    return float(cx), float(cy), r, rms


def _probe_circles(ink, mm_per_px, H, min_dia_mm, max_dia_mm, about, n_rays,
                   max_rms_mm=0.5, min_coverage=0.45):
    """Circles in millimetres, with the POLAR form about a datum.

    Why polar, when find_circles already returns centres. Drawings do not
    dimension a hole pattern in x and y — they print a bolt-circle diameter
    and an angle, or a radius-and-angle pair off the main bore, and a run
    holding only cartesian centres has to invert that in its head and usually
    picks the wrong hypothesis. Returned as radius-and-angle, the printed
    number is either there within half a millimetre or it is not.

    Three stages, because the first two alone lie:

    1. Hough finds candidates. Its centre is quantised to the accumulator grid
       and its radius to whole pixels, and it happily reports several rings
       around one real circle.
    2. Each candidate is REFITTED by angular bin. The ink in an annulus is
       binned by angle and each bin contributes the MEAN radius of its ink —
       the stroke's centre, not its leading edge. Fitting raw annulus pixels
       instead biases every radius inward by half a stroke: measured 19.50 mm
       on a drawn R20 at 5 px/mm with a 3 px pen, which is a 0.5 mm error on
       a tool that exists to settle 0.5 mm questions.
    3. Anything with a residual worse than max_rms_mm, or covering less than
       min_coverage of its own circumference, is DROPPED rather than reported.
       A fit with rms 2.7 mm is strokes that happen to lie near a circle, and
       an earlier version let one of those become the polar datum — every
       angle in the result was then measured from a point that is not on the
       part. Rejects are counted in the reply so a caller who finds nothing
       can see whether the sheet had no circles or the probe refused them all.
    """
    import numpy as np
    try:
        import cv2
    except ImportError:
        return {"error": "circles mode needs opencv (cv2), which is not "
                         "installed in this environment"}

    img = (~ink).astype(np.uint8) * 255      # ink dark on white, as Hough wants
    rmin = max(2, int(0.5 * min_dia_mm / mm_per_px))
    rmax = max(rmin + 2, int(0.5 * max_dia_mm / mm_per_px))
    found = cv2.HoughCircles(img, cv2.HOUGH_GRADIENT, dp=1,
                             minDist=max(4, rmin),
                             param1=100, param2=18,
                             minRadius=rmin, maxRadius=rmax)
    if found is None:
        return {"mode": "circles", "circles": [], "patterns": [],
                "mm_per_px": round(mm_per_px, 5),
                "note": "no circles detected; widen r_window or check the region"}

    ys, xs = np.nonzero(ink)
    nbins = max(24, int(n_rays))
    out, rejected = [], 0
    for cx, cy, r in found[0]:
        fit = _refit_ring(xs, ys, cx, cy, r, nbins)
        if fit is None:
            rejected += 1
            continue
        fx, fy, fr, rms, cover = fit
        if (rms * mm_per_px > max_rms_mm or cover < min_coverage
                or not (rmin * 0.7 <= fr <= rmax * 1.4)):
            rejected += 1
            continue
        out.append({"x_mm": round(fx * mm_per_px, 3),
                    "y_mm": round((H - fy) * mm_per_px, 3),
                    "r_mm": round(fr * mm_per_px, 3),
                    "d_mm": round(2 * fr * mm_per_px, 3),
                    "fit_rms_mm": round(rms * mm_per_px, 3),
                    "coverage": round(cover, 2)})

    # Hough returns near-duplicates of one ring; after the refit they collapse
    # onto each other, so merge anything inside a stroke width and keep the
    # best-supported. Tolerance in mm, not pixels — a sheet at 3 px/mm and one
    # at 12 px/mm should merge the same drawing the same way.
    merged = []
    for c in sorted(out, key=lambda c: (c["fit_rms_mm"], -c["coverage"])):
        if any(abs(c["x_mm"] - m["x_mm"]) < 0.5
               and abs(c["y_mm"] - m["y_mm"]) < 0.5
               and abs(c["r_mm"] - m["r_mm"]) < 0.5 for m in merged):
            continue
        merged.append(c)

    if not merged:
        return {"mode": "circles", "circles": [], "patterns": [],
                "mm_per_px": round(mm_per_px, 5), "rejected": rejected,
                "note": (f"{rejected} candidate(s) found, none survived the "
                         f"ink refit (rms > {max_rms_mm} mm or coverage < "
                         f"{min_coverage}). Either the region holds no full "
                         f"circles or the calibration is wrong.")}

    # DATUM: the caller's point, else the biggest SURVIVING circle — the main
    # bore is what a stacked or angled dimension is almost always measured
    # from. Only fitted circles can be the datum; a rejected one used to be
    # eligible and put every angle in the reply out by degrees.
    if about and len(about) == 2:
        dx, dy = float(about[0]), float(about[1])
        datum = "caller-supplied"
    else:
        big = max(merged, key=lambda c: c["r_mm"])
        dx, dy = big["x_mm"], big["y_mm"]
        datum = f"largest fitted circle, r={big['r_mm']} mm"

    for c in merged:
        ox, oy = c["x_mm"] - dx, c["y_mm"] - dy
        c["radial_mm"] = round(float(np.hypot(ox, oy)), 3)
        # Clockwise from 12 o'clock, the convention drawings print angles in.
        c["angle_deg"] = round(float(np.degrees(np.arctan2(ox, oy)) % 360), 2)
    merged.sort(key=lambda c: (-c["r_mm"], c["angle_deg"]))

    # Equal radii at equal spacing IS a bolt circle, and saying so turns a
    # list of holes into the one number the drawing actually prints. Grouped
    # on radial distance AND hole size, or a boss and a bolt hole at the same
    # radius merge into a pattern that does not exist.
    rings = {}
    for c in merged:
        if c["radial_mm"] < 0.5:
            continue
        rings.setdefault((round(c["radial_mm"], 1), round(c["d_mm"], 1)),
                         []).append(c)
    patterns = [{"bolt_circle_dia_mm": round(2 * k[0], 2), "holes": len(v),
                 "hole_dia_mm": round(sum(h["d_mm"] for h in v) / len(v), 3),
                 "angles_deg": sorted(h["angle_deg"] for h in v)}
                for k, v in sorted(rings.items()) if len(v) >= 2]

    # SAY WHEN THE LIST IS TRUNCATED. Returning a silently capped list made
    # four different sheets all report exactly 40 circles — including one with
    # five holes — which reads as a census and is not one. Anything counting
    # features off this must see the cap.
    CAP = 40
    truncated = len(merged) > CAP
    return {"mode": "circles", "mm_per_px": round(mm_per_px, 5),
            "datum_mm": [round(dx, 3), round(dy, 3)], "datum": datum,
            "circles": merged[:CAP], "patterns": patterns,
            "n_found": len(merged), "truncated": truncated,
            "rejected": rejected,
            "note": (("LIST TRUNCATED at %d of %d — this is NOT a census; "
                      "narrow the region or r_window before counting. " % (CAP, len(merged))
                      if truncated else "")
                     + "x_mm/y_mm are from the part_box's bottom-left; "
                     "radial_mm/angle_deg are about the datum, angle "
                     "clockwise from 12 o'clock — the form stacked and "
                     "angled callouts are printed in. Everything listed "
                     "already passed the residual and coverage filters; "
                     "fit_rms_mm is still worth reading, and a binding is "
                     "only accepted when it matches a PRINTED dimension "
                     "within 0.5mm.")}


def _refit_ring(xs, ys, cx, cy, r, nbins, passes=2):
    """Refit one Hough candidate against the ink. (cx, cy, r, rms, coverage).

    Angular binning, and per bin the ink is grouped into radial RUNS — one run
    is one pen stroke crossed at that angle — and the run nearest the current
    radius estimate wins, contributing its mean radius. Two things fall out of
    that, and both are needed:

      centring   a run's mean is the stroke's middle. Fitting raw annulus
                 pixels instead biases every radius inward by half a stroke:
                 19.50 mm measured on a drawn R20 at 5 px/mm with a 3 px pen,
                 a 0.5 mm error on a tool built to settle 0.5 mm questions.

      isolation  a bolt circle sits inside the annulus of its own bore. A
                 plain mean over the annulus mixes the two and the bore's
                 residual explodes past any sane threshold — measured: the
                 R20 bore of a 4-hole Ø50 pattern was rejected outright, and
                 the polar datum fell through to a Ø7.6 hole, which put every
                 angle in the reply out by 45 degrees. Picking the nearest run
                 per bin reads the ring the candidate is actually on.

    Two passes, because the first is centred on Hough's quantised guess and
    the second on a real fit.
    """
    import numpy as np
    est = float(r)
    ecx, ecy = float(cx), float(cy)
    out = None
    for _ in range(max(1, passes)):
        d = np.hypot(xs - ecx, ys - ecy)
        keep = (d > 0.6 * est) & (d < 1.4 * est)
        if keep.sum() < nbins // 3:
            return None
        px, py, pd = xs[keep], ys[keep], d[keep]
        th = np.arctan2(py - ecy, px - ecx)
        idx = ((th + np.pi) / (2 * np.pi) * nbins).astype(int) % nbins

        order = np.lexsort((pd, idx))
        idx, pd = idx[order], pd[order]
        # Split into (bin, radial run); a gap wider than a pen stroke starts a
        # new run. 2.5 px covers the 3 px strokes these sheets are drawn with
        # without merging a ring and a neighbouring feature.
        brk = np.nonzero((np.diff(idx) != 0) | (np.diff(pd) > 2.5))[0] + 1
        angs, rads = [], []
        for grp in np.split(np.arange(len(pd)), brk):
            if grp.size == 0:
                continue
            m = float(pd[grp].mean())
            b = int(idx[grp[0]])
            if angs and angs[-1] == b:
                # keep whichever run in this bin is nearer the estimate
                if abs(m - est) < abs(rads[-1] - est):
                    rads[-1] = m
                continue
            angs.append(b)
            rads.append(m)
        if len(angs) < 5:
            return None
        ang = (np.asarray(angs) + 0.5) / nbins * 2 * np.pi - np.pi
        rad = np.asarray(rads)
        fit = _fit_circle(ecx + rad * np.cos(ang), ecy + rad * np.sin(ang))
        if fit is None:
            return None
        fx, fy, fr, rms = fit
        out = (fx, fy, fr, rms, len(angs) / float(nbins))
        ecx, ecy, est = fx, fy, fr
    return out


def _hatch_pitch(fam, peak_deg, dedupe_px=3.0):
    """Distinct stroke positions along the hatch normal, and their pitch.

    HoughLinesP returns several segments for one drawn stroke, so the raw gaps
    between projections are dominated by 1-2 px duplicates: a title block read
    as hatching at a "pitch" of 2.23 px on every sheet tried, because the
    spacing being measured was Hough's own jitter rather than the drawing's.
    Cluster the projections first, then measure between clusters.

    Returns (positions, median_pitch) or (None, None) when there are too few
    distinct strokes to call it a family.
    """
    perp = np.radians(peak_deg + 90.0)
    proj = sorted((a + c) / 2 * np.cos(perp) + (b + d) / 2 * np.sin(perp)
                  for _, a, b, c, d in fam)
    pos = []
    for v in proj:
        if not pos or v - pos[-1] > dedupe_px:
            pos.append(v)
    if len(pos) < 3:
        return None, None
    gaps = [j - i for i, j in zip(pos, pos[1:])]
    return pos, float(np.median(gaps))


def _scan_hatch_subimg(sub, box, W, H, min_strokes=4, tol_deg=5.0):
    """One tile's worth of hatch detection. Returns metadata or None."""
    try:
        import cv2
    except ImportError:
        return None
    ink = (sub < PAPER).astype(np.uint8) * 255
    if ink.sum() == 0:
        return None
    minlen = max(8, int(0.05 * max(sub.shape)))
    lines = cv2.HoughLinesP(ink, 1, np.pi / 720,
                            threshold=max(10, minlen // 2),
                            minLineLength=minlen, maxLineGap=2)
    if lines is None:
        return None
    segs = []
    for seg in lines.reshape(-1, 4):
        a, b, cc, d = (int(v) for v in seg)
        ang = float(np.degrees(np.arctan2(d - b, cc - a)) % 180.0)
        if 15 < ang < 75 or 105 < ang < 165:
            segs.append((ang, a, b, cc, d))
    if len(segs) < min_strokes:
        return None
    hist, edges = np.histogram([q[0] for q in segs], bins=36, range=(0, 180))
    k = int(hist.argmax())
    peak = float((edges[k] + edges[k + 1]) / 2)
    fam = [q for q in segs
           if abs(((q[0] - peak + 90) % 180) - 90) <= tol_deg]
    if len(fam) < min_strokes:
        return None
    pos, med = _hatch_pitch(fam, peak)
    if pos is None or med is None or med < 5.0:
        return None
    gaps = [j - i for i, j in zip(pos, pos[1:])]
    if len(gaps) < min_strokes - 1:
        return None
    regular = sum(1 for g in gaps if abs(g - med) <= 0.35 * med)
    if regular / len(gaps) < 0.6:
        return None
    lens = sorted(float(np.hypot(cc - a, d - b)) for _, a, b, cc, d in fam)
    med_len = lens[len(lens) // 2]
    if med_len < 2.5 * med:
        return None
    x0, y0, x1, y1 = box
    return {"angle_deg": round(peak, 1), "strokes": len(pos),
            "spacing_px": round(med, 2), "stroke_len_px": round(med_len, 1),
            "region": [round(x0 / W, 3), round(y0 / H, 3),
                       round(x1 / W, 3), round(y1 / H, 3)]}


def _aspect_probe_section(png, region, mm_wide=160.0):
    """Try section_hatch with aspect-matched placeholder calibration."""
    img = _load(png)
    x0, y0, x1, y1 = _region_px(img, region)
    asp = (x1 - x0) / max(y1 - y0, 1)
    mm_tall = mm_wide / asp
    out = section_hatch(png, region, mm_wide, mm_tall, [0, 0, 1, 1])
    if not out.get("hatched_regions"):
        return None
    return {"mm_wide": mm_wide, "mm_tall": round(mm_tall, 2),
            "part_box": [0, 0, 1, 1],
            "total_hatched_mm2": out.get("total_hatched_mm2")}


def _refine_section_region(png, parent, meta, steps=5, min_area=50.0):
    """Grid-search inside a coarse hatch hit for a tight section view."""
    px0, py0, px1, py1 = parent
    best = None
    img = _load(png)
    for si in range(steps):
        for sj in range(steps):
            for wi in (2, 3):
                for hj in (2, 3):
                    if si + wi > steps or sj + hj > steps:
                        continue
                    reg = [round(px0 + (px1 - px0) * si / steps, 3),
                           round(py0 + (py1 - py0) * sj / steps, 3),
                           round(px0 + (px1 - px0) * (si + wi) / steps, 3),
                           round(py0 + (py1 - py0) * (sj + hj) / steps, 3)]
                    x0, y0, x1, y1 = _region_px(img, reg)
                    if x1 - x0 < 30 or y1 - y0 < 30:
                        continue
                    probe = _aspect_probe_section(png, reg)
                    if not probe or probe["total_hatched_mm2"] < min_area:
                        continue
                    score = (reg[1], -probe["total_hatched_mm2"])
                    if best is None or score < best[0]:
                        best = (score, reg, probe)
    if best is None:
        return None
    _, reg, probe = best
    return {**meta, "region": reg, "probe": probe}


def probe_section_views(png, tiles=6, min_strokes=4, tol_deg=5.0):
    """find_section_views plus validation and refinement.

    Single-tile detection false-positives on sloped part edges (fixture 133:
    the splayed arms read as hatching at the same angle as SECTION B-B). Confirm
    each coarse hit by running section_hatch on sub-regions inside it, and
    prefer the uppermost validated view — section cuts are drawn above the plan
    on most sheets, not through the part centre.
    """
    try:
        import cv2  # noqa: F401 — section_hatch needs it too
    except ImportError:
        return []
    img = _load(png)
    H, W = img.shape
    th, tw = H // tiles, W // tiles
    raw = []
    for r in range(tiles):
        for c in range(tiles):
            y0, y1 = r * th, (r + 1) * th if r < tiles - 1 else H
            x0, x1 = c * tw, (c + 1) * tw if c < tiles - 1 else W
            hit = _scan_hatch_subimg(img[y0:y1, x0:x1], (x0, y0, x1, y1),
                                     W, H, min_strokes, tol_deg)
            if hit:
                hit["tile"] = (r, c)
                raw.append(hit)
    for r in range(tiles - 1):
        for c in range(tiles - 1):
            y0, y1 = r * th, (r + 2) * th if r + 2 < tiles else H
            x0, x1 = c * tw, (c + 2) * tw if c + 2 < tiles else W
            hit = _scan_hatch_subimg(img[y0:y1, x0:x1], (x0, y0, x1, y1),
                                     W, H, min_strokes, tol_deg)
            if hit:
                hit["tile"] = (r, c)
                raw.append(hit)
    if not raw:
        return []
    merged = []
    for h in raw:
        for o in merged:
            if (abs(h["tile"][0] - o["tile"][0]) <= 1
                    and abs(h["tile"][1] - o["tile"][1]) <= 1
                    and abs(h["angle_deg"] - o["angle_deg"]) <= 2 * tol_deg):
                rx0, ry0, rx1, ry1 = o["region"]
                hx0, hy0, hx1, hy1 = h["region"]
                o["region"] = [min(rx0, hx0), min(ry0, hy0),
                               max(rx1, hx1), max(ry1, hy1)]
                o["strokes"] += h["strokes"]
                break
        else:
            merged.append(dict(h))
    for o in merged:
        o.pop("tile", None)
    validated = []
    seen = set()
    for h in merged:
        reg = h["region"]
        probe = _aspect_probe_section(png, reg)
        if probe:
            key = tuple(round(q, 2) for q in reg)
            if key not in seen:
                seen.add(key)
                validated.append({**h, "probe": probe})
            continue
        refined = _refine_section_region(png, reg, h)
        if refined:
            key = tuple(round(q, 2) for q in refined["region"])
            if key not in seen:
                seen.add(key)
                validated.append(refined)
    validated.sort(key=lambda v: (v["region"][1], -v["probe"]["total_hatched_mm2"]))
    return validated


def find_section_views(png, tiles=6, min_strokes=4, tol_deg=5.0):
    """Where the sheet carries SECTION HATCHING, without being told.

    The section and structure gates were both opt-in: they fire on evidence
    the run volunteers, so a run that simply never measures its section walks
    past both. One did — 50 tool calls, nine builds, no section_hatch call,
    no banked checks, and an export 79% over volume with zero blocks.

    The drawing does not need the run's cooperation to be read. Tile the
    sheet, look for a family of evenly spaced parallel diagonal strokes in
    each tile — the same angle-plus-constant-pitch test section_hatch uses,
    since angle alone matches any part with a sloped edge — and merge the
    tiles that have one. Returns [{region, angle_deg, strokes, spacing_px}]
    in sheet fractions, ready to hand back as "there is a section view here;
    measure it".

    Cheap: one Hough pass per tile on ink already in memory, no rendering.
    """
    try:
        import cv2
    except ImportError:
        return []
    img = _load(png)
    H, W = img.shape
    th, tw = H // tiles, W // tiles
    hits = []
    for r in range(tiles):
        for c in range(tiles):
            y0, y1 = r * th, (r + 1) * th if r < tiles - 1 else H
            x0, x1 = c * tw, (c + 1) * tw if c < tiles - 1 else W
            hit = _scan_hatch_subimg(img[y0:y1, x0:x1], (x0, y0, x1, y1),
                                     W, H, min_strokes, tol_deg)
            if hit:
                hit["tile"] = (r, c)
                hits.append(hit)
    if not hits:
        return []
    # Merge tiles that touch: one section view usually spans several.
    out = []
    for h in hits:
        for o in out:
            if (abs(h["tile"][0] - o["tile"][0]) <= 1
                    and abs(h["tile"][1] - o["tile"][1]) <= 1
                    and abs(h["angle_deg"] - o["angle_deg"]) <= 2 * tol_deg):
                rx0, ry0, rx1, ry1 = o["region"]
                hx0, hy0, hx1, hy1 = h["region"]
                o["region"] = [min(rx0, hx0), min(ry0, hy0),
                               max(rx1, hx1), max(ry1, hy1)]
                o["strokes"] += h["strokes"]
                o["tile"] = h["tile"]
                break
        else:
            out.append(dict(h))
    for o in out:
        o.pop("tile", None)
    out.sort(key=lambda o: -o["strokes"])
    return out


def section_hatch(png, region, mm_wide, mm_tall, part_box,
                  expect_mm2=None, tol_deg=5.0, min_strokes=3):
    """READ A SECTION VIEW: where the cutting plane found MATERIAL, in mm2.

    The instrument for the defect nothing else catches. Every other check —
    envelope, hole census, silhouette, the run's own banked structure rows —
    is satisfied by a solid block that should have been a shell, because they
    all describe the OUTSIDE. A section view is the drawing telling you what
    is inside, and it is the only external anchor for that: a run whose
    structure predictions come from its own reading of the outline will build
    them consistently and pass its own checks while being wrong.

    Measured on fixture 133, twice: the envelope came out right to 0.3 mm and
    the part was 55% over volume, one lump spanning the whole body, because
    the interior channel was never cut. SECTION B-B on that sheet hatches a
    band about 12 mm deep and nothing else. That band is the answer.

    HOW HATCHING IS FOUND. Section hatching is a family of evenly spaced
    parallel strokes at a diagonal — 45 degrees by convention, but any
    consistent angle. Part edges and dimension lines are overwhelmingly
    horizontal or vertical, so the dominant DIAGONAL family is the hatch, and
    requiring several parallel strokes rejects the occasional chamfer or
    leader that happens to slant. On 133 the family is six strokes at 135.0
    degrees against 36 vertical and 26 horizontal segments elsewhere.

    Returns each hatched region with its area in mm2 and its position, plus —
    when `expect_mm2` is given — the comparison against what you predicted
    your solid's section would be. Predicting 1774 and measuring 3387 is
    information; measuring 3387 with nothing predicted is a number.
    """
    try:
        import cv2
    except ImportError:
        return {"error": "section_hatch needs opencv (cv2)"}
    img = _load(png)
    x0, y0, x1, y1 = _region_px(img, region)
    sub = img[y0:y1, x0:x1]
    rh, rw = sub.shape
    bx0, by0, bx1, by1 = part_box
    px0, px1 = sorted((int(bx0 * rw), int(bx1 * rw)))
    py0, py1 = sorted((int(by0 * rh), int(by1 * rh)))
    bw, bh = px1 - px0, py1 - py0
    if bw < 20 or bh < 20:
        return {"error": "part_box too small"}
    mmx, mmy = mm_wide / bw, mm_tall / bh
    if abs(mmx - mmy) / max(mmx, mmy) > 0.05:
        return {"error": f"calibration disagrees {abs(mmx-mmy)/max(mmx,mmy)*100:.1f}%"
                         f" between axes ({mmx:.4f} vs {mmy:.4f} mm/px); "
                         f"re-place part_box on a feature whose width AND "
                         f"height are both printed"}
    mm_per_px = (mmx + mmy) / 2.0

    ink = (sub < PAPER).astype(np.uint8) * 255
    minlen = max(10, int(0.02 * max(rh, rw)))
    lines = cv2.HoughLinesP(ink, 1, np.pi / 720, threshold=max(12, minlen // 2),
                            minLineLength=minlen, maxLineGap=2)
    if lines is None:
        return {"hatched_regions": [], "note": "no line segments in this region"}

    segs = []
    for seg in lines.reshape(-1, 4):
        a, b, c, d = (int(v) for v in seg)
        ang = float(np.degrees(np.arctan2(d - b, c - a)) % 180.0)
        segs.append((ang, a, b, c, d))
    # Axis-aligned ink is the part outline and the dimension web; hatching is
    # the diagonal family. 15 degrees of slack each side keeps a slightly
    # rotated view without admitting the verticals.
    diag = [s for s in segs if 15 < s[0] < 75 or 105 < s[0] < 165]
    if len(diag) < min_strokes:
        return {"hatched_regions": [], "n_segments": len(segs),
                "note": ("no diagonal stroke family here — this region is "
                         "probably a plan or elevation view, not a section")}
    hist, edges = np.histogram([s[0] for s in diag], bins=36, range=(0, 180))
    k = int(hist.argmax())
    peak = float((edges[k] + edges[k + 1]) / 2)
    fam = [s for s in diag
           if abs(((s[0] - peak + 90) % 180) - 90) <= tol_deg]
    if len(fam) < min_strokes:
        return {"hatched_regions": [], "n_segments": len(segs),
                "note": f"only {len(fam)} strokes near {peak:.0f} deg; "
                        f"{min_strokes} needed to call it hatching"}

    # EVEN SPACING IS WHAT MAKES IT HATCHING. A shared angle is not enough:
    # 47 of 49 sheets contain SOME diagonal family, because parts have angled
    # edges — fixture 133's splayed arms sit at 17.5 degrees and would read as
    # a section if angle were the only test. Hatching is drawn at a constant
    # pitch, so project the strokes onto the perpendicular and require the
    # gaps to agree. Reporting a hatched region that is really a chamfer sends
    # a run hunting a void that does not exist, which is worse than silence.
    perp = np.radians(peak + 90.0)
    proj = sorted(((a + c) / 2 * np.cos(perp) + (b + d) / 2 * np.sin(perp))
                  for _, a, b, c, d in fam)
    gaps = [j - i for i, j in zip(proj, proj[1:]) if j - i > 1.0]
    if len(gaps) < min_strokes - 1:
        return {"hatched_regions": [], "n_segments": len(segs),
                "hatch_angle_deg": round(peak, 1),
                "note": (f"{len(fam)} strokes near {peak:.0f} deg but they do "
                         f"not form a spaced family — angled part edges, not "
                         f"hatching")}
    spacing = float(np.median(gaps))
    regular = sum(1 for g in gaps if abs(g - spacing) <= 0.35 * spacing)
    if regular / len(gaps) < 0.6:
        return {"hatched_regions": [], "n_segments": len(segs),
                "hatch_angle_deg": round(peak, 1),
                "stroke_spacing_px": round(spacing, 2),
                "regular_fraction": round(regular / len(gaps), 2),
                "note": (f"{len(fam)} strokes near {peak:.0f} deg with "
                         f"IRREGULAR spacing ({regular}/{len(gaps)} gaps near "
                         f"the median) — hatching is drawn at a constant "
                         f"pitch, so this is geometry, not a section")}

    # Paint the family, then close ACROSS the hatch direction so the gaps
    # between strokes fill and the hatched patch becomes one blob. The kernel
    # is sized from the measured stroke spacing, so a coarse hatch and a fine
    # one both close without bleeding into neighbouring geometry.
    mask = np.zeros_like(ink)
    for _, a, b, c, d in fam:
        cv2.line(mask, (a, b), (c, d), 255, 2)
    ksz = int(max(3, min(41, round(spacing * 1.6))))
    ker = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (ksz, ksz))
    blob = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, ker)

    n, labels, stats, cent = cv2.connectedComponentsWithStats(
        (blob > 0).astype(np.uint8), 8)
    px_mm2 = mm_per_px ** 2
    out = []
    for i in range(1, n):
        area_px = int(stats[i, cv2.CC_STAT_AREA])
        if area_px * px_mm2 < 1.0:
            continue
        sx, sy = stats[i, cv2.CC_STAT_LEFT], stats[i, cv2.CC_STAT_TOP]
        sw, sh = stats[i, cv2.CC_STAT_WIDTH], stats[i, cv2.CC_STAT_HEIGHT]
        out.append({
            "area_mm2": round(area_px * px_mm2, 2),
            "size_mm": [round(sw * mm_per_px, 2), round(sh * mm_per_px, 2)],
            "centre_mm": [round((cent[i][0] - px0) * mm_per_px, 2),
                          round((py1 - cent[i][1]) * mm_per_px, 2)],
            "bbox_mm": [round((sx - px0) * mm_per_px, 2),
                        round((py1 - sy - sh) * mm_per_px, 2),
                        round((sx + sw - px0) * mm_per_px, 2),
                        round((py1 - sy) * mm_per_px, 2)]})
    out.sort(key=lambda r: -r["area_mm2"])
    total = round(sum(r["area_mm2"] for r in out), 2)

    res = {"hatch_angle_deg": round(peak, 1), "n_strokes": len(fam),
           "stroke_spacing_mm": round(spacing * mm_per_px, 3),
           "mm_per_px": round(mm_per_px, 5),
           "hatched_regions": out[:12], "total_hatched_mm2": total,
           "note": ("Hatched area is MATERIAL the cutting plane passed "
                    "through. Everything else inside the part outline in this "
                    "view is a void — a bore, a channel, a pocket. Slice your "
                    "own solid at the same plane (cross_sections) and compare: "
                    "a solid where the sheet hatches only a thin band is the "
                    "single most expensive mistake available, and it survives "
                    "every check that describes the outside of the part. "
                    "The area is measured off closed hatch strokes, so read "
                    "it as +/- one stroke spacing, not to the millimetre.")}
    if isinstance(expect_mm2, (int, float)) and total > 0:
        err = abs(expect_mm2 - total) / total * 100.0
        res["expected_mm2"] = expect_mm2
        res["error_pct"] = round(err, 1)
        res["verdict"] = ("matches the drawing" if err <= 15 else
                          f"YOUR SECTION IS {'LARGER' if expect_mm2 > total else 'SMALLER'} "
                          f"THAN THE DRAWING by {err:.0f}% — "
                          + ("you have material where the sheet shows a void"
                             if expect_mm2 > total else
                             "the sheet shows material you have not built"))
    return res


def project_diff(step_path, png, region, axis, mm_wide, mm_tall, part_box,
                 out_px=1500, include_filter_diagnostics=False):
    """Project the SOLID back into one sheet view and diff it against the ink.

    Winning-combination item 1 — four audit reports (hand 130/135/122, leader
    115/149) independently specified this instrument. The failure it catches
    is the one that survives correct dimension READING: features bound to the
    wrong place. c139 read all 41 callouts correctly and still built the ribs
    where the flange belongs; a projected-outline diff shows that as a
    mismatch cluster in millimetres, before export instead of on the board.

    ADVISORY BY DESIGN. The silhouette is placed in the declared part_box
    at mm_wide × mm_tall (bbox CENTER on the box center). Stretching the
    solid's AABB to fill the box hid scale and, worse, made a wing-shrink
    slide the hub — fixture 133 sat at outer_excess 0.50 while every
    vertex pull "regressed" because the overlay re-fit the envelope.
    Absolute scale is visible here; the printed chain still owns the
    millimetre values you declare.

    Returns per-view numbers plus an overlay: sheet outline ink in black, our
    projected silhouette boundary in red. coverage = fraction of ink near our
    boundary; excess = fraction of our boundary with no ink near it.
    """
    if region is None or part_box is None or mm_wide is None or mm_tall is None:
        return {"error": "project_diff needs region, part_box, mm_wide, "
                        "mm_tall (axis/view is not enough)"}
    if axis not in AXES:
        return {"error": "axis must be top, front, or right "
                        f"(got {axis!r}; X/Y/Z are world axes, not views)"}
    try:
        if len(part_box) != 4 or len(region) != 4:
            return {"error": "region and part_box must be [x0,y0,x1,y1]"}
    except TypeError:
        return {"error": "region and part_box must be [x0,y0,x1,y1]"}
    from scipy import ndimage

    from build123d import import_step as _imp
    shp = _as_solid(_imp(str(step_path)))
    if shp is None:
        return {"error": "empty silhouette from the solid"}
    bb = shp.bounding_box()
    a, b = AXES[axis]
    lo = np.array([(bb.min.X, bb.min.Y, bb.min.Z)[a],
                   (bb.min.X, bb.min.Y, bb.min.Z)[b]], dtype=float)
    hi = np.array([(bb.max.X, bb.max.Y, bb.max.Z)[a],
                   (bb.max.X, bb.max.Y, bb.max.Z)[b]], dtype=float)
    center_mm = (lo + hi) / 2.0

    # sheet side: the outline layer of the declared view, cut to the part_box
    img = _load(png)
    x0, y0, x1, y1 = _region_px(img, region)
    sub = img[y0:y1, x0:x1]
    rh, rw = sub.shape
    bx0, by0, bx1, by1 = part_box
    px0, px1 = sorted((int(bx0 * rw), int(bx1 * rw)))
    py0, py1 = sorted((int(by0 * rh), int(by1 * rh)))
    if px1 - px0 < 20 or py1 - py0 < 20:
        return {"error": "part_box too small"}
    dark = sub < DARK
    ink = ((sub >= DARK) & (sub < PAPER)) | dark
    # Crop first, then strip. On 119 the 32.00/29.50 web in the VIEW (not
    # on the plate) sat 15 px from the OD ends; _strip_lines ran on the
    # whole region, joined the plate to the title block, and deleted
    # three of four printed edges (outer_excess 0.63 while red sat on
    # the box). Front/right still skip stripping (140 A-A).
    dark = dark[py0:py1, px0:px1]
    ink = ink[py0:py1, px0:px1]
    raw_ink = ink.copy() if include_filter_diagnostics else None
    if dark.any() and axis == "top":
        ink = _strip_lines(ink, dark)
        minlen = max(45, int(0.20 * max(ink.shape)))
        ink = _strip_leaders(ink, dark, minlen=minlen)

    H, W = ink.shape
    mmx, mmy = float(mm_wide) / W, float(mm_tall) / H
    if abs(mmx - mmy) / max(mmx, mmy) > 0.05:
        return {"error": f"calibration disagrees "
                         f"{abs(mmx-mmy)/max(mmx,mmy)*100:.1f}% between axes: "
                         f"{mmx:.4f} mm/px across vs {mmy:.4f} mm/px down.",
                "you_declared": {"mm_wide": mm_wide, "mm_tall": mm_tall},
                "box_is_px": {"w": W, "h": H},
                "if_width_is_right": f"mm_tall should be ~{H * mmx:.1f}, "
                                     f"not {mm_tall}",
                "if_height_is_right": f"mm_wide should be ~{W * mmy:.1f}, "
                                      f"not {mm_wide}",
                "fix": ("project_diff now places the solid at declared mm/px; "
                        "anisotropic scale made 133's 61.41 arm read 49.8. "
                        "Match mm_wide/mm_tall to this part_box aspect, or "
                        "re-place part_box on the printed envelope.")}
    ours = _raster_in_part_box(shp, axis, W, H, mm_wide, mm_tall, center_mm)
    if not ours.any():
        return {"error": "empty silhouette from the solid"}
    edge = ours ^ ndimage.binary_erosion(ours)
    ours_hi = None
    if axis == "top":
        # 0.80 (was 0.55): blind plan pockets live in the top flange band.
        # A full-height fill hides clover/scallop voids (139 square funnel).
        ours_hi = _raster_in_part_box(
            shp, "top", W, H, mm_wide, mm_tall, center_mm,
            z_lo_frac=0.80, z_hi_frac=1.0)
        if ours_hi is not None and ours_hi.any() and (ours ^ ours_hi).mean() > 0.04:
            edge = edge | (ours_hi ^ ndimage.binary_erosion(ours_hi))
        else:
            ours_hi = None

    mm_per_px = ((mm_wide / W) + (mm_tall / H)) / 2.0
    near = ndimage.binary_dilation(edge, np.ones((5, 5)))
    ink_n = int(ink.sum())
    cov = float((ink & near).sum() / ink_n) if ink_n else 0.0
    ink_near = ndimage.binary_dilation(ink, np.ones((5, 5)))
    edge_n = int(edge.sum())
    exc = float((edge & ~ink_near).sum() / edge_n) if edge_n else 1.0
    # Outer-contour excess: fill interior holes, then score only the
    # envelope. All-edge excess is diluted by a matching bore / hole
    # schedule — fixture 149 exported at excess 0.206 / score 0.399
    # while the OD still sat on empty paper between lobes.
    outer = ndimage.binary_fill_holes(ours)
    outer_edge = outer ^ ndimage.binary_erosion(outer)
    if ours_hi is not None and (ours ^ ours_hi).mean() > 0.04:
        hi_fill = ndimage.binary_fill_holes(ours_hi)
        outer_edge = outer_edge | (hi_fill ^ ndimage.binary_erosion(hi_fill))
    outer_n = int(outer_edge.sum())
    outer_exc = (float((outer_edge & ~ink_near).sum() / outer_n)
                 if outer_n else 1.0)
    filter_diagnostics = None
    if raw_ink is not None:
        raw_near = ndimage.binary_dilation(raw_ink, np.ones((5, 5)))
        erased_matches = int((edge & raw_near & ~ink_near).sum())
        filter_diagnostics = {
            "removed_ink_pixels": int((raw_ink & ~ink).sum()),
            "edge_pixels_matching_removed_ink": erased_matches,
            "raw_coverage": round(float((raw_ink & near).sum() / raw_ink.sum()) if raw_ink.any() else 0.0, 3),
            "raw_excess": round(float((edge & ~raw_near).sum() / edge_n) if edge_n else 1.0, 3),
            "raw_outer_excess": round(float((outer_edge & ~raw_near).sum() / outer_n) if outer_n else 1.0, 3),
            "note": ("Grey ink in the overlay was removed by annotation filtering. Red edges matching grey ink "
                     "may reflect a filtering error: inspect the original drawing before changing geometry. "
                     "Raw ink also contains annotations; these diagnostics do not prove geometric agreement or waive verification.")}

    # largest disagreement clusters, in mm, so the run knows WHERE to look.
    # Split kinds: invented = OUR OUTER edge on empty paper (the OD/wing
    # failure); missed = sheet ink we did not cover. Annotation that
    # survives stripping is almost always "missed" and must not block
    # export — 149's island gate sat on the same 10° callout at
    # (90.6, 9.4) across pocket rebuilds.
    # Invented is scored on the OUTER contour and dilated before labeling:
    # dimension lines that nick a fat wing split a 0.50 outer_excess into
    # <30 px fragments, so 133's JSON listed five missed callouts only.
    clusters = []
    mm_y = lambda y: round(float((H - y) * mm_per_px), 1)
    mm_x = lambda x: round(float(x * mm_per_px), 1)
    invented_mask = ndimage.binary_dilation(
        outer_edge & ~ink_near, np.ones((5, 5)))
    for kind, mask_c, min_px in (
            ("invented", invented_mask, 30),
            ("missed", ink & ~near, 30)):
        lab, n = ndimage.label(mask_c)
        if not n:
            continue
        sizes = ndimage.sum(mask_c, lab, range(1, n + 1))
        order = np.argsort(sizes)[::-1][:5]
        for i in order:
            if sizes[i] < min_px:
                break
            ys2, xs2 = np.where(lab == i + 1)
            clusters.append({
                "kind": kind,
                "at_mm": [mm_x(xs2.mean()), mm_y(ys2.mean())],
                "size_mm": [round(float((xs2.max() - xs2.min()) * mm_per_px), 1),
                            round(float((ys2.max() - ys2.min()) * mm_per_px), 1)],
                "area_px": int(sizes[i])})
    invented = [c for c in clusters if c["kind"] == "invented"][:3]
    missed = [c for c in clusters if c["kind"] == "missed"][:3]
    clusters = invented + missed

    vis = np.full((H, W, 3), 255, np.uint8)
    if raw_ink is not None:
        # A grey halo keeps removed ink visible beneath the red projection.
        vis[ndimage.binary_dilation(raw_ink & ~ink, np.ones((5, 5)))] = (160, 160, 160)
    vis[ink] = (0, 0, 0)
    vis[ndimage.binary_dilation(edge, np.ones((2, 2)))] = (255, 0, 0)
    im = Image.fromarray(vis)
    return {**({"annotation_filter": filter_diagnostics} if filter_diagnostics is not None else {}),
            "_image": _b64(im, out_px),
            "coverage": round(cov, 3),
            "excess": round(exc, 3),
            "outer_excess": round(outer_exc, 3),
            "clusters_mm": clusters,
            "note": ("BLACK = the sheet's outline ink inside your part_box; "
                     "RED = your solid's projected silhouette boundary "
                     "(top views include the UPPER-BAND outline ~top 20% of "
                     "height, not only the full-height envelope — a circular "
                     "base / solid flange fill no longer hides scallops or "
                     "blind clover pockets above a shelf). "
                     "coverage = ink explained by your shape; excess = your "
                     "edge with no ink behind it; outer_excess = the same "
                     "on the OUTER contour only (interior holes cannot "
                     "dilute a wrong OD). Both matter: low coverage "
                     "means you MISSED features, high excess means you "
                     "INVENTED them. clusters_mm are tagged invented "
                     "(your edge on empty paper) or missed (sheet ink "
                     "you did not cover — often a callout, not a pocket). "
                     "Fix invented clusters before export. Scale here is "
                     "the declared mm_wide/mm_tall; the solid is centered "
                     "in part_box, not stretched to fill it.")}


def compare_shapes(original, edited, name_a="original", name_b="edited"):
    """Did the edit land on the right feature, and did anything else move?

    THE ONE TOOL THAT SEPARATES THE LEADERBOARD ON EDITING. Our hand-built edits
    score 0.257, 0.317, 0.356 on fixtures where the #1 submission scores 0.987,
    0.969, 0.916 — and its prompt calls this comparison AUTHORITATIVE over
    validate(), export() and measure() for the four failure modes that produce
    exactly those numbers: no-op, wrong feature, wrong direction, and collateral
    damage. Editing is 32 of 81 fixtures and it is the whole of our deficit.

    validate() says watertight, not edited. A boolean whose operands do not
    intersect does nothing, reports success, and leaves the volume identical —
    so an untouched import passes every other check in the harness.

    SELF-CHECKING, because the naive version of this already lied once. An
    earlier drift metric scored Spearman -0.486 against real grades on OCCT
    intersections that silently returned 38.7 mm3 for two parts of ~3.1M mm3 in
    the same bounding box; it was tracking whether the boolean succeeded. Here
    the two difference volumes must reconcile with the change in total volume:
    added - removed has to equal vol_b - vol_a. When it does not, the booleans
    are not to be trusted and this says so instead of returning a number.
    """
    from build123d import import_step

    def load(x):
        return import_step(str(x)) if isinstance(x, (str, Path)) else x

    a, b = load(original), load(edited)
    va, vb = float(a.volume), float(b.volume)
    out = {name_a + "_volume": round(va, 1), name_b + "_volume": round(vb, 1),
           "volume_delta": round(vb - va, 1)}
    try:
        removed = float((a - b).volume)
        added = float((b - a).volume)
    except Exception as e:
        return dict(out, unreliable=f"boolean failed: {type(e).__name__}",
                    note="Cannot prove the edit. Do not treat this as a pass.")

    out["removed_volume"] = round(removed, 1)
    out["method"] = "exact_boolean"
    out["added_volume"] = round(added, 1)
    resid = abs((added - removed) - (vb - va))
    scale = max(abs(vb - va), added, removed, 1.0)
    if resid > 0.02 * scale + 1.0:
        out["boolean_unreliable"] = (
            f"added-removed = {added - removed:.1f} but the volume changed by "
            f"{vb - va:.1f}, a {resid:.1f} mm3 contradiction — OCCT's "
            f"difference does not reconcile, so those two volumes are dropped.")
        return _compare_by_mesh(a, b, out)
    if removed > 0.98 * va and added > 0.98 * vb:
        # Both differences returned their whole operand — the coincident-face
        # boolean failure. It is SELF-CONSISTENT (added-removed still equals
        # vb-va, each cut failed the same way), so the residual check above
        # cannot see it. Fixture 215 measured "touched 2.0111, rebuilt twice
        # over" on two separate runs whose only real change was one disc face
        # moved 1 mm. A genuine full-displacement edit lands here too, and the
        # mesh fallback reports that honestly as large surface deviation.
        out["boolean_unreliable"] = (
            f"removed ({removed:.1f}) is the whole {name_a} and added "
            f"({added:.1f}) is the whole {name_b} — zero overlap between two "
            "solids in the same box is the silent coincident-face boolean "
            "failure, not a measurement. Surface comparison follows.")
        return _compare_by_mesh(a, b, out)

    floor = 1e-4 * max(va, 1.0)
    out["changed"] = (added + removed) > floor
    if not out["changed"]:
        out["verdict"] = "NO CHANGE above the detection floor"
        out["next_step"] = (
            "The exported solid still IS the input. A boolean whose operands do "
            "not intersect does nothing and reports success — reposition or "
            "resize the operands until material actually moves. An unchanged "
            "export scores zero however valid it is.")
        return out

    # where the change sits, so a wrong-feature edit is visible as a location
    try:
        parts = []
        for tag, s in (("removed", a - b), ("added", b - a)):
            if float(s.volume) <= floor:
                continue
            bb = s.bounding_box()
            parts.append({"what": tag,
                          "centre": [round(bb.center().X, 1),
                                     round(bb.center().Y, 1),
                                     round(bb.center().Z, 1)],
                          "size": [round(bb.size.X, 1), round(bb.size.Y, 1),
                                   round(bb.size.Z, 1)]})
        out["where"] = parts
    except Exception:
        pass

    ratio = (added + removed) / max(va, 1.0)
    out["fraction_of_part_touched"] = round(ratio, 4)
    out["verdict"] = ("localised change" if ratio < 0.25
                      else "LARGE change — check nothing else moved")
    out["note"] = (
        "Check three things against the request: the `where` centre sits on the "
        "feature it names; material moved the right way (added vs removed) by "
        "the right amount; and fraction_of_part_touched is small enough that "
        "nothing else was disturbed. A valid solid that edited the wrong "
        "feature, direction or amount is still a failure. A pure MOVE — sliding "
        "a hole sideways — shows as equal added and removed; confirm those by "
        "position instead.")
    return out

def _compare_by_mesh(a, b, out):
    """Fallback when the booleans contradict themselves: compare the SURFACES.

    Needed because the reconciliation check above fires on exactly the fixtures
    that matter. On 218 — where we score 0.257 against the leader's 0.987 —
    OCCT reported 3,417,501 mm3 removed while the part's volume moved by 514.8,
    a contradiction of the same order as the whole part. Refusing to answer
    there would leave the tool silent on the worst cases.

    Surfaces do not lie the same way. Tessellate both, and for every vertex of
    each measure the distance to the nearest vertex of the other. Points that
    moved are the edit; the box around them is where it happened. This cannot
    see a pure MOVE of a symmetric feature, and says so.
    """
    import numpy as np
    from scipy.spatial import cKDTree

    def pts(shape):
        v, _ = shape.tessellate(0.5)
        return np.array([[p.X, p.Y, p.Z] for p in v])

    try:
        pa, pb = pts(a), pts(b)
    except Exception as e:
        return dict(out, unreliable=f"tessellation failed: {type(e).__name__}")
    if len(pa) < 8 or len(pb) < 8:
        return dict(out, unreliable="too few surface points to compare")

    da = cKDTree(pb).query(pa)[0]
    db = cKDTree(pa).query(pb)[0]
    bb = a.bounding_box()
    scale = max(bb.size.X, bb.size.Y, bb.size.Z, 1.0)
    tol = 0.002 * scale                       # 0.2% of the part, not an absolute

    moved_a, moved_b = pa[da > tol], pb[db > tol]
    n_moved = len(moved_a) + len(moved_b)
    out["method"] = "surface_nearest_point"
    out["max_deviation_mm"] = round(float(max(da.max(), db.max())), 2)
    out["surface_points_moved"] = f"{n_moved}/{len(pa) + len(pb)}"
    out["changed"] = n_moved > 0

    if not out["changed"]:
        out["verdict"] = "NO CHANGE above the detection floor"
        out["next_step"] = (
            "Every surface point of the export sits on the input's surface. "
            "The exported solid still IS the input — a boolean whose operands "
            "do not intersect does nothing and reports success. An unchanged "
            "export scores zero however valid it is.")
        return out

    allm = np.vstack([m for m in (moved_a, moved_b) if len(m)])
    lo, hi = allm.min(0), allm.max(0)
    out["where"] = [{"what": "surface that moved",
                     "centre": [round(float(v), 1) for v in (lo + hi) / 2],
                     "size": [round(float(v), 1) for v in (hi - lo)]}]
    out["fraction_of_surface_touched"] = round(n_moved / (len(pa) + len(pb)), 4)
    out["verdict"] = ("localised change"
                      if out["fraction_of_surface_touched"] < 0.25
                      else "LARGE change — check nothing else moved")
    out["note"] = (
        "Measured on SURFACES because the volume booleans contradicted "
        "themselves. Check the `where` centre sits on the feature the request "
        "names and that fraction_of_surface_touched is small. max_deviation_mm "
        "is how far the surface moved at its furthest — compare that against "
        "the requested magnitude. A pure MOVE of a symmetric feature can hide "
        "here; verify those by position with measure().")
    return out
