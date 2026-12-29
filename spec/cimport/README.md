# C ヘッダ取り込みのモデルと回帰検査

cimport は C ヘッダから Kizu 宣言を生成する。互換コマンド import-c-header も同じ処理を使う。
既定では外部ツールを起動せず、include 先を展開しない。未展開の include は情報診断に残す。

```sh
kizu cimport api.h --report json > bindings.kizu 2> report.json
kizu cimport --target x86_64-w64-windows-gnu api.h > windows.kizu
kizu cimport --preprocess --target native -I include -D FEATURE=1 --include include/types.h api.h
kizu cimport --preprocessed --target native --public --link-library sqlite3 --out bindings.kizu saved.i
```

| 入力モード | 条件と処理 |
| --- | --- |
| 直接入力 | 単純なガードと pragma once に対応。解釈できない条件分岐は拒否する |
| --preprocess | 明示した --target で Clang を C11、-E、-dD、-Werror=date-time で実行する。-I と -D は指定順を保ち、SDK は --sysroot で指定する |
| --preprocessed | 保存した前処理結果をファイルまたは標準入力（-）から読む。Clang は起動しない |

前処理の 2 モードは併用できない。-I、-D、--sysroot は --preprocess 専用。
CPATH、C_INCLUDE_PATH、SDKROOT などの暗黙の検索設定は Clang に渡さない。
起動や前処理の失敗は E_PREPROCESS、定義済みマクロと ABI の矛盾は E_ABI_MISMATCH で停止する。

前処理結果では line marker が示す主ヘッダと、--include で追加した各ヘッダを公開対象にする。
--include は既に読み込んだ出所を選ぶ。作業ディレクトリを基準に正規化したパス全体で照合する。
主ヘッダを特定できない場合は E_SOURCE_MARKERS_REQUIRED、不正な遷移は E_SOURCE_MARKER、
指定した出所がない場合は E_SOURCE_INCLUDE で停止する。-P で marker を消した入力は使えない。

ヘッダをまたぐ型参照は、公開宣言が必要とする定義まで再帰的にたどる。
完全なレコードは共有し、不完全型へのポインタはタグごとに opaque 型を共有する。
選択外の関数や定数、Clang とコマンドラインに由来するマクロは公開しない。

--public は関数と参照先の型を別モジュールから使えるようにする。extern 構造体のフィールドに pub は付けない。
--link-library と Darwin 用の --link-framework は各 1 回まで指定でき、生成する関数の直前だけに属性を付ける。
Wasm へのリンク指定、パス、リンカーオプション、引用符、制御文字を含む名前は拒否する。
--out は標準出力と同じ内容をファイルへ原子的に書く。入力と同一のファイルは指定できない。
致命的エラー、全件拒否、内容の一致時には既存ファイルを変更しない。

| 終了値 | 状態 | 標準出力 |
| --- | --- | --- |
| 0 | complete | 対応する全宣言 |
| 3 | partial | 検査に通った宣言だけ。全件を拒否した場合は空 |
| 1 | fatal | 空。入力の読み込み、字句境界、条件分岐、生成物の検査などの失敗 |
| 2 | 引数エラー | 空 |

標準エラーは通常、警告とエラーだけを表示する。--report json では情報診断を含む
スキーマ 1 の JSON オブジェクトを 1 個書く。counts は出力宣言数、スキップ数、改名数、
opaque 数を持つ。target は native を解決した triple または Wasm ターゲット、abi はデータモデルを表す。
レイアウトを拒否してタグだけを残す場合は action が opaque になり、終了値は 3。
diagnostics は入力順で、コード、重大度、処理、理由、宣言の種類と名前、ファイル、
1 始まりの行と列、0 始まりのバイト範囲、依存経路と関連位置を持つ。
line marker の行とファイルを診断に使い、バイト範囲は前処理結果を基準とする。
system_header と extern_c は marker のフラグ 3 と 4 を示す。
renames は各フィールドや引数の変更前後の名前、出所と所属宣言を記録する。
provenance はモード、Kizu と Clang のバージョン、実行引数、sysroot、SDKSettings.json がある場合の
識別用 SHA-256、入力・前処理結果・出力の SHA-256 を持つ。該当しない項目は空にする。
生成宣言にはレポートの情報やコメントを混ぜず、属性と宣言をまとめて整列し、整形後の末尾改行は 1 つにする。

