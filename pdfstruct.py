from pdfedit import Name

TAG_LEVEL = {"H1": 1, "H2": 2, "H3": 3, "H4": 4, "H5": 5, "H6": 6,
             "Title": 1, "Subtitle": 2}

ARTIFACT_TAGS = {"Artifact"}

_MAX_DEPTH = 40

def heading_level(tag):
    return TAG_LEVEL.get(tag or "", 0)

def is_tagged(doc):
    root = doc.resolve(doc.root_ref)
    if not isinstance(root, dict):
        return False
    st = doc.resolve(root.get("StructTreeRoot"))
    if not isinstance(st, dict):
        return False
    return isinstance(st.get("K"), (list, tuple)) or \
        st.get("K") is not None

def _as_tag(v):
    if isinstance(v, Name):
        return str(v)
    if isinstance(v, str):
        return v.strip("/")
    return ""

def _num_tree(doc, node, key, depth=0):
    if depth > _MAX_DEPTH:
        return None
    node = doc.resolve(node)
    if not isinstance(node, dict):
        return None

    nums = doc.resolve(node.get("Nums"))
    if isinstance(nums, (list, tuple)):
        for i in range(0, len(nums) - 1, 2):
            k = doc.resolve(nums[i])
            if isinstance(k, (int, float)) and int(k) == key:
                return doc.resolve(nums[i + 1])

    kids = doc.resolve(node.get("Kids"))
    if isinstance(kids, (list, tuple)):
        for kid in kids:
            got = _num_tree(doc, kid, key, depth + 1)
            if got is not None:
                return got
    return None

def _tags_from_array(doc, arr):
    out = {}
    if not isinstance(arr, (list, tuple)):
        return out
    for i, item in enumerate(arr):
        elem = doc.resolve(item)
        if isinstance(elem, dict):
            tag = _as_tag(doc.resolve(elem.get("S")))
            if tag:
                out[i] = tag
    return out

def _same_ref(a, b):
    if a is None or b is None:
        return False
    try:
        return tuple(a) == tuple(b)
    except TypeError:
        return a is b

def _tags_by_k(doc, st, page_ref, depth=0, pg=None):
    out = {}
    if depth > _MAX_DEPTH:
        return out
    node = doc.resolve(st)
    if not isinstance(node, dict):
        return out

    own_pg = node.get("Pg")
    if own_pg is None:
        own_pg = pg

    k = node.get("K")
    items = k if isinstance(k, (list, tuple)) else [k]

    same_page = _same_ref(own_pg, page_ref)
    for item in items:
        if item is None:
            continue
        if isinstance(item, (int, float)):
            if same_page:
                tag = _as_tag(doc.resolve(node.get("S")))
                if tag:
                    out[int(item)] = tag
            continue
        child = doc.resolve(item)
        if isinstance(child, dict):
            out.update(_tags_by_k(doc, child, page_ref, depth + 1, own_pg))
    return out

def page_tags(doc, page_ref):
    root = doc.resolve(doc.root_ref)
    if not isinstance(root, dict):
        return {}
    st = doc.resolve(root.get("StructTreeRoot"))
    if not isinstance(st, dict):
        return {}

    page = doc.resolve(page_ref)
    key = page.get("StructParents") if isinstance(page, dict) else None
    if isinstance(key, (int, float)):
        arr = _num_tree(doc, st.get("ParentTree"), int(key))
        tags = _tags_from_array(doc, arr)
        if tags:
            return tags
    return _tags_by_k(doc, st, page_ref)

def tag_summary(doc, refs, limit=200):
    out = {"tagged": False, "headings": {}, "taggedPages": 0}
    if not is_tagged(doc):
        return out
    out["tagged"] = True
    for pref in refs[:limit]:
        tags = page_tags(doc, pref)
        if tags:
            out["taggedPages"] += 1
        for tag in tags.values():
            lv = heading_level(tag)
            if lv:
                out["headings"][lv] = out["headings"].get(lv, 0) + 1
    return out
