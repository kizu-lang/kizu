# Kizu Examples

Programs worth reading, and the output they produce.

An example is a program a person can read start to finish and learn one thing
from. A language assertion that is not such a program belongs in
`tests/behavior/` instead, where the whole suite links and runs once.

Conformance examples end with the command to run, the feature tags they cover,
and the expected result. The test harness (`compiler/tests/harness`) discovers
these cases and reads their blocks. The case grammar is documented at the top of
`compiler/tests/harness/src/conformance/conformance.kizu`.

```
examples/*.kizu             one program each: a feature and its output
examples/negative/*.kizu    one refusal each: the rule, and the diagnostic it produces
examples/modules/           examples that need a package root rather than one file
examples/fixtures/          fixed inputs the examples above read
```

`negative/` is where the safety rules are readable as programs: each file does
the thing the language refuses and declares the diagnostic substring that
refusal has to contain. Those are the ones to read when the question is *what
does Kizu not let me do*.

`modules/` needs a package root, so those run as `kizu check <package-root>`
and declare their case in `src/main.kizu`.

[Competitive programming cookbook](competitive/README.md) has standalone submissions verified with piped stdin and exact stdout.

Run them the way the project gate does:

```sh
just verify
```

To run one with the compiler `just stage1` builds:

```sh
just run examples/hello.kizu
just kizu-check examples/negative/moved_value.kizu
just kizu-check examples/modules/compiler_phases
```

Which backends accept which examples, grouped by feature tag, is summarized in
the top-level [README](../README.md).
