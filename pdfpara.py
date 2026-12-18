import statistics

def eff_size(g):
    return g.y1 - g.y0

def row_columns(row, gap_ratio=2.0, min_gap=6.0):
    gs = row["g"]
    if len(gs) < 2:
        return 1, 0.0
    limit = max(row["size"] * gap_ratio, min_gap)
    cols = 1
    max_gap = 0.0
    for a, b in zip(gs, gs[1:]):
        d = b.x0 - a.x1
        if d > max_gap:
            max_gap = d
        if d > limit:
            cols += 1
    return cols, max_gap

def build_rows(glyphs, tol=2.0):
    rows = []
    for g in sorted(glyphs, key=lambda x: (-x.y0, x.x0)):
        for r in rows:
            if abs(r["y"] - g.y0) <= tol:
                r["g"].append(g)
                break
        else:
            rows.append({"y": g.y0, "g": [g]})
    for r in rows:
        r["g"].sort(key=lambda x: x.x0)
        r["x0"] = r["g"][0].x0
        r["x1"] = r["g"][-1].x1
        r["size"] = statistics.median(eff_size(g) for g in r["g"])
        r["fonts"] = sorted({g.font_alias for g in r["g"]})
        r["cols"], r["maxgap"] = row_columns(r)
        _marks = {getattr(g, "para_mark", None) for g in r["g"]}
        _marks.discard(None)
        r["mark"] = next(iter(_marks)) if len(_marks) == 1 else None
    rows.sort(key=lambda r: -r["y"])
    return rows

def split_columns(glyphs, gap_min=12.0):
    if not glyphs:
        return []

    ev = []
    for g in glyphs:
        ev.append((g.x0, 1))
        ev.append((g.x1, -1))
    ev.sort(key=lambda t: (t[0], -t[1]))

    depth = 0
    start = None
    spans = []
    for x, d in ev:
        if depth == 0 and d > 0:
            start = x
        depth += d
        if depth == 0 and start is not None:
            spans.append([start, x])
            start = None
    if not spans:
        return [list(glyphs)]

    cols = [spans[0]]
    for s, e in spans[1:]:
        if s - cols[-1][1] > gap_min:
            cols.append([s, e])
        else:
            cols[-1][1] = max(cols[-1][1], e)

    bands = [[] for _ in cols]
    for g in glyphs:
        for i, (a, b) in enumerate(cols):
            if g.x0 <= b + 1.0:
                bands[i].append(g)
                break
        else:
            bands[-1].append(g)
    return bands

def _band_extent(rows):
    return (min(r["x0"] for r in rows), max(r["x1"] for r in rows))

def _group_by_rules(rows, rules, size=0.0, tol=1.5):
    if not rules or len(rules) < 2 or not rows:
        return [(i, r) for i, r in enumerate(rows)]

    top = max(r["y"] for r in rows)
    bottom = min(r["y"] for r in rows)
    pad = max((size or 10.0) * 2.5, 20.0)
    ys = sorted((y for y in rules if bottom - pad <= y <= top + pad),
                reverse=True)
    if len(ys) < 2:
        return [(i, r) for i, r in enumerate(rows)]

    def gid_of(y):
        for i in range(len(ys) - 1):
            if y <= ys[i] + tol and y > ys[i + 1] - tol:
                return i
        return len(ys) - 1 if y <= ys[-1] else -1

    return [(gid_of(r["y"]), r) for r in rows]

