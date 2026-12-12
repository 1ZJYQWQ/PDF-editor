from pdfredact import (ContentStreamInterpreter, _rewrite_text,
                       read_page_content)

def scan_doc(doc, pref):
    content = read_page_content(doc, pref)
    res = doc.resolve(doc.inherited(pref, "Resources"))
    ip = ContentStreamInterpreter(doc, res)
    ip.run(content)
    return content, ip

def scan(path, page_no=1):
    from pdfedit import PDFDocument

    with open(path, "rb") as fp:
        doc = PDFDocument.load(fp.read())
    refs = doc.page_refs()
    if not (1 <= page_no <= len(refs)):
        raise ValueError("页码超出范围：%d（共 %d 页）" % (page_no, len(refs)))
    pref = refs[page_no - 1]
    content, ip = scan_doc(doc, pref)
    return doc, pref, content, ip

def objects_of(doc, pref):
    _content, ip = scan_doc(doc, pref)
    out = []
    for i, o in enumerate(ip.objects):
        kind = o["kind"]
        editable = kind in ("image", "path")
        out.append({
            "index": i,
            "kind": kind,
            "name": o.get("name") or "",
            "x0": o["bbox"][0], "y0": o["bbox"][1],
            "x1": o["bbox"][2], "y1": o["bbox"][3],
            "w": round(o["bbox"][2] - o["bbox"][0], 2),
            "h": round(o["bbox"][3] - o["bbox"][1], 2),
            "movable": o.get("q_index") is not None,
            "editable": editable,
        })
    return out

def list_objects(path, page_no=1):
    doc, pref, content, ip = scan(path, page_no)
    out = []
    for i, o in enumerate(ip.objects):
        kind = o["kind"]
        editable = kind in ("image", "path")
        out.append({
            "index": i,
            "kind": kind,
            "name": o.get("name") or "",
            "x0": o["bbox"][0], "y0": o["bbox"][1],
            "x1": o["bbox"][2], "y1": o["bbox"][3],
            "w": round(o["bbox"][2] - o["bbox"][0], 2),
            "h": round(o["bbox"][3] - o["bbox"][1], 2),
            "movable": o.get("q_index") is not None,
            "editable": editable,
        })
    return {"ok": True, "page": page_no, "count": len(out), "objects": out}

def _write_page(doc, pref, data):
    page = doc.resolve(pref)
    page["Contents"] = [doc.new_obj(({"Length": len(data)}, data))]

def delete_in(doc, pref, indices):
    content, ip = scan_doc(doc, pref)
    objs = ip.objects
    kill = set()
    done, skipped = [], []
    for idx in indices:
        idx = int(idx)
        if not (0 <= idx < len(objs)):
            raise ValueError("对象下标超出范围：%d（本页共 %d 个）"
                             % (idx, len(objs)))
        o = objs[idx]
        if o["kind"] == "form":
            skipped.append(idx)
            continue
        kill.add(o["op_index"])
        if o["kind"] == "path" and o.get("start") is not None:
            for k in range(o["start"], o["op_index"]):
                kill.add(k)
        done.append(idx)

    if not done:
        raise ValueError("选中的对象都不能删（Form XObject 可能含文字）")

    fonts = {a: fi.code_bytes for a, fi in ip.fonts.items()}
    new = _rewrite_text(content, set(), fonts, killed_ops=kill)
    _write_page(doc, pref, new)
    return {"deleted": len(done), "skipped": skipped, "size": len(new)}

def move_in(doc, pref, index, dx, dy):
    content, ip = scan_doc(doc, pref)
    objs = ip.objects
    index = int(index)
    if not (0 <= index < len(objs)):
        raise ValueError("对象下标超出范围：%d（本页共 %d 个）"
                         % (index, len(objs)))
    o = objs[index]
    q = o.get("q_index")
    if q is None:
        raise ValueError(
            "这个对象没有独立的图形状态块（q…Q），没法整体平移。\n"
            "直接给它插一对 q/Q 会让后面所有算子的编号位移，"
            "连带改字的定位一起错 —— 宁可拒绝。")

    ins = b"1 0 0 1 %.4f %.4f cm" % (float(dx), float(dy))
    fonts = {a: fi.code_bytes for a, fi in ip.fonts.items()}
    new = _rewrite_text(content, set(), fonts, inserts={q: ins})
    _write_page(doc, pref, new)
    return {"dx": float(dx), "dy": float(dy)}

def replace_in(doc, pref, index, new_ref):
    _content, ip = scan_doc(doc, pref)
    objs = ip.objects
    index = int(index)
    if not (0 <= index < len(objs)):
        raise ValueError("对象下标超出范围：%d（本页共 %d 个）"
                         % (index, len(objs)))
    o = objs[index]
    if o["kind"] != "image" or not o.get("name"):
        raise ValueError("这个对象不是图片，不能替换")

    res = doc.resolve(doc.inherited(pref, "Resources"))
    xobjs = doc.resolve(res.get("XObject"))
    if not isinstance(xobjs, dict):
        raise ValueError("这一页没有 XObject 资源表，无法替换")
    page = doc.resolve(pref)
    new_res = dict(res)
    new_xobjs = dict(xobjs)
    new_xobjs[o["name"]] = new_ref
    new_res["XObject"] = doc.new_obj(new_xobjs)
    page["Resources"] = doc.new_obj(new_res)
    return {"name": o["name"]}

def delete_objects(src, out, page_no, indices):
    doc, pref, content, ip = scan(src, page_no)
    st = delete_in(doc, pref, indices)
    from pdfedit import build_pdf
    build_pdf(doc, {}, out)
    st.update({"ok": True, "page": page_no})
    return st

def move_object(src, out, page_no, index, dx, dy):
    doc, pref, content, ip = scan(src, page_no)
    st = move_in(doc, pref, index, dx, dy)
    from pdfedit import build_pdf
    build_pdf(doc, {}, out)
    st.update({"ok": True, "page": page_no})
    return st

def replace_image(src, out, page_no, index, image_bytes):
    doc, pref, content, ip = scan(src, page_no)
    import pdfedit
    new_ref = pdfedit._embed_image(doc, image_bytes)
    st = replace_in(doc, pref, index, new_ref)
    pdfedit.build_pdf(doc, {}, out)
    st.update({"ok": True, "page": page_no})
    return st