## 変換規則

1. lexer が文字列、文字定数、コメント、継続行、括弧の対応を識別する。区切りを確定できない入力や解釈できない前処理状態では全体を停止する。
2. declarator が名前と型の結合順を解析する。model は宣言、型、関数シグネチャ、定数式の範囲を領域内の配列と ID で表す。
3. resolve がタグと typedef を別に解決し、型の識別、完全なレイアウト、定数値の依存辺を作る。値の循環は拒否し、ポインタでの相互参照は許可する。constants は列挙子を一時領域で評価し、列挙全体に成功したときだけ確定する。
4. 未対応宣言から逆向きの辺をたどって拒否を伝播する。同じ prototype は統合し、矛盾する prototype は同じ外部名の全件を拒否する。独立した宣言は残す。
5. emit は外部名をそのまま保ち、引数とフィールドの明示名を先に予約する。無名引数には p1、p2 などを使い、予約語には下線、衝突には番号を足す。生成宣言を整列して整形し、構文、型、所有権をプロセス内で検査してから出力する。

| 入力 | 出力または代表的な診断 |
| --- | --- |
| 関数、完全なレコード | extern "c" fn、extern "c" struct |
| 名前付きの不完全型、レイアウト非対応のレコードへのポインタ | タグごとに pub unsafe struct を生成。値渡し、戻り値、埋め込みには使えない |
| 関数ポインタ、関数型の引数 | 原則 nullable の extern "c" fn。引数名は関数型の内部に残さない |
| 正の定数長の配列 | フィールドは多次元を含めて保持。関数引数では最外次元をポインタに変換 |
| 可変長引数 | 固定引数がある関数だけ。可変長 callback と構造体の値渡し・戻り値は除外 |
| typedef、enum、オブジェクト形式マクロ | 使用位置で型を解決。列挙子、整数式、有限の浮動小数リテラル、通常の文字列は pub const |
| ビットフィールド、union、非標準配置、可変長配列 | E_BITFIELD、E_UNION、E_PACKED、E_ARRAY |
| 属性、関数本体、未対応型、prototype 内だけのタグ | E_ATTRIBUTE、E_INLINE、E_UNSUPPORTED_TYPE、E_INCOMPLETE_TYPE |
| 型・レイアウト・定数の欠落、値の循環 | E_DEPENDENCY_TYPE、E_DEPENDENCY_LAYOUT、E_DEPENDENCY_CONSTANT、E_LAYOUT_CYCLE |
| 外部名の表現不能、重複、矛盾 | E_SYMBOL_NAME、E_DUPLICATE_SYMBOL、E_CONFLICTING_PROTOTYPE |
| 不正な列挙子、マクロ、循環展開 | E_ENUM_VALUE、E_MACRO_VALUE、E_MACRO_CYCLE |
| include、ガード、空・関数形式のマクロ、restrict、改名、統合、callback 実装の制限 | I_ で始まる情報診断。これだけでは部分成功にしない |

通常の関数引数の最外ポインタは non-null、戻り値、フィールド、内側のポインタ、
callback が受け取るポインタは nullable とする。明示的な _Nullable と _Nonnull は各段で優先する。
各段の const を保持し、値渡しの最外修飾子を除く。volatile の参照先と書き換え不可のフィールドは拒否する。
C 関数と callback の呼び出しには unsafe が必要。opaque 型の大きさは C のレイアウトを表さない。

| --target | データモデル | long / unsigned long | char / wchar_t |
| --- | --- | --- | --- |
| x86_64、aarch64 の Apple Darwin と x86_64 Linux GNU | LP64 | i64 / u64 | i8 / i32 |
| aarch64 Linux GNU | LP64 | i64 / u64 | u8 / u32 |
| x86_64、aarch64 の Windows GNU | LLP64 | i32 / u32 | i8 / u16 |
| wasm32-wasi、wasm32-browser | ILP32 | i32 / u32 | i8 / i32 |

直接入力と --preprocessed では、ターゲットを省略すると native になる。size_t、uintptr_t は usize、ptrdiff_t、intptr_t は isize、
ssize_t は同幅の符号付き typedef がある場合だけ isize に写す。_Bool は bool。
ABI と矛盾する typedef は E_ABI_MISMATCH、対象外の triple は E_TARGET として生成を中止する。
Wasm は型・定数の利用に限り、到達可能な C 呼び出しはバックエンドが拒否する。

