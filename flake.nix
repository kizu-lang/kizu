{
  description = "Kizu development environment";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-24.05";
    # The pinned v0.15.0 bootstrap seed still uses this Clang.
    nixpkgs-llvm.url = "github:NixOS/nixpkgs/nixos-26.05";
    flake-utils.url = "github:numtide/flake-utils";
  };

  outputs =
    { nixpkgs, nixpkgs-llvm, flake-utils, ... }:
    flake-utils.lib.eachDefaultSystem (
      system:
      let
        pkgs = import nixpkgs { inherit system; };
        llvm = import nixpkgs-llvm { inherit system; };
      in
      {
        devShells.default = (pkgs.mkShell.override { stdenv = llvm.llvmPackages_21.stdenv; }) {
          packages = [
            pkgs.just
            pkgs.nodejs
            pkgs.openssl
            pkgs.pre-commit
            pkgs.python3
            pkgs.wasmtime
            pkgs.z3
            pkgs.zstd
          ];

          # `kizu` reads std from the library tree next to the binary it was
          # installed with. A development build has no such tree next to it, so
          # point at the one in the checkout.
          shellHook = ''
            export KIZU_LIB_DIR="$PWD/lib/kizu"
          '';
        };
      }
    );
}
