# Sample corpus

Two unmodified source files, so the local stack and the tests have a corpus without
downloading anything (`python -m stepsolve_rag.ingest --sample`). Production reads the
full chapters listed in `../sources.py` at the same pinned commits.

| File | From | Licence |
|---|---|---|
| `openstax-m53656.cnxml` | OpenStax, *Calculus Volume 2*, 3.1 Integration by Parts: module `m53656` of [openstax/osbooks-calculus-bundle](https://github.com/openstax/osbooks-calculus-bundle) at commit `a1d4e43b56e53f7022f9eb04f727ee3b7d2c3ea3`. Read the book at <https://openstax.org/books/calculus-volume-2/pages/3-1-integration-by-parts>. | [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/) |
| `hefferon-cramer.tex` | Jim Hefferon, *Linear Algebra*, Topic: Cramer's Rule: `src/det/cramer.tex` of [jim.hefferon/linear-algebra](https://gitlab.com/jim.hefferon/linear-algebra) at commit `0109dfa629247fdccb71dc5b58625171b3f014ba`. The book: <https://hefferon.net/linearalgebra/>. | [CC BY-SA 2.5](https://creativecommons.org/licenses/by-sa/2.5/) (or the GNU FDL) |
