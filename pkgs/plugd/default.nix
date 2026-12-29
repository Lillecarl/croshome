{
  lib,
  python,
  pythonVenv,
  callPackage,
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
      The plugins in this repository, each a Python package built against
      this plugd.
    */
    plugins = {
      energy = callPackage ./plugins/energy {
        plugd = finalAttrs.finalPackage;
        plugd-power = finalAttrs.finalPackage.plugins.power;
      };
      emrtd = callPackage ./plugins/emrtd { plugd = finalAttrs.finalPackage; };
      haptics = callPackage ./plugins/haptics { plugd = finalAttrs.finalPackage; };
      hello = callPackage ./plugins/hello { plugd = finalAttrs.finalPackage; };
      nfc = callPackage ./plugins/nfc { plugd = finalAttrs.finalPackage; };
      power = callPackage ./plugins/power { plugd = finalAttrs.finalPackage; };
      wireguard = callPackage ./plugins/wireguard { plugd = finalAttrs.finalPackage; };
    };

    /**
      A venv holding plugd and the plugins *choose* picks from
      `plugd.plugins`. A plugin is a Python package with an entry point in
      the group `plugd.plugins`; its dependencies come along, so one from
      elsewhere goes in the list as it is. `$out/bin/plugd` starts inside
      the venv, so no PYTHONPATH reaches subprocesses.

      # Example

      ```nix
      pkgs.plugd.withPlugins (ps: [ ps.hello ])
      ```
    */
    withPlugins =
      choose:
      pythonVenv {
        inherit python;
        packages = _: [ finalAttrs.finalPackage ] ++ choose finalAttrs.finalPackage.plugins;
        executables = [ "plugd" ];
      };

    tests.with-plugins =
      let
        venv = finalAttrs.finalPackage.withPlugins (ps: [ ps.hello ]);
      in
      runCommand "plugd-with-plugins" { nativeBuildInputs = [ jq ]; } ''
        ${lib.getExe venv} --session --list > plugins.json
        jq -e '. == [{"name": "hello", "class": "plugd_hello.Hello", "bus_name": "dev.lillecarl.plugd.Hello"}]' plugins.json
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
