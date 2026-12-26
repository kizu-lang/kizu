# spec

実装より先に決めておく形式仕様と、その性質の証明・モデル検査・MBT です。
すべて純 Kizu 製ツール [koto](https://github.com/kizu-lang/koto) の単一形式(`.koto`)で記述しており、
Lean 4・TLC (JVM)・Quint (Node/Apalache) への外部依存はありません。

```
spec/ledger.koto                  帳簿: 送金の意味、総和保存と再送の冪等性の CIC 証明、trace 生成
spec/agreement.koto               契約: 状態と事象の遷移表、終了の吸収性などの CIC 証明、trace 生成
spec/tls.koto                     TLS 1.3 の handshake: 生成テーブルを用いた順序の CIC 証明、trace 生成
spec/tls_client_table.koto        std::tls から生成した client CIC テーブル
spec/tls_server_table.koto        std::tls から生成した server CIC テーブル
spec/tls_machine.kizu             std::tls の全組を読んで表を JSON で出す program
spec/core_safety.koto             Core メモリ安全性: borrow/resource/region テーブルを用いた CIC 証明、fixture 生成
spec/borrow_table.koto            compiler::ownership_model から生成した借用競合 CIC テーブル
spec/resource_table.koto          compiler::ownership_model から生成した resource ライフサイクル CIC テーブル
spec/region_table.koto            compiler::ownership_model から生成した region 互換 CIC テーブル
spec/ownership_machine.kizu       compiler::ownership_model の全組を読んで表を JSON で出す program
scripts/machine-koto/main.kizu    std::machine JSON から spec/cic `.koto` テーブルを生成・鮮度検査する純 Kizu ツール(オフライン)
spec/tls_client_machine.koto      std::tls から生成した client 状態機械
spec/tls_server_machine.koto      std::tls から生成した server 状態機械
spec/tls_client.koto, tls_server.koto  TLS 状態機械の性質(手書き、`include` で生成機械を参照)
spec/suite.txt                    全 95 件のモデル検査(holds / reaches / breaks)マニフェスト
spec/registry.txt                 表の生成・鮮度検査、CIC 証明、trace 生成、suite の登録
spec/mem/slab.koto                std::mem::Slab の状態機械モデルと 4 mutant
spec/core/kizu_core_v1.koto       Kizu v1.0 Core(region・MVS 排他・lexical freeze・制御フロー・linear resource)モデルと 6 mutant
spec/http2/h2_connection.koto     HTTP/2 接続状態機械モデルと 4 mutant
spec/http3/h3_connection.koto     HTTP/3 接続状態機械モデルと 4 mutant
spec/quic/quic_transport.koto     QUIC トランスポートモデルと 3 mutant
spec/sync/*.koto                  同期プリミティブ 7 種の状態機械モデルと 19 mutant
spec/ir/                          internal/ir の slot 判定・index check・defer 配置の koto モデルと MBT (README.md)
spec/ownership/                   ownership checker の koto モデルと MBT (README.md)
spec/unsafecap/                   `unsafe` マーカー検査の koto モデルと MBT (README.md)
spec/cimport/                     C header import の koto モデルと MBT (README.md)
scripts/koto-rev.txt              koto のピン留めリビジョン
scripts/ensure-koto.sh            `target/koto/bin/koto` へのセルフビルド・キャッシュ起動
examples/fixtures/*_trace.json    生成した trace (checked in)
examples/*_conformance.kizu       trace を実装に流して食い違う手を名指しする program
```

## 実行方法

```sh
just spec-table        # 登録した表の program から `.koto` テーブルを作り直し、spec-verify tls を流す
just spec-verify       # spec/suite.txt の全 95 チェックを koto suite で流す
just spec-verify tls   # 対象を名指しする(tls、core、http2、http3、quic、sync、mem)
just spec-sync         # spec-verify sync と同じ。spec-core、spec-http2、spec-http3、spec-quic、spec-mem も同じ形
just spec-prove        # 登録した CIC 証明 4 ファイル(計 87 定理、0 公理)を koto prove で検証する
just spec-trace        # 登録した trace を koto eval-cic で作り直す
just spec-ir           # internal/ir モデルの koto test / sim / mutant 検査と fixture 再生成
just spec-ownership    # ownership モデルの koto test / sim と fixture 再生成
just spec-unsafecap    # unsafe マーカーモデルの koto test / sim / mutant 検査と fixture 再生成
just spec-cimport      # C header import モデルの koto test / sim / mutant 検査と fixture 再生成
just spec-all          # 上記すべてを一括実行する
```

`koto` バイナリは `scripts/ensure-koto.sh` が `scripts/koto-rev.txt` の固定コミットを取得し stage1 の `kizu` で
`target/koto/bin/koto` へビルド・キャッシュします。手元のバイナリを使う場合は `KOTO=/path/to/koto`
(必要なら `KOTO_LIB_DIR=/path/to/koto/lib`)を指定してください。

`just selfhost`(`scripts/check-sources.sh`)はネットワークも `koto` バイナリも使わず、純 Kizu の
`scripts/machine-koto/main.kizu` で `spec/tls_*_machine.koto`・`spec/tls_*_table.koto`・`spec/{borrow,resource,region}_table.koto` の
鮮度検査(`-check`)と単体テストだけを実行します。`scripts/machine-koto/main.kizu` の出力は `koto import-machine` と
バイト完全一致します。

## 登録 (`spec/registry.txt`)

| 種類 | 残りの列 | 意味 |
| --- | --- | --- |
| `table` | `kizu run` の引数 | `std::machine` の表を JSON で出す program |
| `koto-spec` | `machine-koto --format spec` の引数 | 同じ対象の表から生成する状態機械 `.koto` |
| `koto-cic` | `machine-koto --format cic` の引数 | 同じ対象の表から生成する CIC テーブル `.koto` |
| `prove` | `.koto` | `koto prove` で検証する CIC 証明モジュール |
| `trace` | `.koto`、式、出力 JSON | `koto eval-cic` で生成する適合テスト用 trace / fixture |
| `suite` | `spec/suite.txt` | `koto suite` で検証するモデル検査対象 |

`spec/suite.txt` の各行は `holds` / `reaches` / `breaks` で全到達状態の性質、到達性 witness、
1 規則ずつ外した mutant の反例検出を宣言します。`koto` はコンテンツハッシュキャッシュを持つため、
変更のないモデルの再検証は数ミリ秒で完了します。
