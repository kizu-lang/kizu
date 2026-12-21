import sys

if sys.argv[1:2] == ["bisect"]:
    from .bisect import main
    sys.exit(main(sys.argv[2:]))
from .runner import main

sys.exit(main())
