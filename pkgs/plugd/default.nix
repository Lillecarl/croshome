{
  lib,
  python,
  pythonVenv,
  buildPythonPackage,
  hatchling,
  anyio,
  dbus-fast,
  dbus,
  pytestCheckHook,
  runCommand,
  jq,
}:

buildPythonPackage (finalAttrs: {
  pname = "plugd";
  version = "0.1.0";
  pyproject = true;

  src = lib.fileset.toSource {
    root = ./.;
    fileset = lib.fileset.unions [
      ./pyproject.toml
      ./src
      ./tests
    ];
  };

  build-system = [ hatchling ];
  dependencies = [
    anyio
    dbus-fast
  ];

  nativeCheckInputs = [
    pytestCheckHook
    dbus
  ];

  pythonImportsCheck = [ "plugd.cli" ];

  passthru = {
    /**
      A venv holding plugd and the plugins *f* picks from this Python
      package set. Each plugin is a Python package with a `plugd.plugins`
      entry point; its dependencies come along. `$out/bin/plugd` starts
      inside the venv, so no PYTHONPATH reaches subprocesses.

      # Example

      ```nix
      pkgs.plugd.withPlugins (ps: [ ps.plugd-nfc ])
      ```
    */
    withPlugins =
      f:
      pythonVenv {
        inherit python;
        packages = ps: [ finalAttrs.finalPackage ] ++ f ps;
        executables = [ "plugd" ];
      };

    examples.hello = buildPythonPackage {
      pname = "plugd-hello";
      inherit (finalAttrs) version;
      pyproject = true;
      src = ./examples/hello;
      build-system = [ hatchling ];
      dependencies = [ finalAttrs.finalPackage ];
      pythonImportsCheck = [ "plugd_hello" ];
    };

    tests.with-plugins =
      let
        venv = finalAttrs.finalPackage.withPlugins (_: [ finalAttrs.finalPackage.examples.hello ]);
      in
      runCommand "plugd-with-plugins" { nativeBuildInputs = [ jq ]; } ''
        ${lib.getExe venv} --session --list > plugins.json
        jq -e '. == [{"name": "hello", "class": "plugd_hello.Hello"}]' plugins.json
        touch $out
      '';
  };

  meta = {
    description = "Async daemon that hosts Python plugins and exports them on D-Bus";
    license = lib.licenses.mit;
    platforms = lib.platforms.linux;
    mainProgram = "plugd";
  };
})
