# Kizu

<p align="center">
  <img src="docs/assets/kizu-logo.svg" alt="Kizu ロゴ" width="180">
</p>

Kizu は、動作の明示性とメモリ安全性を重視したシステムプログラミング言語です。「傷」にちなんで名付けました。

> 傷を作らない。傷を隠さない。

[Language Tour](docs/tour.md) · [設計原則](docs/principles.md) · [English README](README.md)

- **セルフホストコンパイラ。** Direct バックエンドが x86-64 と ARM64 の機械語を直接生成します。LLVM バックエンドや C コンパイラは不要です。Wasm32 をターゲットにでき、Metal と SPIR-V の GPU カーネルも生成できます。ネイティブビルドはプラットフォームのリンカを直接呼び出します。コンパイラ、`fmt`、`lint`、pure-Kizu の `lsp`、`test` が 1 つのバイナリに入っています。v0.35.0 では Darwin arm64 のバイナリは展開後で約 11 MB、4 プラットフォーム向けの圧縮アーカイブは 4.4〜4.9 MB です。各バージョンのアーカイブのサイズは [GitHub Releases](https://github.com/kizu-lang/kizu/releases) で確認できます。
- **明示的な安全性。** MVS の引数は読み取り専用の借用（`x: T`）、変更可能な借用（`var x: T`）、所有権移動（`move x: T`）を明示します。制約付きの独自型、レキシカル freeze、`with` による射影、スコープ付きの `region`、線形な `resource` 型、型付きエラー共用体（`E!T`）、オプショナル（`?T`）を備えます。[コアの TLA+ モデル](spec/core/kizu_core_v1.tla)の健全性は TLC で検査します。
- **高速なネイティブバイナリと上限付きキャッシュ。** 型付き SSA の最適化はオプトインです。ローカルのビルドキャッシュは内容でアドレス付けされ、容量に上限があります。[決定的ベンチマークの公開計測結果](https://kizu-lang.github.io/bench/)を参照してください。
- **Kizu 製の標準ライブラリ。** `std::tls` は外部の暗号ライブラリに依存せず TLS 1.3 を実装します。既定で耐量子ハイブリッドグループ `X25519MLKEM768`（[RFC 10024](https://www.rfc-editor.org/info/rfc10024/)）を使い、同じハンドシェイクで `X25519` も提示するため、そちらが選ばれても 1 往復で確立できます。`std::crypto` は SHA-3/SHAKE、ML-KEM、ML-DSA、SHAKE ベースの SLH-DSA を備えます。`std::io` はゼロコピーの `Scanner` と、バッファ付きの `StdinReader`、`StdoutWriter` を提供します。`std::sync` は同期プリミティブを、`std::thread::scope` はスコープ付きのスレッドを提供します。

**開発状況。** Kizu は実験段階（0.x）で、構文や実装は今後も変わる可能性があります。`just selfhost` は [固定されたリリース](scripts/seed.txt)からビルドを始め、生成した stage2 コンパイラが自身とバイト単位で一致するバイナリを再生成できることを検査します。

## 短い例

`examples/hello.kizu`

```kizu
fn main() {
    print("hello, kizu");
}
```

`examples/std_testing.kizu` をもとにした、`std::testing` を使うテストブロックです。

```kizu
import std::testing;

test "std testing assertions" {
    testing::expect_equal<i64>(3, 1 + 2);
}
```

```sh
kizu run examples/hello.kizu
kizu test examples/std_testing.kizu
```

[実行できる例](examples/README.md)と、[コンパイラが拒否する例](examples/negative/)を参照してください。[競技プログラミングの例](examples/competitive/README.md)には、標準入力から読み、標準出力に書く単独で動作するプログラムが 9 本あります。

## ターゲットサポート

| ティア | ターゲット | 検証と出力 |
| --- | --- | --- |
| Tier 1 · 主要 | `darwin-arm64`、`linux-amd64`、`linux-arm64`、`wasm32-wasi` | ネイティブリリースは各プラットフォームでブートストラップとスモークテストを行います。PR の CI は Linux amd64 で完全なセルフホスト検査を行い、ネイティブと Wasmtime 上の WASI で例の出力を比較します。 |
| Tier 2 · サポート対象 | `windows-amd64`、`wasm32-browser` | CI は Windows コンパイラをクロスビルドし、Windows 上でテストします。ブラウザ向けには `--target wasm32-browser --emit esm` で Wasm モジュールと JavaScript ローダーを出力できます。 |
| Tier 3 · クロスビルド | `windows-arm64` | `--triple aarch64-w64-windows-gnu` で ARM64 の PE32+ 実行ファイルを出力します。CI は ARM64 Windows 向けのプログラムをクロスビルド・リンクしてイメージを検査しますが、ARM64 Windows 上では実行しません。 |
| Experimental · オプトイン、変更の可能性あり | `metal`（Metal 出力）、`spirv`（Vulkan） | `--target metal` で Metal Shading Language を、`--target spirv` で Vulkan 用の SPIR-V モジュールを出力します。 |

ネイティブビルドはプラットフォームのリンカを使います。`--target native --emit unit-obj` はリンカを呼ばずにオブジェクトを出力します。

## 標準ライブラリの概要と安定度

以下は 0.x 時点での[標準ライブラリ](lib/kizu/std/)の成熟度です。API は変わる可能性があり、利用可否はターゲットの機能に依存します。

| 安定度 | モジュール |
| --- | --- |
| Core · 安定度の高い層 | `mem`、`array`、`map`、`string`、`arena`、`fmt`、`float`、`io`、`fs`、`path`、`process`、`net`、`time`、`date`、`math`、`rand`、`sort`、`unicode`、`encoding`、`json`、`compress`、`crypto`、`tls`、`http`（HTTP/1.1、HTTP/2、HTTP/3、WebSocket）、`sync`、`thread`、`testing`、`meta`、`target` |
| Experimental · 実験的 | `quic`、`gpu`、`coro`、`simd`、`machine` |

## バイナリの入手と開発

[GitHub Releases](https://github.com/kizu-lang/kizu/releases) からビルド済みアーカイブを入手できます。Windows では、リンク用に [llvm-mingw](https://github.com/mstorsjo/llvm-mingw) の `bin` ディレクトリを `PATH` に追加してください。

```sh
nix develop
pre-commit install
just run examples/hello.kizu  # stage1 をビルドして例を実行
just check                   # コミット用の検査を実行
just selfhost                # 完全なブートストラップ検査を実行
just spec-core               # koto でコアモデルを検査
just --list                  # 利用できるレシピを表示
```

## CLI

| コマンド | 用途 |
| --- | --- |
| `kizu run` | ネイティブ実行ファイルをビルドして実行します。 |
| `kizu test` | トップレベルのテストブロックをビルドして実行します。 |
| `kizu check` | 型、所有権、借用を検査します。`--target` でターゲットを指定できます。 |
| `kizu parse` | ソースファイルを構文解析します。 |
| `kizu build` | ネイティブ、WebAssembly、GPU 向けの成果物を出力します。 |
| `kizu ir` | コンパイラの中間表現を表示します。 |
| `kizu fmt` | ソースを整形するか、整形済みかどうかを検査します。 |
| `kizu lint` | 未使用の非公開コードと、ソースのコメント規約に反する箇所を検出します。`--comments-only` を指定すると、コメント規約のみを検査します。 |
| `kizu lsp` | 言語サーバーを起動します。 |
| `kizu init` | パッケージのひな形を作ります。 |
| `kizu fetch` | リモートパッケージの依存関係を取得して固定します。 |
| `kizu cache status` / `kizu cache prune` | ローカルビルドキャッシュを確認、消去します。 |
| `kizu version` | コンパイラのバージョンを表示します。 |

```sh
kizu test --opt --filter "std testing assertions" examples/std_testing.kizu
kizu check --target wasm32-wasi examples/hello.kizu
kizu build --target native -g --opt -o hello examples/hello.kizu
```

コマンドの使い方とフラグは `kizu --help` で確認できます。

インポートするパッケージは `kizu.toml` で宣言するか、`--package` で明示します。ルートのマニフェストで `[dependencies.name]` を指定すると、依存グラフ全体でその依存先が選ばれます。推移的な依存関係が競合する場合も、ルートに指定して解決できます。`kizu fetch` は既存の SHA-256 ピンを検証し、ピンがなければ取得したパッケージを検証してから追加します。

## 設計の境界とプロジェクト文書

Kizu の設計には、次の 3 つの仕組みを含めていません。

- `async fn` / `await` で関数を分類する仕組み
- Rust の `Send` / `Sync` のようなトレイト
- ソースに現れない暗黙のメモリ確保や実行時処理

- [実行可能な例](examples/README.md)
- [形式モデルと検証](spec/README.md)
- [コントリビューション](CONTRIBUTING.md)。PR と Issue はメンテナーが作成します。[GitHub Discussions](https://github.com/kizu-lang/kizu/discussions) は誰でも投稿できます。
- [コントリビューターとエージェント向けの案内](AGENTS.md)
- [MIT ライセンス](LICENSE)
