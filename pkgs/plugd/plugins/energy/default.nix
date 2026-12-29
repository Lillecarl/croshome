{
  lib,
  buildPythonPackage,
  hatchling,
  plugd,
  plugd-power,
  dbus,
  pytestCheckHook,
}:

buildPythonPackage {
  pname = "plugd-energy";
  inherit (plugd) version;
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
    plugd
    plugd-power
  ];
  nativeCheckInputs = [
    pytestCheckHook
    dbus
  ];
  pythonImportsCheck = [ "plugd_energy" ];
  meta = {
    description = "plugd plugin: CPU time per binary, CPU and SoC sleep residency, on the power timer";
    inherit (plugd.meta) license platforms;
    mainProgram = "plugd-energy-report";
  };
}