配列長と列挙子は宣言時点、公開するマクロは入力末尾の有効な定義をトークン展開して評価する。
整数式にはターゲットの幅と C の変換順位を使う。隣接する文字列はエスケープを復号して連結し、
終端 NUL を含まない []u8 にする。埋め込み NUL は拒否し、C ポインタへの暗黙変換は行わない。

## モデルの検査

cimport.koto は宣言ごとの処理、理由、依存先、変換した型を記録し、出力と診断を別に予測する。
呼び出し側のエラーがある場合や一部の宣言を拒否した場合も、残った宣言の検査を続ける。

| 性質 | 検査内容 |
| --- | --- |
| declsTrue、noWriteThroughConst、noNullLaundering、noUnmarkedCall | C 型と出力の一致、書き込み権限、NULL の扱い、unsafe の要否 |
| targetWidthsMatch、opaqueIdentity、noOpaqueByValue | ターゲットの型幅と符号、タグの区別、opaque の値利用の禁止 |
| callbackNullable、macroExpansion | callback の NULL 保持、展開後の演算子優先順位 |
| originClosed | 追加ヘッダの選択、必要な型の推移閉包、選択外の関数・定数の除外 |
| completeDependencies、noPartialRecord | 完全な依存先の存在、フィールドの脱落防止 |
| skipIsolation、honestDiagnostics | 独立宣言の保持、拒否理由と診断の一致 |
| uniqueSymbols、deterministicOutput | 宣言名と引数名の一意性、同じ設定での出力の一致 |

const の段を潰す、volatile を捨てる、戻り値を非 nullable にする、unsafe を省く、
符号を変える既存 5 mutant に加え、DropBitfield、KeepBrokenDependency、
StopOnFirstSkip、HideSkip、LongAlways64、CollapseOpaque、DropCallbackNullable、
FlattenArray、MacroValueSubstitution、KeepOpaqueValue、LeakIncludedSymbols、DropTransitiveTypes が
対応する性質を破ることを検査する。
探索は有限サンプルで、全入力に対する証明ではない。

## 再生成と再生

```sh
just spec-cimport
just check-cimport-headers
just selfhost
```

- just spec-cimport は固定版の Koto を用意し、cimport_test.koto のテスト、4 モード各 3,000 件、依存関係 32 件、ABI 128 件、出所 64 件の探索、17 mutant の反例検査、fixture の再生成と再生を行う。
- regressions.koto は旧 420 件と 426 件の共通 2 件を除いた 844 件を、ヘッダと任意の呼び出し側の組で保持する。型の修飾子は const が 1、volatile が 2、restrict が 4、基本型の後置修飾は負の値で表す。再描画した case_key のハッシュを照合し、期待値は現在のモデルから得る。
- scripts/cimport-mbt/main.kizu は固定 844 件、宣言順とビットフィールドの有無を変えた 4 件、依存型と追加ヘッダの選択を変えた 6 件を必ず残す。8 ターゲットの ABI ケースに加え、通常、誤り 1 個、自由生成、読み取り専用の各モードで 3 seed 各 1,000 件を生成し、重複を除いて判定と構文の組ごとに最大 3 件を選ぶ。
- just selfhost は Koto を起動せず、compiler/tests/mbt/cimport.json を再生する。compiler/src/cimport_mbt_test.kizu は出力、状態、順序付きの診断名とコード、呼び出し側の検査結果を比較する。別の fixture は KIZU_MBT_FIXTURE で指定できる。既知形 49 件と各判定の反転、従来の診断 14 分類も検査する。
- just check-cimport-headers は Clang、SQLite、Zstd と POSIX の開発ヘッダを使う独立した検査。8 ターゲットの ABI、保存した前処理結果の再生、生成物の check・lint・fmt、別モジュールからの SQLite 呼び出し、Darwin では SDK と CoreFoundation のリンクも検査する。
- compiler/tests/check_direct_abi.py は C の sizeof、_Alignof、offsetof と生成型を照合し、値と callback を往復させる。6 native ターゲットでオブジェクト生成、Wasm 2 種で定数利用と C 呼び出し拒否を検査する。
- コメントや文字列を含む境界、定数式の評価と巻き戻し、実際の CLI の位置と出力先、生成物の check、lint、fmt は cimport_test.kizu と compiler/tests/check_cli.py で検査する。