def table_cells(p, gap_ratio=2.0, min_gap=6.0, tol=5.0):
    rows = p.get("rows") or []
    if len(rows) < 2:
        return [], []

    row_starts = []
    for r in rows:
        if not r["g"]:
            continue
        limit = max(r["size"] * gap_ratio, min_gap)
        xs = [r["g"][0].x0]
        for a, b in zip(r["g"], r["g"][1:]):
            if b.x0 - a.x1 > limit:
                xs.append(b.x0)
        row_starts.append(xs)

    buckets = []
    for xs in row_starts:
        for x in xs:
            for b in buckets:
                if abs(b[0] - x) <= tol:
                    b[1] += 1
                    break
            else:
                buckets.append([x, 1])
    cols = sorted(b[0] for b in buckets if b[1] >= 2)
    if len(cols) < 2:
        return [], cols

    grouped = _group_by_rules(rows, p.get("rules"), p.get("size") or 0.0)

    order, gmap = [], {}
    for gid, r in grouped:
        if gid not in gmap:
            gmap[gid] = []
            order.append(gid)
        gmap[gid].append(r)

    cells = []
    for gid in order:
        grows = gmap[gid]
        first = rows.index(grows[0])
        buckets = [[] for _ in cols]
        marked = {}
        for r in grows:
            for g in r["g"]:
                cr = getattr(g, "cell_right", None)
                if isinstance(cr, (int, float)):
                    marked.setdefault(float(cr), []).append(g)
                    continue
                ci = 0
                for i, cx in enumerate(cols):
                    if g.x0 >= cx - tol:
                        ci = i
                buckets[ci].append(g)
        table_right = p.get("right", 0.0)
        rb = p.get("rule_boxes") or []
        if rb:
            ty0 = min(grows[-1]["y"] for _ in [0]) - 4.0
            ty1 = max(r["y"] for r in grows) + max(grows[0]["size"], 10.0) + 4.0
            xs1 = [m["x1"] for m in rb if ty0 <= m["y"] <= ty1]
            if xs1:
                table_right = max(table_right, max(xs1))

        band_cells = []
        for ci, gs in enumerate(buckets):
            if not gs:
                continue
            gs = sorted(gs, key=lambda g: (-round(g.y0, 2), g.x0))
            right = cols[ci + 1] if ci + 1 < len(cols) else table_right
            band_cells.append({
                "row": first,
                "gid": gid,
                "col": ci,
                "x0": min(g.x0 for g in gs),
                "x1": max(g.x1 for g in gs),
                "y0": grows[-1]["y"],
                "y1": grows[0]["y"] + grows[0]["size"],
                "right": right,
                "mark_right": None,
                "size": grows[0]["size"],
                "rows": grows,
                "glyphs": gs,
            })

        merged_b = []
        for c in band_cells:
            if merged_b:
                a = merged_b[-1]
                gap = c["x0"] - a["x1"]
                if gap < max(2.0, (a["size"] or 10.0) * 0.45):
                    a["glyphs"] = sorted(a["glyphs"] + c["glyphs"],
                                         key=lambda g: (-round(g.y0, 2), g.x0))
                    a["x0"] = min(a["x0"], c["x0"])
                    a["x1"] = max(a["x1"], c["x1"])
                    a["y0"] = min(a["y0"], c["y0"])
                    a["y1"] = max(a["y1"], c["y1"])
                    a["right"] = max(a["right"], c["right"])
                    continue
            merged_b.append(c)

        for cr, gs in marked.items():
            gs = sorted(gs, key=lambda g: (-round(g.y0, 2), g.x0))
            ci = 0
            for i, cx in enumerate(cols):
                if min(g.x0 for g in gs) >= cx - tol:
                    ci = i
            crows = sorted({id(r): r for r in grows
                            if any(id(g) in {id(x) for x in gs} for g in r["g"])}
                           .values(), key=lambda r: -r["y"]) or grows
            sz = max(g.em or 0.0 for g in gs) or grows[0]["size"]
            merged_b.append({
                "row": first,
                "gid": gid,
                "col": ci,
                "x0": min(g.x0 for g in gs),
                "x1": max(g.x1 for g in gs),
                "y0": min(g.y0 for g in gs),
                "y1": max(g.y1 for g in gs),
                "right": max(cr, cols[ci + 1] if ci + 1 < len(cols) else table_right),
                "mark_right": cr,
                "size": sz,
                "rows": crows,
                "glyphs": gs,
            })
        merged_b.sort(key=lambda c: (c["x0"], -c["y1"]))
        cells.extend(merged_b)
    return cells, cols

