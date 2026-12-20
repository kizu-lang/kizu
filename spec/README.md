# spec

実装より先に決めておく仕様と、その性質の証明です。Lean 4 で書き、実行できる
関数として定義するので、同じ file が trace も吐きます。

```
spec/Ledger.lean                  帳簿: 送金の意味、総和保存と再送の冪等性の証明、trace 生成
spec/Agreement.lean               契約: 状態と事象の遷移表、終了の吸収性などの証明、trace 生成
spec/Tls.lean                     TLS 1.3 の handshake: std::tls から生成した遷移表、順序の証明、trace 生成
spec/tls_machine.kizu             std::tls の全組を読んで表を JSON で出す program
spec/CoreSafety.lean              Core メモリ安全性: compiler::ownership_model から生成した借用競合表・resource ライフサイクル表・region 互換表、任意深さ multi-root region/階層 field path MVS/lexical freeze/linear resource/errdefer の健全性証明、fixture 生成
spec/ownership_machine.kizu       compiler::ownership_model の全組を読んで表を JSON で出す program
scripts/machine-lean              その JSON を spec/Tls.lean や spec/CoreSafety.lean の生成の block に書く道具
spec/tls_client.tla, tls_server.tla  同じ JSON から scripts/machine-tla が作る TLA+ の機械
spec/tls_*_properties.tla         その機械が守る性質(手書き)と、TLC に渡す `.cfg`
spec/registry.txt                 表の生成・鮮度検査、TLC の検査、Lean の trace の登録(下の「登録」)
spec/mem/                         std::mem::Slab の slab・segment 状態機械(slot 会計、class 間の slab 再利用、空 segment の保持上限、trim と deinit の回収)の素の TLA+ 仕様と 4 mutant の TLC 検査
spec/core/                        Kizu v1.0 Core(region・MVS 排他・lexical freeze・制御フロー・linear resource)の素の TLA+ 仕様と 6 mutant の TLC 検査
spec/ir/                          internal/ir の slot 判定・index check・defer 配置の Quint モデルと、lowerer に当てるプログラムの生成(README.md)
spec/ownership/                   ownership checker の Quint モデルと、checker に当てるプログラムの生成(README.md)
spec/unsafecap/                   `unsafe` マーカー検査の Quint モデルと、checker に当てるプログラムの生成(README.md)
spec/cimport/                     C header import の Quint モデルと、importer と checker に当てるプログラムの生成(README.md)
spec/lean-toolchain               elan が読む Lean の版
examples/fixtures/*_trace.json    生成した trace(checked in)
examples/*_conformance.kizu       trace を実装に流して食い違う手を名指しする program
```

`Agreement.lean` は遷移表そのものが仕様で、表に無い事象は refused として状態を
変えません。証明は `ended_absorbing`(終了した契約は何を送っても終了のまま)、
`active_only_by_acceptance`(active になるのは offered からの accept か suspended
からの resume だけ)、`terminate_needs_agreement`(terminate が効くのは active か
suspended だけ)です。

`Tls.lean` は RFC 8446 §A.1 の client と §A.2 の server の状態機械です。client では、
表に無い message は
`unexpected_message` で接続を閉じ(`refusal_closes`)、閉じた接続には何も起きず
(`closed_absorbing`)、connected になるのは待っていた `Finished` によってだけ
(`connected_only_by_finished`)、application data は connected でだけ受け取り
(`data_needs_connection`)、`CertificateVerify` は `Certificate` の後にだけ来ます
(`verify_needs_certificate`、`certificate_first`)。server は同じ形の性質を
`server_` で始まる名前で持ちます。

`Tls.lean` の表は手で書きません。`-- BEGIN GENERATED` と `-- END GENERATED` の間は
`std::tls` の `advance` と `advance_server` の全組から作るので、証明は実際に動く表に
ついてのものです。`just selfhost` は生成器を `-check` で回し、block と TLA+ の機械が今の
`std::tls` と同じことを Lean 無しで確かめ、定理は手で書いたままなので、性質を壊す
変更は `lean` で落ちます。その代わり、RFC と
照らす独立した表ではなくなりました。誤った変更を止めるのは定理の範囲までです。
`examples/tls_conformance.kizu` が trace を流します。

仕様が持つのは 3 つです。**定義**(`Ledger.lean` なら `Book.post`: 1 件の送金が
状態をどう変え、どの結果を返すか)、**性質の証明**(`total_reachable`: 到達可能な
すべての状態で残高の総和は開始時のまま。`retry_after`: 一度適用した送金は、間に
何件挟んでも再送は duplicate で状態を変えない)、**trace**(`main`: 乱択した列に
対して仕様が返す結果と各手の後の状態)。

実装側は trace を読んで 1 手ずつ進め、結果と残高を仕様と比べます。証明が保証する
のは仕様の性質で、実装がその仕様に従うことは trace の範囲での検査です。
食い違いは「どの trace の何手目で、何を期待し、何が返ったか」まで出ます。

