{
  description = "Turn local git repositories and GitHub Issues into a static code browser that only you can read";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";

  outputs = { self, nixpkgs }:
    let
      systems = [ "x86_64-linux" "aarch64-darwin" ];
      forEach = f: nixpkgs.lib.genAttrs systems (system: f nixpkgs.legacyPackages.${system});
      codeview = pkgs: pkgs.python3Packages.buildPythonApplication {
        pname = "codeview";
        version = (builtins.fromTOML (builtins.readFile ./pyproject.toml)).project.version;
        pyproject = true;
        src = ./.;
        build-system = [ pkgs.python3Packages.setuptools ];
        dependencies = with pkgs.python3Packages; [ pygments markdown ];
        # Prefer the user's git and gh on PATH (some environments wrap gh per config dir)
        makeWrapperArgs = [ "--suffix" "PATH" ":" (pkgs.lib.makeBinPath [ pkgs.git pkgs.gh ]) ];
        # Tests create sample repos with git, so run them outside the sandbox (CI and devShell)
        doCheck = false;
      };
    in
    {
      packages = forEach (pkgs: { default = codeview pkgs; });

      devShells = forEach (pkgs: {
        default = pkgs.mkShell {
          packages = [
            (pkgs.python3.withPackages (ps: [ ps.pygments ps.markdown ps.pytest ]))
            pkgs.git
            pkgs.gh
          ];
          shellHook = ''export PYTHONPATH="$PWD''${PYTHONPATH:+:$PYTHONPATH}"'';
        };
      });
    };
}
