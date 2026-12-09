"""Splice the packages a pixi>=0.69 solve ADDED (lock format v7) into the original v6 pixi.lock.

Why: every pixi that can still solve this manifest (0.69.0 .. 0.82.0 tried) rewrites the lock as format v7, a
~26 000-line diff. pixi <= 0.68.1 keeps v6 but fails to fetch the conda-pypi mapping. This script copies ONLY the
added records, verbatim from the solver's output (url, sha256, md5, depends, license, size, timestamp), into the v6
file. The one v7-only key dropped is `run_exports: {}`. Nothing is typed by hand.

usage: python splice_lock.py ORIG_V6 SOLVED_V7 OUT [--replace NAME ...]

--replace NAME lets the solve change the package NAME, and only NAME: its environment lines and its record are
replaced by the solver's, verbatim, in place (added 2026-12-07 for the codameter 0.1.0 -> 0.4.0 upgrade, task C of
the overnight run; AI-assisted, Claude). Any other removed or changed entry still stops the script.
Verify afterwards with lockdiff.py and `pixi install --locked` (which fails if the lock does not satisfy the manifest).
Scratch tool for issue #275 (AI-assisted, Claude).
"""
import re
import sys

PLATS = ("linux-64", "osx-64", "osx-arm64")
SUBDIR_ORDER = {"linux-64": 0, "osx-64": 1, "osx-arm64": 2, "noarch": 3}


def split(path):
    lines = open(path).read().split("\n")
    i = lines.index("packages:")
    return lines[:i], lines[i + 1:]


def records(body):
    recs, cur = [], None
    for ln in body:
        if ln.startswith("- "):
            cur = [ln]
            recs.append(cur)
        elif cur is not None and ln != "":
            cur.append(ln)
    return recs


def rec_url(rec):
    return rec[0].split(": ", 1)[1]


def rec_name(rec):
    if rec[0].startswith("- conda:"):
        fn = rec_url(rec).rsplit("/", 1)[1]
        return re.sub(r"\.(conda|tar\.bz2)$", "", fn).rsplit("-", 2)[0].lower()
    for ln in rec:
        if ln.startswith("  name: "):
            return ln.split(": ", 1)[1].lower()
    raise ValueError(rec[0])


def env_urls(head):
    """platform -> list of (line_index, line) for that platform's entries in the environments section."""
    out, plat = {}, None
    for i, ln in enumerate(head):
        m = re.match(r"^      ([a-z0-9-]+):$", ln)
        if m:
            plat = m.group(1)
            out[plat] = []
        elif plat and ln.startswith("      - "):
            out[plat].append((i, ln))
    return out


def env_name(ln, recs_by_url):
    """Package name of an environment line; a pypi line is named through its record."""
    kind, url = ln.strip()[2:].split(": ", 1)
    return rec_name(["- conda: " + url]) if kind == "conda" else rec_name(recs_by_url[url])


def replace_named(oh, o_recs, o_env, s_env, s_recs, names):
    """Swap, in place, every environment line and record of the packages ``names`` that the solve changed,
    for the solver's own line and record. Returns the (old url, new url) pairs."""
    o_by_url = {rec_url(r): r for r in o_recs}
    pairs = {}
    for plat in PLATS:
        old_set = {ln for _, ln in o_env[plat]}
        new_set = {ln for _, ln in s_env[plat]}
        for i, ln in o_env[plat]:
            if ln in new_set or env_name(ln, o_by_url) not in names:
                continue
            name, kind = env_name(ln, o_by_url), ln.strip().split(": ", 1)[0]
            cand = [sl for sl in new_set - old_set
                    if sl.strip().split(": ", 1)[0] == kind and env_name(sl, s_recs) == name]
            assert len(cand) == 1, f"no unique replacement for {name} on {plat}: {cand}"
            old_url, new_url = ln.split(": ", 1)[1], cand[0].split(": ", 1)[1]
            assert pairs.setdefault(old_url, new_url) == new_url, f"{old_url} maps to two urls"
            oh[i] = cand[0]
    for old_url, new_url in pairs.items():
        j = next(k for k, r in enumerate(o_recs) if rec_url(r) == old_url)
        o_recs[j] = [ln for ln in s_recs[new_url] if ln != "  run_exports: {}"]
    return sorted(pairs.items())


def main(orig, solved, outp, replace=()):
    oh, ob = split(orig)
    sh, sb = split(solved)
    o_env, s_env = env_urls(oh), env_urls(sh)
    o_recs, s_recs = records(ob), {rec_url(r): r for r in records(sb)}
    if replace:
        for old_url, new_url in replace_named(oh, o_recs, o_env, s_env, s_recs, {n.lower() for n in replace}):
            print(f"replaced {old_url} -> {new_url}")
        o_env = env_urls(oh)
    have = {rec_url(r) for r in o_recs}

    inserts = []  # (line index in oh, new line)
    new_urls = []
    for plat in PLATS:
        old = {ln for _, ln in o_env[plat]}
        for _, ln in s_env[plat]:
            if ln in old:
                continue
            assert ln.startswith("      - conda: "), ln
            url = ln.split(": ", 1)[1]
            name = rec_name(["- conda: " + url])
            pos = None
            for i, eln in o_env[plat]:
                if not eln.startswith("      - conda: "):
                    pos = i
                    break
                if rec_name(["- conda: " + eln.split(": ", 1)[1]]) > name:
                    pos = i
                    break
            if pos is None:
                pos = o_env[plat][-1][0] + 1
            inserts.append((pos, ln))
            if url not in new_urls:
                new_urls.append(url)
        gone = old - {ln for _, ln in s_env[plat]}
        assert not gone, f"solver removed/changed entries on {plat}: {sorted(gone)[:5]}"
    for pos, ln in sorted(inserts, key=lambda t: t[0], reverse=True):
        oh.insert(pos, ln)

    def key(rec):
        url = rec_url(rec)
        sub = url.rsplit("/", 2)[1] if rec[0].startswith("- conda:") else "~"
        return (rec_name(rec), SUBDIR_ORDER.get(sub, 9))

    for url in new_urls:
        assert url not in have
        rec = [ln for ln in s_recs[url] if ln != "  run_exports: {}"]
        k = key(rec)
        idx = next((i for i, r in enumerate(o_recs) if key(r) > k), len(o_recs))
        o_recs.insert(idx, rec)
    out = oh + ["packages:"] + [ln for r in o_recs for ln in r] + [""]
    open(outp, "w").write("\n".join(out))
    print(f"spliced {len(new_urls)} package records, {len(inserts)} environment entries -> {outp}")


if __name__ == "__main__":
    args = sys.argv[1:]
    names = [args[i + 1] for i, a in enumerate(args) if a == "--replace"]
    pos = [a for i, a in enumerate(args) if a != "--replace" and (i == 0 or args[i - 1] != "--replace")]
    main(*pos[:3], replace=names)