trace は checked in なので、example を走らせるのに Lean は要りません。仕様を
変えた人だけが作り直します。

```sh
just spec-table        # 登録した表の program を読んで Lean の block と TLA+ の機械を作り直し、spec-verify tls を流す
just spec-verify       # 登録した TLC の検査を全部流す(tlc か nix が要る)
just spec-verify tls   # 対象を名指しする(tls、core、http2、http3、quic、sync、mem)
just spec-sync         # spec-verify sync と同じ。spec-core、spec-http2、spec-http3、spec-quic も同じ形
just spec-trace        # 登録した trace を lean --run で作り直す
just spec-ir        # internal/ir モデルの quint test と性質の探索、compiler/tests/mbt の fixture の再生成
just spec-ownership # ownership モデルの quint test と健全性の探索、compiler/tests/mbt の fixture の再生成
just spec-unsafecap # unsafe マーカーモデルの quint test、健全性と mutant の探索、compiler/tests/mbt の fixture の再生成
just spec-cimport   # C header import モデルの quint test、健全性と mutant の探索、compiler/tests/mbt の fixture の再生成
```

`just selfhost` も CI も Lean、Quint、TLC を動かしません。対応する箇所を変えた人が手元で回します
(`AGENTS.md`)。

Lean と TLA+ は役割が違います。Lean は上限のない列について証明し、TLC は
破れた時にそこへ至る手順を反例で出します。`spec-verify` は `.tla` を TLC に直接
渡して、到達できる全部の状態を調べます。`tlc` は `PATH` のものか nixpkgs の `tlaplus`
(JDK 同梱)を使い、どちらも無ければ失敗します。Quint を経由しないので npx も Apalache も
要りません。生成する `.tla` は `TypeOK` を持つ素の TLA+ なので、TLAPS で証明を足せる
形です。`Connected` に届かない機械は `Connected` についての性質を素通りするので、
`notConnected` が破れなければ検査は失敗します。`spec/core`、`spec/http2`、`spec/http3`、
`spec/quic`、`spec/sync`、`spec/mem` も同じ経路で、全到達状態の性質、到達性 witness、1 規則ずつ外した
mutant(`.cfg`)の反例検出まで確かめます。

## 登録

表から作るもの、TLC の検査、Lean の trace は `spec/registry.txt` の 1 か所に 1 行ずつ
書きます。1 列目が種類、2 列目が対象の名前で、残りは種類ごとに次のとおりです。

| 種類 | 残りの列 | 意味 |
| --- | --- | --- |
| `table` | `kizu run` の引数 | `std::machine` の表を JSON で出す program |
| `lean` | `.lean` と block 名… | 同じ対象の表から `scripts/machine-lean` が書く block |
| `tla` | `.tla`… | 同じ対象の表から `scripts/machine-tla` が書く機械 |
| `holds` | `.tla` と `.cfg` | `.cfg` の性質が全到達状態で成り立つ |
| `reaches` | `.tla`、`.cfg`、witness | `.cfg` の `INVARIANTS` を witness だけにすると破れる(その状態に届く) |
| `breaks` | `.tla`、mutant の `.cfg`、性質 | mutant でその invariant か temporal property が破れる |
| `trace` | `.lean` と出力 | `lean --run` が書く trace |

`scripts/spec-tables.sh`(`just spec-table`、`-check` 付きで `scripts/check-sources.sh`)は
`table` ごとに program を 1 回走らせ、同じ対象の `lean` と `tla` に流します。表の program が
無い `lean` / `tla`、何も作らない `table` は登録の誤りとして落ち、表の組の欠け・古い block は
生成器が落とします。`scripts/spec-verify.sh`(`just spec-verify [対象…]`)は `holds`、
`reaches`、`breaks` を流し、性質違反、届かない witness、反例の出ない mutant、存在しない
file、名指しした対象に検査が無いことのどれでも失敗します。

新しい機械を足すときは、表を出す program と性質の `.tla` / `.cfg` を書き、`registry.txt` に
`table`、`lean` / `tla`、`holds`、`reaches`(、`breaks`、`trace`)の行を足して
`just spec-table` を流します。鮮度検査は `just selfhost` が `scripts/check-sources.sh` から
自動で拾います。

```sh
$ just spec-verify tls
tls holds tls_client_properties: 1620 states generated, 132 distinct states found, 0 states left on queue.
tls reaches tls_client_properties notConnected: violated
tls holds tls_server_properties: 594 states generated, 63 distinct states found, 0 states left on queue.
tls reaches tls_server_properties notConnected: violated
```

`lean` は [elan](https://github.com/leanprover/elan) が `spec/lean-toolchain` の版を
用意します。Mathlib は使いません。
