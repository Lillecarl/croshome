{
  lib,
  buildPythonPackage,
  hatchling,
  plugd,
  dbus,
  pytestCheckHook,
}:

buildPythonPackage {
  pname = "plugd-power";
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
  dependencies = [ plugd ];
  nativeCheckInputs = [
    pytestCheckHook
    dbus
  ];
  pythonImportsCheck = [ "plugd_power" ];
  meta = {
    description = "plugd plugin: the battery and chargers, live on D-Bus and logged";
    inherit (plugd.meta) license platforms;
  };
}
