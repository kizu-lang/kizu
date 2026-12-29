# C ヘッダ取り込みのモデルと回帰検査

cimport は C ヘッダを直接読み、監査して保存できる Kizu 宣言を標準出力に書く。
互換コマンド import-c-header も同じ処理を使う。C コンパイラや前処理プロセスは起動しない。
include 先は展開せず、リンク先は利用側で指定する。

```sh
kizu cimport api.h --report json > bindings.kizu 2> report.json
```

| 終了値 | 状態 | 標準出力 |
| --- | --- | --- |
| 0 | complete | 対応する全宣言 |
| 3 | partial | 検査に通った宣言だけ。全件を拒否した場合は空 |
| 1 | fatal | 空。入力の読み込み、字句境界、条件分岐、生成物の検査などの失敗 |
| 2 | 引数エラー | 空 |

標準エラーは通常、警告とエラーだけを表示する。--report json では情報診断を含む
スキーマ 1 の JSON オブジェクトを 1 個書く。counts は出力宣言数、スキップ数、改名数、
opaque 数を持つ。直接入力の target は native、opaque 数は 0。
diagnostics は入力順で、コード、重大度、処理、理由、宣言の種類と名前、ファイル、
1 始まりの行と列、0 始まりのバイト範囲、依存経路と関連位置を持つ。
renames は各フィールドや引数の変更前後の名前と所属宣言を記録する。

## 変換規則

1. lexer が文字列、文字定数、コメント、継続行、括弧の対応を識別する。区切りを確定できない入力や解釈できない前処理状態では全体を停止する。
2. declarator が名前と型の結合順を解析する。model は宣言、型、関数シグネチャ、定数式の範囲を領域内の配列と ID で表す。
3. resolve がタグと typedef を別に解決し、型の識別、完全なレイアウト、定数値の依存辺を作る。値の循環は拒否し、ポインタでの相互参照は許可する。constants は列挙子を一時領域で評価し、列挙全体に成功したときだけ確定する。
4. 未対応宣言から逆向きの辺をたどって拒否を伝播する。同じ prototype は統合し、矛盾する prototype は同じ外部名の全件を拒否する。独立した宣言は残す。
5. emit は外部名をそのまま保ち、引数とフィールドの明示名を先に予約する。無名引数には p1、p2 などを使い、予約語には下線、衝突には番号を足す。生成宣言を整列して整形し、構文、型、所有権をプロセス内で検査してから出力する。

| 入力 | 出力または代表的な診断 |
| --- | --- |
| 関数、完全な平坦レコード | extern "c" fn、extern "c" struct |
| typedef、enum、整数のオブジェクト形式マクロ | 使用位置で型を解決、列挙子と整数定数は pub const |
| ビットフィールド、union、配列、関数ポインタ、可変長引数 | E_BITFIELD、E_UNION、E_ARRAY、E_FUNCTION_POINTER、E_VARIADIC |
| 属性、関数本体、未対応型、不完全型 | E_ATTRIBUTE、E_INLINE、E_UNSUPPORTED_TYPE、E_INCOMPLETE_TYPE |
| 型・レイアウト・定数の欠落、値の循環 | E_DEPENDENCY_TYPE、E_DEPENDENCY_LAYOUT、E_DEPENDENCY_CONSTANT、E_LAYOUT_CYCLE |
| 外部名の表現不能、重複、矛盾 | E_SYMBOL_NAME、E_DUPLICATE_SYMBOL、E_CONFLICTING_PROTOTYPE |
| 不正な列挙子や整数式 | E_ENUM_VALUE、E_MACRO_VALUE |
| include、ガード、空・関数形式・非整数リテラルのマクロ、restrict、改名、統合 | I_ で始まる情報診断。これだけでは部分成功にしない |

型幅は従来の直接入力の範囲に限る。引数のポインタは非 nullable、戻り値とフィールドの
最外ポインタは nullable。各段の const を保持し、値渡しの最外修飾子を除く。
volatile の参照先は拒否する。未対応レコードをポインタ経由で使う宣言も除外する。
配列、コールバック、opaque 型、ターゲット別 ABI、外部前処理は生成対象に含めない。

## モデルの検査

cimport.koto は宣言ごとの処理、理由、依存先、変換した型を記録し、出力と診断を別に予測する。
呼び出し側のエラーがある場合や一部の宣言を拒否した場合も、残った宣言の検査を続ける。

| 性質 | 検査内容 |
| --- | --- |
| declsTrue、noWriteThroughConst、noNullLaundering、noUnmarkedCall | C 型と出力の一致、書き込み権限、NULL の扱い、unsafe の要否 |
| completeDependencies、noPartialRecord | 完全な依存先の存在、フィールドの脱落防止 |
| skipIsolation、honestDiagnostics | 独立宣言の保持、拒否理由と診断の一致 |
| uniqueSymbols、deterministicOutput | 宣言名と引数名の一意性、同じ設定での出力の一致 |

const の段を潰す、volatile を捨てる、戻り値を非 nullable にする、unsafe を省く、
符号を変える既存 5 mutant に加え、DropBitfield、KeepBrokenDependency、
StopOnFirstSkip、HideSkip がそれぞれ対応する性質を破ることを検査する。
探索は有限サンプルで、全入力に対する証明ではない。

## 再生成と再生

```sh
just spec-cimport
just selfhost
```

- 前者は固定版の Koto を用意し、cimport_test.koto のテスト、4 モード各 3,000 件と依存関係 32 件の探索、9 mutant の反例検査、fixture の再生成を行う。
- regressions.koto は旧 420 件と 426 件の共通 2 件を除いた 844 件を、ヘッダと任意の呼び出し側の組で保持する。型の修飾子は const が 1、volatile が 2、restrict が 4、基本型の後置修飾は負の値で表す。再描画した case_key のハッシュを照合し、期待値は現在のモデルから得る。
- scripts/cimport-mbt/main.kizu は固定 844 件と宣言順とビットフィールドの有無を変えた 4 件を必ず残す。さらに通常、誤り 1 個、自由生成、読み取り専用の各モードで 3 seed 各 1,000 件を生成し、重複を除いて判定と構文の組ごとに最大 3 件を選ぶ。
- 後者は Koto を起動せず、compiler/tests/mbt/cimport.json を再生する。compiler/src/cimport_mbt_test.kizu は出力、状態、順序付きの診断名とコード、呼び出し側の検査結果を比較する。別の fixture は KIZU_MBT_FIXTURE で指定できる。既知形 41 件と各判定の反転、従来の診断 14 分類も検査する。
- コメントや文字列を含む境界、定数式の評価と巻き戻し、実際の CLI の位置と出力先、生成物の check、lint、fmt は cimport_test.kizu と compiler/tests/check_cli.py で検査する。