def _table_zones(rule_boxes):
    if not rule_boxes:
        return []
    groups = []
    for m in sorted(rule_boxes, key=lambda r: -r["y"]):
        for g in groups:
            if abs(g["x0"] - m["x0"]) <= 2.0 and abs(g["x1"] - m["x1"]) <= 2.0:
                g["ms"].append(m)
                break
        else:
            groups.append({"x0": m["x0"], "x1": m["x1"], "ms": [m]})
    zones = []
    for g in groups:
        ms = sorted(g["ms"], key=lambda m: -m["y"])
        if len(ms) < 2:
            continue
        gaps = [ms[i]["y"] - ms[i + 1]["y"] for i in range(len(ms) - 1)]
        gap_med = statistics.median(gaps) if gaps else 0.0
        cur = [ms[0]]
        for m, gap in zip(ms[1:], gaps):
            if gap > max(60.0, gap_med * 4.0) and len(cur) >= 2:
                zones.append((cur[0]["y"], cur[-1]["y"], g["x0"], g["x1"]))
                cur = [m]
            else:
                cur.append(m)
        if len(cur) >= 2:
            zones.append((cur[0]["y"], cur[-1]["y"], g["x0"], g["x1"]))
    return zones

def build_page_model(glyphs, gap_min=12.0, indent_tol=3.0, gap_tol=0.25,
                     rules=None, bands=None, rule_boxes=None):
    if bands is None:
        bands = split_columns(glyphs, gap_min=gap_min)
        zones = _table_zones(rule_boxes) if len(bands) > 1 else []
        if zones:
            zone_bands, used = [], set()
            for (yhi, ylo, zx0, zx1) in zones:
                contrib = [i for i, b in enumerate(bands)
                           if any(ylo - 2.0 <= g.y0 <= yhi + 2.0
                                  and zx0 - 2.0 <= g.x0 <= zx1 + 2.0 for g in b)]
                if len(contrib) < 2:
                    continue
                zg = [g for i in contrib for g in bands[i]
                      if ylo - 2.0 <= g.y0 <= yhi + 2.0
                      and zx0 - 2.0 <= g.x0 <= zx1 + 2.0]
                if zg:
                    zone_bands.append(zg)
                    used.update(id(g) for g in zg)
            if used:
                rest = [[g for g in b if id(g) not in used] for b in bands]
                bands = [b for b in rest if b] + zone_bands
    band_rows = [build_rows(b) for b in bands]
    band_rows = [rs for rs in band_rows if rs]

    if len(band_rows) > 1:
        merged = []
        for i, rs in enumerate(band_rows):
            if len(rs) >= 2:
                merged.append(rs)
                continue
            if not merged and i + 1 < len(band_rows):
                band_rows[i + 1] = band_rows[i + 1] + rs
            elif merged:
                merged[-1] = merged[-1] + rs
            else:
                merged.append(rs)
        band_rows = merged

    rows = []
    paras = []
    for ci, rs in enumerate(band_rows):
        rs = sorted(rs, key=lambda r: -r["y"])
        for r in rs:
            r["col"] = ci
        rows.extend(rs)
        for p in _paragraphs_of_rows(rs, indent_tol, gap_tol, rules=rules):
            p["col"] = ci
            paras.append(p)

    gaps = [rs[i]["y"] - rs[i + 1]["y"] for rs in band_rows for i in range(len(rs) - 1)]
    body_gap = statistics.median(gaps) if gaps else 0.0
    paras = _finalize_paras(paras, body_gap, rules=rules)
    if rule_boxes:
        for p_ in paras:
            p_["rule_boxes"] = rule_boxes
    return rows, paras

def _finalize_paras(paras, body_gap, rules=None):
    for p in paras:
        ys = [r["y"] for r in p["rows"]]
        p["top"] = max(ys)
        p["bottom"] = min(ys)
        p["gap"] = ((p["top"] - p["bottom"]) / (len(p["rows"]) - 1)
                    if len(p["rows"]) > 1 else body_gap)
        ncol_rows = sum(1 for r in p["rows"] if r.get("cols", 1) > 1)
        p["cols"] = max((r.get("cols", 1) for r in p["rows"]), default=1)
        near_rules = 0
        if rules:
            _pad = max((p.get("size") or 10.0) * 2.5, 20.0)
            _ys = [r["y"] for r in p["rows"]]
            _lo, _hi = min(_ys) - _pad, max(_ys) + _pad
            near_rules = sum(1 for y in rules if _lo <= y <= _hi)
        p["table_like"] = bool(ncol_rows >= 2 and (
            ncol_rows * 2 >= len(p["rows"]) or near_rules >= 2))
        if rules:
            p["rules"] = rules
    return paras

