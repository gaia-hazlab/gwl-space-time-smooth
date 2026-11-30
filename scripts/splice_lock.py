"""Splice the packages a pixi>=0.69 solve ADDED (lock format v7) into the original v6 pixi.lock.

Why: every pixi that can still solve this manifest (0.69.0 .. 0.82.0 tried) rewrites the lock as format v7, a
~26 000-line diff. pixi <= 0.68.1 keeps v6 but fails to fetch the conda-pypi mapping. This script copies ONLY the
added records, verbatim from the solver's output (url, sha256, md5, depends, license, size, timestamp), into the v6
file. The one v7-only key dropped is `run_exports: {}`. Nothing is typed by hand.

usage: python splice_lock.py ORIG_V6 SOLVED_V7 OUT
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


def main(orig, solved, outp):
    oh, ob = split(orig)
    sh, sb = split(solved)
    o_env, s_env = env_urls(oh), env_urls(sh)
    o_recs, s_recs = records(ob), {rec_url(r): r for r in records(sb)}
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
    main(*sys.argv[1:4])
