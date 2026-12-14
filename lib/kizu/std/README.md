# Kizu Standard Library Sources

This is the std package. `kizu.toml` names it and `src/` holds its modules, the
same shape a program written in Kizu has.

`src/internal/builtin/builtin.kizu` is the trusted primitive namespace. The
primitives themselves are provided by the compiler; the module exists so that
std can name them and nothing else can. Public std modules wrap them. Pure
library behavior such as `std::sort::strings` remains ordinary Kizu source;
only its owner-safe Array slot exchange crosses the trusted primitive boundary.

Where the compiler reads this tree from is decided by `KIZU_LIB_DIR`, the
`--lib-dir` flag, or the `lib/kizu` directory beside the running binary. The
current directory is never consulted.

When passing a runtime integer to a constrained std API, call the parameter
type's `try_from` constructor and handle the empty result. For example,
`std::rand::Bound` validates a random draw's upper bound,
`std::net::Capacity` validates a poller's capacity, and
`std::unicode::Scalar` validates a code point before UTF-8 encoding.
Literals are checked at compile time.