def _rule_gids(rows, rules, tol=1.5, pad=30.0):
    if not rules or len(rules) < 2 or not rows:
        return [None] * len(rows)
    top = max(r["y"] for r in rows)
    bottom = min(r["y"] for r in rows)
    ys = sorted((y for y in rules if bottom - pad <= y <= top + pad),
                reverse=True)
    if len(ys) < 2:
        return [None] * len(rows)
    out = []
    for r in rows:
        y = r["y"]
        gid = None
        for i in range(len(ys) - 1):
            if y <= ys[i] + tol and y > ys[i + 1] - tol:
                gid = i
                break
        out.append(gid)
    return out

def _paragraphs_of_rows(rows, indent_tol=3.0, gap_tol=0.25, rules=None):
    if not rows:
        return []

    x0s = [round(r["x0"], 1) for r in rows]
    left = max(set(x0s), key=x0s.count)

    gaps = [rows[i]["y"] - rows[i + 1]["y"] for i in range(len(rows) - 1)]
    body_gap = statistics.median(gaps) if gaps else 0.0

    gids = _rule_gids(rows, rules)

    paras = []
    for i, r in enumerate(rows):
        prev = rows[i - 1] if i else None
        new_para = True
        if prev is not None and paras:
            pm, ppm = r.get("mark"), prev.get("mark")
            if pm is not None and ppm is not None:
                new_para = (pm != ppm)
            else:
                gap = prev["y"] - r["y"]
                indented = r["x0"] > left + indent_tol
                same_gap = body_gap > 0 and abs(gap - body_gap) <= max(1.2, body_gap * gap_tol)
                same_x = abs(r["x0"] - left) <= indent_tol
                same_size = abs(r["size"] - prev["size"]) <= 0.6
                gi, gp = gids[i], gids[i - 1]
                same_rule = gi is not None and gp is not None and gi == gp
                if same_rule:
                    new_para = False
                elif not indented and same_gap and same_x and same_size:
                    new_para = False
        if new_para:
            paras.append({"rows": [r], "left": r["x0"], "right": r["x1"],
                          "size": r["size"], "fonts": list(r["fonts"])})
        else:
            p = paras[-1]
            p["rows"].append(r)
            p["left"] = min(p["left"], r["x0"])
            p["right"] = max(p["right"], r["x1"])
            p["fonts"] = sorted(set(p["fonts"]) | set(r["fonts"]))
    return paras

def row_text(row, text_of):
    return "".join(text_of.get(id(g), "") for g in row["g"])

def _hex_code(g, code_bytes):
    n = code_bytes.get(g.font_alias, 1)
    return ("%0*X" % (n * 2, g.code & ((1 << (8 * n)) - 1)))

def rebuild_ops(rows, code_bytes, positions=None):
    out = [b"q", b"BT"]
    for r in rows:
        for g in r["g"]:
            pos = None
            if positions is not None:
                pos = positions.get((g.op_index, g.char_index))
            x = pos[0] if pos else g.x0
            y = pos[1] if pos else g.y0
            size = eff_size(g)
            out.append(b"/%s %s Tf" % (g.font_alias.encode("latin-1"),
                                       ("%.3f" % size).rstrip("0").rstrip(".").encode()))
            out.append(b"1 0 0 1 %s %s Tm"
                       % (("%.3f" % x).rstrip("0").rstrip(".").encode(),
                          ("%.3f" % y).rstrip("0").rstrip(".").encode()))
            out.append(b"<" + _hex_code(g, code_bytes).encode() + b"> Tj")
    out.append(b"ET")
    out.append(b"Q")
    return b"\n".join(out) + b"\n"
