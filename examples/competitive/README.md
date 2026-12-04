# Competitive Programming in Kizu

Each file is a complete Kizu v0.22.0+ submission. Feed the program input on
stdin and read the answer on stdout. Indices are zero-based, ranges are
half-open, and sums, values, and path lengths must fit in `i64`.

```sh
kizu run --opt examples/competitive/01_fast_io.kizu < input.txt
```

| Program | Input | Output |
| --- | --- | --- |
| [Fast I/O](01_fast_io.kizu) | Positive `n`, then `n` integers | Sum, minimum, and maximum on one line |
| [Sort and binary search](02_sort_bsearch.kizu) | `n q`, then `n` words and `q` query words | For each query, the number of distinct words strictly below it in byte order |
| [Map and prefix sums](03_map_prefix_sum.kizu) | `n q`, then `n` integers and `q` triples `l r x` | Sum over `[l, r)` and frequency of `x` in the whole array |
| [Disjoint set union](04_dsu.kizu) | `n q`, then `q` operations `0 a b` (union) or `1 a b` (query) | `1` for connected pairs and `0` otherwise |
| [Grid BFS](05_bfs_grid.kizu) | `h w`, then `h` rows with one `S`, one `G`, open cells `.`, and walls `#` | Fewest four-direction moves from `S` to `G`, or `-1` |
| [Dijkstra](06_dijkstra.kizu) | `n m source target`, then `m` directed edges `from to weight` with nonnegative weights | Shortest distance to `target`, or `-1` |
| [Segment tree](07_segtree.kizu) | `n q`, then `n` integers and `q` operations `0 i x` (assign) or `1 l r` (sum) | Sum over each queried `[l, r)` |
| [0–1 knapsack](08_dp_knapsack.kizu) | `n capacity`, then `n` pairs `weight value` with nonnegative weights | Maximum value within capacity with each item available once |
| [Modular combinations](09_mod_comb.kizu) | `limit q`, then `q` pairs `n k` with `0 ≤ n ≤ limit < 998244353` | `nCr` modulo `998244353`, or `0` if `k` is outside `[0, n]` |

To reuse helpers across local solutions, put them in a package with a `kizu.toml`.
In an application package, declare the library under `[dependencies.<name>]` with its path or pinned URL.
For a single source file, run `kizu run --package <package-dir> solution.kizu` to import a local package.
Run `kizu fetch` from the application package before building with remote dependencies.
