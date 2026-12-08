#!/usr/bin/env python3
"""Martian Explainer, standalone: explain a change by aspects into one self-contained HTML file.

  report.py start "<subject>" --target T --base B --head H [--diff-only]   (or a patch on stdin)
  report.py aspect DIR NN  < aspect.md      validate and save one aspect
  report.py build DIR [--open]              write DIR/report.html
  report.py selftest

Ports of martian-explainer's src/core/aspect.ts (format check) and src/core/diff.ts (diff parsing,
@diff resolution). Python 3.8+ stdlib only.
"""
import ast, base64, datetime, json, mimetypes, re, shutil, subprocess, sys, webbrowser
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = Path(".mex-report")
SNIPPET_CONTEXT = 2
NOISE = re.compile(
    r"(^|/)(package-lock\.json|yarn\.lock|pnpm-lock\.yaml|bun\.lockb?|Cargo\.lock|Gemfile\.lock|poetry\.lock"
    r"|composer\.lock|go\.sum|Package\.resolved|mix\.lock|flake\.lock)$|\.min\.(js|css)$|\.(snap|map)$")
FENCE = re.compile(r"^\s*(```|~~~)")


def die(msg):
    sys.exit(msg)


# ---------- diff ----------

def _unquote(name):
    # git C-quotes paths with non-ASCII/control chars: "a\303\251" -> aé
    return ast.literal_eval("b" + name).decode("utf-8", "replace") if name.startswith('"') else name


def _strip(name):
    n = _unquote(re.sub(r"\t.*$", "", name))
    return None if n == "/dev/null" else re.sub(r"^[ab]/", "", n)


def _header_paths(rest):
    mid = (len(rest) - 1) // 2
    if len(rest) % 2 == 1 and rest[mid] == " " and not rest.startswith('"'):
        a, b = _strip(rest[:mid]), _strip(rest[mid + 1:])
        if a is not None and a == b:
            return a, a
    m = re.match(r'^("(?:[^"\\]|\\.)*"|\S+(?: \S+)*?) ("(?:[^"\\]|\\.)*"|\S+(?: \S+)*)$', rest)
    return (_strip(m[1]) or m[1], _strip(m[2]) or m[2]) if m else (rest, rest)


