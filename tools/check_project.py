"""Static project audit: verifies that every template, stylesheet, script, endpoint and asset reference resolves.

Usage (from the project root):  python tools/check_project.py
Exit status is non-zero when a problem is found. No database or network access is required.
"""
import ast
import os
import re
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
TEMPLATES = os.path.join(ROOT, "templates")
STATIC = os.path.join(ROOT, "static")
SKIP_DIRS = {".venv", "venv", "__pycache__", ".git", "node_modules", "instance", "uploads"}

problems = []
notes = []


def walk(base, exts):
    for dp, dirs, files in os.walk(base):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for f in files:
            if f.endswith(exts):
                yield os.path.join(dp, f)


def read(path):
    with open(path, encoding="utf-8", errors="replace") as fh:
        return fh.read()


def rel(path):
    return os.path.relpath(path, ROOT).replace(os.sep, "/")


# ---------------------------------------------------------------- Python syntax + endpoint registry
py_files = list(walk(ROOT, (".py",)))
py_files = [p for p in py_files if "/tools/" not in rel(p) and "/migrations/" not in rel(p)]
endpoints = {"static"}
blueprints = {}
render_refs = []

for path in py_files:
    src = read(path)
    try:
        tree = ast.parse(src, filename=path)
    except SyntaxError as exc:
        problems.append(f"Python syntax error in {rel(path)}: {exc}")
        continue
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
            fn = node.value.func
            if getattr(fn, "id", getattr(fn, "attr", "")) == "Blueprint" and node.value.args:
                first = node.value.args[0]
                if isinstance(first, ast.Constant) and node.targets and isinstance(node.targets[0], ast.Name):
                    blueprints[node.targets[0].id] = first.value
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "render_template" and node.args:
            a = node.args[0]
            if isinstance(a, ast.Constant) and isinstance(a.value, str):
                render_refs.append((rel(path), a.value))

for path in py_files:
    try:
        tree = ast.parse(read(path))
    except SyntaxError:
        continue
    for node in ast.walk(tree):
        # Views shared between blueprints and registered in a loop: _SHARED = ((rule, endpoint, methods), ...)
        if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "_SHARED" for t in node.targets) and isinstance(node.value, ast.Tuple):
            found = re.search(r"(\w+)\.add_url_rule\(", read(path))
            owner = found.group(1) if found and found.group(1) in blueprints else None
            for entry in node.value.elts:
                if owner and isinstance(entry, ast.Tuple) and len(entry.elts) > 1 and isinstance(entry.elts[1], ast.Constant):
                    endpoints.add(f"{blueprints[owner]}.{entry.elts[1].value}")
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for dec in node.decorator_list:
                target = dec.func if isinstance(dec, ast.Call) else dec
                if isinstance(target, ast.Attribute) and target.attr in {"route", "get", "post", "put", "delete", "patch"}:
                    owner = getattr(target.value, "id", None)
                    if owner in blueprints:
                        endpoints.add(f"{blueprints[owner]}.{node.name}")
                    elif owner in {"app", "application"}:
                        endpoints.add(node.name)

# ---------------------------------------------------------------- templates
templates = {rel(p)[len("templates/"):]: p for p in walk(TEMPLATES, (".html", ".txt"))}

for src_file, name in render_refs:
    if name not in templates:
        problems.append(f"{src_file}: render_template('{name}') -> template not found")

STATIC_REF = re.compile(r"url_for\(\s*['\"]static['\"]\s*,\s*filename\s*=\s*['\"]([^'\"]+)['\"]")
ENDPOINT_REF = re.compile(r"url_for\(\s*['\"]([\w.]+)['\"]")
TEMPLATE_REF = re.compile(r"\{%-?\s*(?:extends|include|import|from)\s+['\"]([^'\"]+)['\"]")
STYLE_TAG = re.compile(r"<style\b", re.I)
STYLE_ATTR = re.compile(r"\sstyle\s*=\s*\"([^\"]*)\"", re.I)
CUSTOM_PROPERTIES_ONLY = re.compile(r"^\s*(?:--[\w-]+\s*:[^;]+;?\s*)+$")  # data-driven values passed to CSS as variables

template_ids = set()
for name, path in sorted(templates.items()):
    text = read(path)
    is_email = name.startswith("emails/")
    for ref in TEMPLATE_REF.findall(text):
        if ref not in templates:
            problems.append(f"templates/{name}: references missing template '{ref}'")
    for ref in STATIC_REF.findall(text):
        if "{{" in ref or "{%" in ref:
            continue
        if not os.path.exists(os.path.join(STATIC, ref)):
            problems.append(f"templates/{name}: static file not found: {ref}")
    for ep in ENDPOINT_REF.findall(text):
        if ep not in endpoints:
            problems.append(f"templates/{name}: url_for('{ep}') -> unknown endpoint")
    if not is_email:
        if STYLE_TAG.search(text):
            problems.append(f"templates/{name}: embedded <style> block")
        for attr in STYLE_ATTR.findall(text):
            if not CUSTOM_PROPERTIES_ONLY.match(attr):
                problems.append(f"templates/{name}: inline style attribute: {attr.strip()[:60]}")
        template_ids.update(re.findall(r"\bid\s*=\s*[\"']([\w-]+)[\"']", text))

for path in walk(ROOT, (".py",)):
    if "/tools/" in rel(path) or "/migrations/" in rel(path):
        continue
    for ep in re.findall(r"url_for\(\s*[\"']([\w.]+)[\"']", read(path)):
        if ep not in endpoints:
            problems.append(f"{rel(path)}: url_for('{ep}') -> unknown endpoint")

# ---------------------------------------------------------------- static assets
referenced_static = set()
for name, path in templates.items():
    referenced_static.update(r for r in STATIC_REF.findall(read(path)) if "{{" not in r)
for p in walk(STATIC, (".css",)):
    for url in re.findall(r"url\(\s*['\"]?(?!data:|https?:|#)([^'\")]+)", read(p)):
        target = os.path.normpath(os.path.join(os.path.dirname(p), url.split("?")[0].split("#")[0]))
        if not os.path.exists(target):
            problems.append(f"{rel(p)}: url({url}) not found")

orphans = [rel(p)[len("static/"):] for p in walk(STATIC, (".css", ".js"))
           if rel(p)[len("static/"):] not in referenced_static]
for o in orphans:
    notes.append(f"static/{o} is not linked by any template")

# ---------------------------------------------------------------- JS element ids
js_ids = {}
for p in walk(STATIC, (".js",)):
    for i in re.findall(r"getElementById\(\s*['\"]([\w-]+)['\"]", read(p)):
        js_ids.setdefault(i, rel(p))
for name, path in templates.items():
    for blk in re.findall(r"<script[^>]*>(.*?)</script>", read(path), re.S | re.I):
        for i in re.findall(r"getElementById\(\s*['\"]([\w-]+)['\"]", blk):
            js_ids.setdefault(i, f"templates/{name}")
for i, src in sorted(js_ids.items()):
    if i not in template_ids:
        notes.append(f"{src}: getElementById('{i}') has no matching id in any template (may be created dynamically)")

print(f"Python files parsed : {len(py_files)}")
print(f"Endpoints registered: {len(endpoints)}")
print(f"Templates checked   : {len(templates)}")
print(f"Render calls checked: {len(render_refs)}")
if notes:
    print("\nNotes:")
    for n in notes:
        print("  -", n)
if problems:
    print(f"\n{len(problems)} problem(s):")
    for p in problems:
        print("  x", p)
    sys.exit(1)
print("\nOK: no broken references found.")
