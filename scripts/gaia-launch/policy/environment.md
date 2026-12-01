## The pixi environment (settled; do not reopen)

`pixi.lock` stays at lock format v6. This was settled on #275 and committed in c99d19e.

- The installed pixi (0.82.0), and every pixi from 0.69.0 to 0.82.0, rewrites the lock as format
  v7, a diff of about 26,000 lines. pixi 0.68.1 and older cannot fetch the conda-pypi mapping.
  This was tested on #275. Do not try other pixi versions.
- Never run `pixi lock`, `pixi add`, `pixi remove`, `pixi update` or `pixi upgrade` in the
  repository. The warning "the lock file ... uses an older format (v6)" is expected. Ignore it.
- To add a dependency:
  1. Copy `pixi.toml` and `pixi.lock` to a scratch directory. Edit `pixi.toml` there and run
     `pixi lock` there. That produces a v7 lock.
  2. `python scripts/splice_lock.py <repo pixi.lock> <scratch v7 lock> <out>` copies only the
     added package records into the v6 file.
  3. Copy the edited `pixi.toml` and `<out>` into the repository together. Do not call
     `pixi run` in the repository while one has changed and the other has not, because pixi
     re-solves and writes v7.
  4. Check with `pixi install --locked`, which fails if the lock does not satisfy the manifest.
- `splice_lock.py` stops with "solver removed/changed entries" if the new solve changes or
  removes any package already in the lock. That is a stopping condition: report it, do not
  edit the lock by hand.
- Upgrading pixi, migrating the lock to v7, or changing the Python or numpy pins is a human
  decision. A plan that needs one names it in its stopping_conditions.
