// xmldoc — Parse, search and write XML. A node is a dictionary:
// {tag, attrs, text, children}. (ChemQL standard library)

[[[
import xml.etree.ElementTree as _xd_ET

def _xd_to_node(element):
    return {
        "tag": element.tag,
        "attrs": dict(element.attrib),
        "text": element.text.strip() if element.text and element.text.strip() else (element.text or ""),
        "children": [_xd_to_node(child) for child in element],
    }

def _xd_parse(xml_text):
    if not isinstance(xml_text, str):
        raise ValueError("xml_text must be a string.")
    try:
        parser = _xd_ET.XMLParser()
        # Disallow DTDs / external entities: reject DOCTYPE outright for safety.
        if "<!DOCTYPE" in xml_text:
            raise ValueError("DTDs are not supported.")
        root = _xd_ET.fromstring(xml_text, parser=parser)
    except _xd_ET.ParseError as exc:
        raise ValueError("Invalid XML: " + str(exc)) from exc
    return _xd_to_node(root)

def _xd_is_valid(xml_text):
    if not isinstance(xml_text, str):
        return False
    try:
        _xd_parse(xml_text)
        return True
    except ValueError:
        return False

def _xd_as_node(source):
    if isinstance(source, dict):
        return source
    if isinstance(source, str):
        return _xd_parse(source)
    raise ValueError("source must be XML text or a node dictionary.")

def _xd_split_path(path):
    path = str(path).strip()
    if path.startswith(".//"):
        return True, [p for p in path[3:].split("/") if p]
    return False, [p for p in path.split("/") if p]

def _xd_descendants_in_order(node):
    """Yield `node` itself, then every descendant, in document (pre-)order."""
    yield node
    for child in node["children"]:
        yield from _xd_descendants_in_order(child)

def _xd_walk_exact(node, remaining):
    """Nodes reached by following an exact (non-//) tag path from node's children."""
    if not remaining:
        return [node]
    target, rest = remaining[0], remaining[1:]
    matches = []
    for child in node["children"]:
        if child["tag"] == target:
            matches.extend(_xd_walk_exact(child, rest))
    return matches

def _xd_find_all(source, path):
    root = _xd_as_node(source)
    any_depth, segments = _xd_split_path(path)
    if not segments:
        raise ValueError("path must not be empty.")

    if any_depth:
        # ".//first/rest...": an element named `first` anywhere in the
        # document (in document order), then `rest` followed exactly from
        # each match. Visiting candidates in document order — rather than
        # checking a node's children before recursing into them — is what
        # keeps the results themselves in document order.
        results = []
        for candidate in _xd_descendants_in_order(root):
            if candidate["tag"] == segments[0]:
                results.extend(_xd_walk_exact(candidate, segments[1:]))
        return results

    # A plain path is relative to root: if the first segment matches the
    # root's own tag, treat it as root-anchored; otherwise search root's children.
    if segments[0] == root["tag"]:
        return _xd_walk_exact(root, segments[1:]) if len(segments) > 1 else [root]
    return _xd_walk_exact(root, segments)

def _xd_find(source, path):
    matches = _xd_find_all(source, path)
    return matches[0] if matches else None

def _xd_text_of(source, path):
    node = _xd_find(source, path)
    return node["text"] if node else None

def _xd_attribute(node, name, default=None):
    if not isinstance(node, dict) or "attrs" not in node:
        raise ValueError("node must be a node dictionary (from parse/find).")
    return node["attrs"].get(name, default)

def _xd_escape_text(value):
    value = str(value)
    return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

def _xd_escape_attr(value):
    value = str(value)
    value = value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return value.replace('"', "&quot;")

def _xd_to_xml(node, pretty=False, _depth=0):
    if not isinstance(node, dict) or "tag" not in node:
        raise ValueError("node must be a node dictionary.")
    indent = "  " * _depth if pretty else ""
    newline = "\n" if pretty else ""
    attrs = "".join(f' {k}="{_xd_escape_attr(v)}"' for k, v in node.get("attrs", {}).items())
    children = node.get("children", [])
    text = node.get("text", "") or ""
    if not children and not text:
        return f"{indent}<{node['tag']}{attrs} />"
    inner_parts = []
    if text:
        inner_parts.append((("  " * (_depth + 1)) if pretty else "") + _xd_escape_text(text))
    for child in children:
        inner_parts.append(_xd_to_xml(child, pretty, _depth + 1))
    inner = newline.join(inner_parts)
    if pretty:
        return f"{indent}<{node['tag']}{attrs}>{newline}{inner}{newline}{indent}</{node['tag']}>"
    return f"<{node['tag']}{attrs}>{inner}</{node['tag']}>"

def _xd_tags(source):
    root = _xd_as_node(source)
    seen = []

    def walk(node):
        if node["tag"] not in seen:
            seen.append(node["tag"])
        for child in node["children"]:
            walk(child)

    walk(root)
    return seen
]]]

public func parse{xml_text}
    return _xd_parse(xml_text)
endfunc

public func is_valid{xml_text}
    return _xd_is_valid(xml_text)
endfunc

public func find_all{source, path}
    return _xd_find_all(source, path)
endfunc

public func find{source, path}
    return _xd_find(source, path)
endfunc

public func text_of{source, path}
    return _xd_text_of(source, path)
endfunc

public func attribute{node, name, default?}
    return _xd_attribute(node, name, default)
endfunc

public func to_xml{node, pretty=False}
    return _xd_to_xml(node, pretty)
endfunc

public func escape_text{value}
    return _xd_escape_text(value)
endfunc

public func tags{source}
    return _xd_tags(source)
endfunc