def parse_diff(patch):
    """Unified git diff -> [{path, oldPath, status, binary, noise, add, del, hunks:[{header, lines:[[k, old, new, text]]}]}]"""
    files, lines, i = [], patch.split("\n"), 0
    while i < len(lines):
        if not lines[i].startswith("diff --git "):
            i += 1
            continue
        old, new = _header_paths(lines[i][len("diff --git "):])
        f = {"path": new, "oldPath": old, "status": "modified", "binary": False, "add": 0, "del": 0, "hunks": []}
        i += 1
        while i < len(lines) and not lines[i].startswith(("diff --git ", "--- ", "@@")):
            l = lines[i]
            if l.startswith("new file mode"): f["status"] = "added"
            elif l.startswith("deleted file mode"): f["status"] = "deleted"
            elif l.startswith("rename from "): f["status"], f["oldPath"] = "renamed", _unquote(l[12:])
            elif l.startswith("rename to "): f["path"] = _unquote(l[10:])
            elif l.startswith(("Binary files", "GIT binary patch")): f["binary"] = True
            i += 1
        if i < len(lines) and lines[i].startswith("--- "):
            o = _strip(lines[i][4:]); i += 1
            if i < len(lines) and lines[i].startswith("+++ "):
                n = _strip(lines[i][4:]); i += 1
                if o is None: f["status"] = "added"
                elif n is None: f["status"] = "deleted"
        while i < len(lines) and lines[i].startswith("@@"):
            m = re.match(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@(.*)$", lines[i])
            if not m: die(f"Bad hunk header: {lines[i]}")
            on, nn = int(m[1]), int(m[2])
            h = {"header": m[3].strip(), "lines": []}
            i += 1
            while i < len(lines) and not lines[i].startswith(("@@", "diff --git ")):
                l = lines[i]
                if l.startswith("\\") or (l == "" and i == len(lines) - 1):
                    i += 1
                    continue
                if l[:1] == "+": h["lines"].append(["add", None, nn, l[1:]]); nn += 1; f["add"] += 1
                elif l[:1] == "-": h["lines"].append(["del", on, None, l[1:]]); on += 1; f["del"] += 1
                else: h["lines"].append(["ctx", on, nn, l[1:]]); on += 1; nn += 1
                i += 1
            f["hunks"].append(h)
        f["noise"] = bool(NOISE.search(f["path"]))
        files.append(f)
    return files


def parse_ref(text):
    """`path`, `path:12`, `path:12-40` -> (path, from, to) or None."""
    t = text.strip()
    path, colon, rng = t.rpartition(":")
    if not colon:
        return (t, None, None) if t else None
    m = re.fullmatch(r"(\d+)(?:-(\d+))?", rng)
    if not m:
        return None if re.fullmatch(r"[\d-]*", rng) or not path else (t, None, None)
    return (path, int(m[1]), int(m[2] or m[1])) if path else None


def resolve_ref(files, ref):
    """The file index and only the hunks overlapping the range (plus context), or None when nothing matches."""
    path, lo, hi = ref
    idx = next((k for k, f in enumerate(files) if path in (f["path"], f["oldPath"])), None)
    if idx is None:
        return None
    f = files[idx]
    if lo is None:
        return {"file": idx, "hunks": f["hunks"]}
    side = 1 if f["status"] == "deleted" else 2
    hunks = []
    for h in f["hunks"]:
        hit = [j for j, l in enumerate(h["lines"]) if l[side] is not None and lo <= l[side] <= hi]
        if hit:
            hunks.append({"header": h["header"], "lines": h["lines"][max(0, hit[0] - SNIPPET_CONTEXT):hit[-1] + 1 + SNIPPET_CONTEXT]})
    return {"file": idx, "hunks": hunks} if hunks else None


# ---------- aspects ----------

def split_heading(src):
    lines = src.split("\n")
    idx = next((k for k, l in enumerate(lines) if l.strip()), None)
    if idx is not None and re.match(r"^#\s+", lines[idx]):
        return re.sub(r"^#\s+", "", lines[idx]).strip(), "\n".join(lines[idx + 1:]), idx + 1
    return "", src, 0


def split_summary(body):
    """At the first `---` that starts a paragraph, outside code. `---` right under text is a heading underline."""
    lines, fence, underline = body.split("\n"), False, None
    for k, l in enumerate(lines):
        if FENCE.match(l): fence = not fence
        if fence or not re.match(r"^\s*---+\s*$", l): continue
        if k == 0 or not lines[k - 1].strip():
            return "\n".join(lines[:k]), "\n".join(lines[k + 1:]), True, None
        if underline is None: underline = k
    return body, "", False, underline


def directives(text):
    """(kind, arg) for every @diff / ![](media/..) outside code fences."""
    fence = False
    for l in text.split("\n"):
        if FENCE.match(l): fence = not fence
        if fence: continue
        m = re.match(r"^@diff\s+(.+?)\s*$", l)
        if m: yield "diff", m[1]
        for m in re.finditer(r"!\[[^\]]*\]\((media/[^)\s]+)", l): yield "media", m[1]


def check_aspect(src, files, media_dir):
    """What keeps the aspect from showing as meant; empty when fine (aspect.ts checkAspect + reference checks)."""
    problems = []
    q, body, body_line = split_heading(src)
    if not q: problems.append('The first line must be the "# <question>" heading.')
    summary, details, sep, underline = split_summary(body)
    if not summary.strip() and not details.strip(): return problems
    if not sep and underline is not None:
        problems.append(f'Line {body_line + underline + 1}: "---" right under a line of text underlines it as a heading '
                        "and does not separate the summary from the details. Put an empty line before it.")
    elif not sep:
        problems.append('There is no "---" line between the summary and the details, so the main page cannot tell where '
                        'the summary ends. Put a line with "---", with empty lines around it, right after the summary '
                        '(even when there are no details). An aspect with nothing to show is the "# <question>" line alone.')
    elif not summary.strip():
        problems.append('The summary before the "---" line is empty; it is what the main page shows. Write it there.')
    for kind, arg in directives(body):
        if kind == "diff":
            ref = parse_ref(arg)
            if not ref: problems.append(f"@diff {arg}: not a `path`, `path:N` or `path:N-M` reference.")
            elif not resolve_ref(files, ref):
                problems.append(f"@diff {arg}: matches no changed lines of diff.patch. Use new-file line numbers "
                                "from the hunk headers (old ones for a deleted file) and a range that has changed lines.")
        elif not (media_dir / arg[len("media/"):]).is_file():
            problems.append(f"{arg} is referenced but not saved. Save it first, or drop the reference.")
    return problems


def blocks(text, files):
    """Details -> [{md}] / [{diff, ref}] blocks, splitting at @diff lines outside code."""
    out, prose, fence = [], [], False
    def flush():
        if "".join(prose).strip(): out.append({"md": "\n".join(prose)})
        prose.clear()
    for l in text.split("\n"):
        if FENCE.match(l): fence = not fence
        m = not fence and re.match(r"^@diff\s+(.+?)\s*$", l)
        ref = m and parse_ref(m[1])
        if ref:
            flush()
            out.append({"ref": m[1], "diff": resolve_ref(files, ref)})
        else:
            prose.append(l)
    flush()
    return out


def aspect_questions(prompt):
    return [l[3:].strip() for l in prompt.split("\n") if l.startswith("## ")]


# ---------- commands ----------

def git(*args, ok=(0,)):
    p = subprocess.run(["git", *args], capture_output=True, text=True, errors="replace")
    if p.returncode not in ok: die(f"git {' '.join(args)}: {p.stderr.strip()}")
    return p.stdout


def collect(base, head):
    if base == "MAIN":
        base = next((b for b in ("main", "master") if subprocess.run(["git", "rev-parse", "-q", "--verify", b], capture_output=True).returncode == 0), None)
        if not base: die("No main or master branch; pass --base explicitly.")
    flags = ["--no-color", "--no-ext-diff", "-M"]
    if head == "WORKTREE":
        patch = git("diff", *flags, git("merge-base", base, "HEAD").strip())
        for f in git("ls-files", "--others", "--exclude-standard", "-z").split("\0"):
            if f: patch += git("diff", *flags, "--no-index", "--", "/dev/null", f, ok=(0, 1))
        return patch
    return git("diff", *flags, f"{base}...{head}")


def cmd_start(a):
    patch = sys.stdin.read() if a.base is None else collect(a.base, a.head or "HEAD")
    if not patch.strip(): die("Nothing to review: the diff is empty.")
    d = ROOT / (a.target or re.sub(r"[^\w.-]+", "-", a.subject).strip("-") or "review")
    if d.exists(): shutil.rmtree(d)  # ponytail: one round per target; mex's incremental rounds are not ported
    (d / "aspects").mkdir(parents=True)
    (d / "media").mkdir()
    (d / "diff.patch").write_text(patch)
    (ROOT / ".gitignore").write_text("*\n")
    prompt_src = next(p for p in (Path(".mex/aspects.md"), HERE / "aspects.md") if p.is_file())
    qs = [] if a.diff_only else aspect_questions(prompt_src.read_text())
    if not a.diff_only: shutil.copy(prompt_src, d / "aspects.md")
    meta = {"subject": a.subject, "base": a.base, "head": a.head, "diffOnly": a.diff_only, "aspects": qs,
            "created": datetime.datetime.now().astimezone().isoformat(timespec="minutes")}
    (d / "meta.json").write_text(json.dumps(meta, indent=1))
    n = len(parse_diff(patch))
    print(f"Review directory: {d}\n{n} file(s) changed.")
    if a.diff_only:
        print("Diff only: no aspects. Run build now.")
        return
    print(f"Prompt: {d / 'aspects.md'} (from {prompt_src})\nAspects to write:")
    for k, q in enumerate(qs, 1): print(f"  {k:02d} {q}")


def cmd_aspect(a):
    d = Path(a.dir)
    meta = json.loads((d / "meta.json").read_text())
    if not 1 <= int(a.nn) <= len(meta["aspects"]): die(f"No aspect {a.nn}: there are {len(meta['aspects'])}.")
    src = sys.stdin.read()
    problems = check_aspect(src, parse_diff((d / "diff.patch").read_text()), d / "media")
    if problems: die("Not saved:\n- " + "\n- ".join(problems))
    (d / "aspects" / f"{int(a.nn):02d}.md").write_text(src)
    print(f"Saved aspect {int(a.nn):02d}.")


def data_uri(p):
    mime = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
    return f"data:{mime};base64,{base64.b64encode(p.read_bytes()).decode()}"


def cmd_build(a):
    d = Path(a.dir)
    meta = json.loads((d / "meta.json").read_text())
    files = parse_diff((d / "diff.patch").read_text())
    aspects, missing = [], []
    for k, q in enumerate(meta["aspects"], 1):
        p = d / "aspects" / f"{k:02d}.md"
        if not p.is_file():
            missing.append(f"{k:02d} {q}")
            continue
        src = p.read_text()
        question, body, _ = split_heading(src)
        summary, details, sep, _ = split_summary(body)
        if not summary.strip() and not details.strip(): continue  # nothing to show for this change
        problems = check_aspect(src, files, d / "media")
        aspects.append({"id": f"{k:02d}", "question": question or q, "problems": problems,
                        "summary": summary if sep and not problems else "",
                        "details": blocks(details if sep else body, files)})
    media = {f"media/{p.name}": data_uri(p) for p in sorted((d / "media").glob("*")) if p.is_file()}
    data = {**meta, "files": files, "aspects": aspects, "media": media}
    page = (HERE / "template.html").read_text()
    page = page.replace("{{TITLE}}", meta["subject"].replace("&", "&amp;").replace("<", "&lt;"))
    page = page.replace("/*MARKED*/", (HERE / "marked.min.js").read_text().replace("</script", "<\\/script"))
    page = page.replace("/*DATA*/", json.dumps(data).replace("</", "<\\/"))
    out = d / "report.html"
    out.write_text(page)
    for m in missing: print(f"warning: aspect {m} was never saved, it is left out")
    for x in aspects:
        for p in x["problems"]: print(f"warning: aspect {x['id']}: {p}")
    print(f"Report: {out.resolve()} ({out.stat().st_size // 1024} KB)")
    if a.open: webbrowser.open(out.resolve().as_uri())


def selftest():
    patch = ("diff --git a/src/a.ts b/src/a.ts\nindex 1..2 100644\n--- a/src/a.ts\n+++ b/src/a.ts\n"
             "@@ -1,3 +1,4 @@ fn\n one\n-two\n+TWO\n+three\n four\n"
             "diff --git a/my file.txt b/my file.txt\nnew file mode 100644\n--- /dev/null\n+++ b/my file.txt\n@@ -0,0 +1 @@\n+hi\n"
             "diff --git a/old.js b/new.js\nsimilarity index 100%\nrename from old.js\nrename to new.js\n")
    f = parse_diff(patch)
    assert [x["path"] for x in f] == ["src/a.ts", "my file.txt", "new.js"], f
    assert (f[0]["add"], f[0]["del"], f[1]["status"], f[2]["status"], f[2]["oldPath"]) == (2, 1, "added", "renamed", "old.js")
    assert f[0]["hunks"][0]["lines"][2] == ["add", None, 2, "TWO"]
    assert parse_ref("src/a.ts:2-3") == ("src/a.ts", 2, 3) and parse_ref("x:7") == ("x", 7, 7) and parse_ref("x:7-") is None
    assert resolve_ref(f, ("src/a.ts", 3, 3))["hunks"][0]["lines"][0][3] == "two"
    assert resolve_ref(f, ("src/a.ts", 40, 50)) is None and resolve_ref(f, ("nope", None, None)) is None
    ok = "# Q\n\nSummary.\n\n---\n\nDetails.\n@diff src/a.ts:2-3\n"
    assert check_aspect(ok, f, Path("/nonexistent")) == []
    assert check_aspect("# Q\n", f, Path("/x")) == []
    assert "underlines" in check_aspect("# Q\nSummary\n---\n", f, Path("/x"))[0]
    assert "no \"---\"" in check_aspect("# Q\n\nSummary only\n", f, Path("/x"))[0]
    assert "matches no" in check_aspect("# Q\n\nS\n\n---\n\n@diff src/a.ts:90\n", f, Path("/x"))[0]
    assert "not saved" in check_aspect("# Q\n\nS\n\n---\n\n![x](media/a.png)\n", f, Path("/x"))[0]
    assert check_aspect("# Q\n\nS\n\n---\n\n```\n@diff nope\n```\n", f, Path("/x")) == []
    b = blocks("Text\n@diff src/a.ts:2\nMore", f)
    assert [list(x) for x in b] == [["md"], ["ref", "diff"], ["md"]] and b[1]["diff"]["file"] == 0
    assert len(aspect_questions((HERE / "aspects.md").read_text())) == 9
    print("selftest ok")


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("start"); s.add_argument("subject"); s.add_argument("--target"); s.add_argument("--base")
    s.add_argument("--head"); s.add_argument("--diff-only", action="store_true"); s.set_defaults(fn=cmd_start)
    s = sub.add_parser("aspect"); s.add_argument("dir"); s.add_argument("nn"); s.set_defaults(fn=cmd_aspect)
    s = sub.add_parser("build"); s.add_argument("dir"); s.add_argument("--open", action="store_true"); s.set_defaults(fn=cmd_build)
    sub.add_parser("selftest").set_defaults(fn=lambda a: selftest())
    args = ap.parse_args()
    args.fn(args)
