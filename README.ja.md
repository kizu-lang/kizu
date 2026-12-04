# Kizu

<p align="center">
  <img src="docs/assets/kizu-logo.svg" alt="Kizu logo" width="180">
</p>

Kizu は、明示性を重視するメモリ安全なシステムプログラミング言語です。

名前は、傷や擦り傷を意味する日本語の「傷」に由来します。

> 傷を作らない。傷を隠さない。

[English README](README.md)

- **セルフホストするコンパイラ。** [`compiler/`](compiler/) のコンパイラは LLVM バックエンドや C コンパイラを使わず、x86-64・ARM64 の機械語を直接生成します。WebAssembly と、Metal・SPIR-V 向けの GPU カーネルも出力できます。ネイティブビルドではプラットフォームのリンカーを直接呼び出します。約 7〜9 MB の単一バイナリにコンパイラ、`fmt`、`lint`、`lsp`、`test` が入っています。リリースの圧縮アーカイブは約 3 MB です。
- **明示的な安全性。** MVS の引数は、読み取り専用の借用 (`x: T`)、可変借用 (`var x: T`)、所有権の移譲 (`move x: T`) を宣言で区別します。字句スコープでの凍結、`with` による射影、スコープ付きの `region` メモリ、線形な `resource` 型、型付きエラー共用体 (`E!T`)、オプショナル (`?T`) も備えます。[コアの TLA+ モデル](spec/core/kizu_core_v1.tla)の健全性は TLC で検査します。
- **高速なネイティブバイナリと容量上限のあるキャッシュ。** 直接コードを生成するバックエンドでは、型付き SSA の最適化を有効にできます。ローカルビルドキャッシュには容量上限があり、内容に基づいて成果物を識別します。[決定的なベンチマークの最新結果](https://kizu-lang.github.io/bench/)を公開しています。
- **Kizu だけで書いた標準ライブラリ。** `std::tls` は外部の暗号ライブラリに依存せず、TLS 1.3 を実装します。既定では [RFC 10024](https://www.rfc-editor.org/info/rfc10024/) のハイブリッドグループ `X25519MLKEM768` を優先し、同じハンドシェイクで `X25519` も提示して 1 RTT でフォールバックできます。`std::crypto` は SHA-3/SHAKE、ML-KEM、ML-DSA、SHAKE ベースの SLH-DSA を備えます。`std::io` はゼロコピーの `Scanner` とバッファ付きの `StdinReader`、`StdoutWriter` を提供します。

**開発状況。** Kizu は実験段階 (0.x) にあり、構文や内部実装は変わり得ます。`just selfhost` は [`scripts/seed.txt`](scripts/seed.txt) で固定したリリースからブートストラップし、stage2 コンパイラが自分自身をバイト単位で同一に再ビルドできることを検査します。

## クイックサンプル

`examples/hello.kizu`

```kizu
fn main() {
    print("hello, kizu");
}
```

`examples/std_testing.kizu` を短くした、`std::testing` を使うテストブロックです。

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

[`examples/`](examples/README.md) に実行できる例、[`examples/negative/`](examples/negative/) にコンパイラが拒否する例があります。

[競技プログラミング例題集](examples/competitive/README.md) に標準入出力で動く単一ファイルの例が 9 本あります。

## ターゲットと標準ライブラリ

| ターゲット | 出力 |
| --- | --- |
| ネイティブ | リリース対象は `linux-amd64`、`linux-arm64`、`darwin-arm64`、`windows-amd64`。macOS は `ld`、Linux は `ld.lld` または `ld`、Windows の COFF には llvm-mingw を使います。`--emit unit-obj` はリンカーを呼ばずにオブジェクトを出力します。 |
| WebAssembly | WASI 向けは `wasm32-wasi`。`wasm32-browser --emit esm` はブラウザー向けモジュールと JavaScript ローダーを出力します。 |
| GPU | `--target metal` は Metal Shading Language、`--target spirv` は Vulkan 向けの SPIR-V モジュールを出力します。 |

[標準ライブラリ](lib/kizu/std/)には `std::http`、`std::tls`、`std::crypto`、`std::json`、`std::compress`、`std::io` のほか、`std::array` や `std::map` などのコレクションがあります。

## バイナリの入手と開発

ビルド済みアーカイブは [GitHub Releases](https://github.com/kizu-lang/kizu/releases) から入手できます。Windows でリンクするには、[llvm-mingw](https://github.com/mstorsjo/llvm-mingw) の `bin` ディレクトリを `PATH` に追加してください。

```sh
nix develop
pre-commit install
just run examples/hello.kizu  # stage1 をビルドして例を実行
just check                   # コミット時の検査を実行
just selfhost                # ブートストラップの全検査を実行
just spec-core               # コアモデルを TLC で検査
just --list                  # レシピを一覧表示
```

## CLI

| コマンド | 用途 |
| --- | --- |
| `kizu run` | ネイティブ実行ファイルをビルドして実行。 |
| `kizu test` | トップレベルのテストブロックをビルドして実行。 |
| `kizu check` | 型、所有権、借用を検査。 |
| `kizu build` | ネイティブ、WebAssembly、GPU 向けの成果物を生成。 |
| `kizu fmt` | ソースを整形、または整形済みか検査。 |
| `kizu lint` | ソースのコメント規則を検査。 |
| `kizu lsp` | 言語サーバーを起動。 |
| `kizu init` | パッケージのひな形を生成。 |
| `kizu cache status` / `kizu cache prune` | ローカルビルドキャッシュの状態表示・削除。 |
| `kizu version` | コンパイラのバージョンを表示。 |

コマンドの使い方とフラグは `kizu --help` で確認できます。

## 設計上の非目標と関連文書

Kizu の設計では次の仕組みを採用しません。

- `async fn` / `await` による関数の色分け
- Rust のような `Send` / `Sync` トレイト
- 暗黙のメモリ確保やソースに現れないランタイム処理

- [設計原則](docs/principles.md)
- [実行できるサンプル](examples/README.md)
- [形式モデルと検証](spec/README.md)
- [コントリビューション方針](CONTRIBUTING.md)。PR と Issue を作成できるのはメンテナーです。[GitHub Discussions](https://github.com/kizu-lang/kizu/discussions) は誰でも投稿できます。
- [コントリビューターとエージェント向けの作業ルール](AGENTS.md)
- [MIT ライセンス](LICENSE)
